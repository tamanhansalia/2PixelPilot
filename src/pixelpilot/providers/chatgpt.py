"""ChatGPT plan provider: plans through the user's own Codex CLI.

`chatgpt:` runs the Codex CLI the user already installed and signed in with
(`codex login`), in app-server mode over stdio (JSON-RPC, one JSON object per
line). People with a ChatGPT plan can then run 2PixelPilot without an API key.

What 2PixelPilot does and does not do here:

- It finds `codex` in the usual install folders, then absolute PATH folders
  (never empty, relative or current-folder entries), or takes an absolute
  `codex_bin` / PIXELPILOT_CODEX_BIN. The file and its folder must be owned by
  root or the user and not writable by others. It never installs or downloads
  it, and every Codex command runs with that one path, a trimmed environment
  (no API keys) and the home or an empty folder as working folder.
- It never reads, copies or forwards the user's Codex credentials. It only
  runs the CLI, which signs in by itself; sign-in state comes from the
  protocol's `account/read` (account type and plan, no token) or from
  `codex login status`, whose output is classified and never printed.
- Codex runs locked down: the shell, apps, plugins, browser, computer use,
  image tools, sub-agents and web search are off, every configured MCP server
  is disabled for this process (the list must be read in full, and the running
  app-server must then report no MCP server on, or the provider stops), the sandbox is read-only, approvals are never
  granted, threads are ephemeral (not saved) and the working directory is an
  empty folder. The model gets exactly one tool, `pixelpilot_commands`, which
  hands 2PixelPilot command lines back.
- Lines from that tool are yielded as plain text, so they go through the same
  LineParser, safety gate and mode (dry-run, background, drive) as every other
  provider. If Codex starts any other tool, the turn is interrupted and the
  step fails closed.

Each `stream()` call is one planner step. For the CLI it is one ephemeral
thread with one turn. For the app (`single_batch`) a task's steps share one
turn: the tool call is left unanswered until the next step, whose request and
screenshot are its answer (see LiveTurn). OpenAI counts every new turn against
a small per-minute limit and Codex opens a new connection per thread, so a
turn per step made tasks stall. Threads stay ephemeral and end soon after the
task. One app-server process is shared per event loop and binary.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import re
import subprocess
import sys
from collections import deque
from glob import glob
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from .. import __version__
from .base import Delta, Frame, Message, PlanningTimeout, ProviderError, StreamTiming, ToolSpec

TOOL_NAME = "pixelpilot_commands"
MAX_LINES_PER_CALL = 24
MAX_LINE_CHARS = 2000
MAX_MODEL_PAGES = 10
# `codex_speed` -> Codex's service tier. "priority" is what Codex lists as Fast;
# a model without it runs at its normal speed.
SERVICE_TIERS = {"standard": "default", "fast": "priority"}

TOOL_DESCRIPTION = (
    "Hand 2PixelPilot the next command lines to run on the user's Mac. Each string is one command in the "
    '2PixelPilot grammar from your instructions (for example: press cmd+t, click 412 230, type "hello", '
    'done "summary"). 2PixelPilot checks every line with its safety gate before anything happens.'
)
TOOL_SPEC: dict[str, Any] = {
    "type": "function",
    "name": TOOL_NAME,
    "description": TOOL_DESCRIPTION,
    "inputSchema": {
        "type": "object",
        "properties": {
            "lines": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": MAX_LINES_PER_CALL,
                "description": "Command lines, in order, one command per string.",
            }
        },
        "required": ["lines"],
        "additionalProperties": False,
    },
}

TOOL_PREAMBLE = (
    "You are running inside 2PixelPilot through the Codex CLI. You have exactly one tool, "
    f"{TOOL_NAME}. Deliver this turn's command lines by calling {TOOL_NAME} once with all of them, "
    "then end your turn. Do not write the commands as chat text and do not use any other tool.\n\n"
)

# ---- one open turn per task (the app's planner; see LiveTurn)
KEEP_IDLE_S = 60.0  # an open turn nobody continued for this long is ended
KEEP_MAX_STEPS = 30  # then the next step starts a new thread (bounds what Codex holds)
KEEP_MAX_INPUT_TOKENS = 60_000
KEEP_MAX_TEXT_CHARS = 20_000  # a longer step goes to a new thread, where nothing can cut it
# One step adds its text and a screenshot, a few thousand tokens at most. Far
# more means the model got the screenshot as text and could not see it: the
# next step starts a new thread, where the screenshot is a picture again.
KEEP_MAX_STEP_TOKENS = 14_000
RATE_LIMIT_WAIT_S = 60.0  # how long a step waits when Codex says OpenAI asked it to slow down
# A low-effort Fast step of the app: how long it waits for the first lines,
# and how long on the one attempt after a stall.
INTERACTIVE_BUDGET_S = 15.0
STALL_RETRY_BUDGET_S = 45.0
# Models that reach tools through Codex's JavaScript `exec` get a tool answer
# as one string, and see a screenshot only when the script hands it over with
# image(). Without the pragma, `exec` gives up on a script after about 30 s
# and the model has to ask again; its text budget defaults to 10 000 tokens.
KEEP_SCRIPT = (
    '// @exec: {"yield_time_ms": 600000, "max_output_tokens": 20000}\n'
    f'const r = String(await tools.{TOOL_NAME}({{lines: ["click 412 230", "done \\"summary\\""]}}));\n'
    'const [state, ...shots] = r.split("\\ndata:image/");\n'
    'text(state); shots.forEach((s) => image("data:image/" + s));'
)
KEEP_PREAMBLE = (
    "You are running inside 2PixelPilot through the Codex CLI. You have exactly one tool of your own, "
    f"{TOOL_NAME}: it hands 2PixelPilot your command lines and answers with what happened, the request that "
    "is open now and a new screenshot. Do not write the commands as chat text and do not use any other tool.\n"
    f"Work in steps: call {TOOL_NAME} once with this step's lines, read the answer, then call it again with "
    "the next lines. Where the instructions below say to end the turn, or that you get something next turn, "
    "that means: stop adding lines and make the call. Never end your own turn and never write a chat reply: "
    "after done or say, the answer brings the user's next request.\n"
    f"If you reach {TOOL_NAME} through a JavaScript `exec` tool, run exactly this script each step, with your "
    "lines in place of the two example lines and nothing added (the answer is text, then one line per "
    "screenshot that starts with data:image/):\n\n" + KEEP_SCRIPT + "\n\n"
)
# A turn opened before the request is known (ChatGPTProvider.prime): the
# model makes its first tool call and waits there, so the request, when it
# comes, is only the answer to that call. Nothing of the screen, and none of
# the user's words, are in it.
PRIME_TEXT = (
    "There is no request yet: the user is about to ask for something. There is nothing to look at and "
    f"nothing to do before that. Call {TOOL_NAME} now with exactly one line, wait 1, and nothing else. "
    "The answer to that call brings the user's request and the screen."
)
PRIME_BUDGET_S = 15.0  # a turn that has not reached its call by then is dropped
KEEP_NOTE = (
    "2PixelPilot is done with your lines, but a line may have been stopped or declined: only what the text below "
    "lists as confirmed ran. Below is the request and state now, then the screen now. An earlier request is over, "
    "finished or not, unless the text below still names it.\n\n"
)

# Codex features turned off for the 2PixelPilot process, when this Codex version
# has them (an unknown `--disable` name makes Codex refuse to start).
DISABLE_FEATURES = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "in_app_browser",
    "image_generation",
    "view_image",
    "multi_agent",
    "multi_agent_v2",
    "memories",
    "hooks",
    "goals",
    "sleep_tool",
    "tool_suggest",
    "web_search_request",
    "web_search_cached",
    "standalone_web_search",
    "skill_mcp_dependency_install",
    "request_permissions_tool",
)
# Fail closed: refuse to run a Codex that cannot turn these off.
REQUIRED_DISABLED = ("shell_tool",)
# Thread items a 2PixelPilot turn may contain. Anything else means Codex used a
# tool it should not have: the turn is interrupted and the step fails.
ALLOWED_ITEMS = {"userMessage", "agentMessage", "reasoning", "plan", "dynamicToolCall", "contextCompaction"}
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_V1_APPROVALS = {"execCommandApproval", "applyPatchApproval"}
_V2_APPROVALS = {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}

SIGN_IN_HINT = "Run `codex login` in Terminal and choose Sign in with ChatGPT."
INSTALL_HINT = (
    "2PixelPilot could not find a trusted Codex CLI. Install it yourself (see developers.openai.com/codex), "
    "run `codex login`, or set codex_bin / PIXELPILOT_CODEX_BIN to its absolute path."
)
MODEL_NOT_ON_PLAN = re.compile(r"model_not_found|model is not supported|model[^.]{0,80}does not exist", re.I)


def codex_error(prefix: str, err: Any, model: str | None) -> str:
    """Codex's error in plain words. Codex often passes the API's JSON body
    on as its message; the readable part is the inner message, which a
    200-character cut of the raw JSON can lose. A model the ChatGPT plan does
    not offer gets a next step: `model` is the name 2PixelPilot asked for, "" when
    it asked for none (Codex then uses the model from its own settings), and
    None when the caller does not know."""
    raw = str((err.get("message") if isinstance(err, dict) else None) or "unknown")
    text, code = raw, ""
    start = raw.find("{")
    if start >= 0:
        try:
            body, _ = json.JSONDecoder().raw_decode(raw[start:])
        except ValueError:
            body = None
        inner = body.get("error") if isinstance(body, dict) else None
        inner = inner if isinstance(inner, dict) else body if isinstance(body, dict) else {}
        if isinstance(inner.get("message"), str) and inner["message"].strip():
            text = (raw[:start].strip(" :") + ": " if raw[:start].strip(" :") else "") + inner["message"].strip()
            code = str(inner.get("code") or "")
    out = f"{prefix}: {text[:300]}"
    if code == "model_not_found" or MODEL_NOT_ON_PLAN.search(raw):
        if model:
            out += f' 2PixelPilot asked Codex for "{model[:80]}". Set the model to "default" so Codex picks one your ChatGPT plan includes.'
        elif model == "":
            out += (
                ' 2PixelPilot asked for no model, so Codex used the model in its own settings (the "model" line in'
                " ~/.codex/config.toml). Remove that line or set a model your ChatGPT plan includes."
            )
        else:
            out += ' Set the model to "default", and check the "model" line in ~/.codex/config.toml.'
    return out


# ------------------------------------------------------------------ finding the CLI
# Groups whose members can already act as root (macOS): a folder they may write
# to is as trusted as a root-owned one. Homebrew's /opt/homebrew/bin is admin-writable.
_TRUSTED_GIDS = {0, 80}  # wheel, admin
_SYSTEM_PATH = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def _candidate_dirs(home: Path) -> list[str]:
    """Where `codex` usually lives. Searched before PATH, so an earlier PATH
    folder cannot shadow a normal install."""
    dirs = [
        str(home / ".local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        str(home / ".npm-global/bin"),
        str(home / ".bun/bin"),
        str(home / ".volta/bin"),
        str(home / ".cargo/bin"),
    ]
    dirs += sorted(glob(str(home / ".nvm/versions/node/*/bin")), reverse=True)
    return dirs


def ownership_issue() -> str | None:
    """Windows needs a native ownership check before we can trust a CLI."""
    if not hasattr(os, "getuid"):
        return (
            "2PixelPilot could not find a trusted Codex CLI because file ownership checks "
            "are unavailable on this platform. Choose another provider."
        )
    return None


def _safe_owner(path: Path) -> bool:
    """Owned by root or this user, not writable by others (or by a group that is not wheel/admin)."""
    if ownership_issue():
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o002:
        return False
    return not (st.st_mode & 0o020) or st.st_gid in _TRUSTED_GIDS


def trusted_executable(path: str | Path) -> str | None:
    """`path` itself (absolute, unresolved) when it is an executable file that
    nobody but root, admins or this user can replace: the file, its folder,
    and the file and folder a symlink points to. Else None."""
    p = Path(path)
    if not p.is_absolute():
        return None
    try:
        real = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not real.is_file() or not os.access(real, os.X_OK):
        return None
    if all(_safe_owner(x) for x in {p.parent, real, real.parent}):
        return str(p)
    return None


def _path_dirs(env: dict[str, str]) -> list[str]:
    """PATH folders that may be searched: absolute only, never empty, relative or the current folder."""
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        cwd = None
    out = []
    for entry in env.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry) or os.path.realpath(entry) == cwd:
            continue
        out.append(entry)
    return out


def find_codex(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to the user's Codex CLI, or None. Looks only; never installs.

    An explicit `codex_bin` / PIXELPILOT_CODEX_BIN must be an absolute path to
    a trusted executable, and nothing else is tried. Otherwise the usual install
    folders come first, then absolute PATH folders (empty, relative and
    current-folder entries are skipped). Every candidate must pass
    `trusted_executable`. Callers keep the returned path and use it for every
    Codex command they run."""
    if ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = (getattr(config, "codex_bin", "") or env.get("PIXELPILOT_CODEX_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    for folder in [*_candidate_dirs(home or Path.home()), *_path_dirs(env)]:
        if folder in seen or not _safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = trusted_executable(os.path.join(folder, "codex"))
        if found:
            return found
    return None


# Environment the Codex CLI gets: what it needs to run and reach the network,
# never the brain's API keys (OPENAI_API_KEY and friends) or anything else.
_ENV_KEEP = {
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TMPDIR",
    "LANG",
    "TERM",
    "CODEX_HOME",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "all_proxy",
    "__CF_USER_TEXT_ENCODING",
}


def child_env(codex: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """A trimmed environment for Codex. PATH holds only trusted folders: where
    `codex` was found, where it really lives (an npm install runs
    `#!/usr/bin/env node`), the usual install folders and the system ones."""
    env = os.environ if env is None else env
    out = {k: v for k, v in env.items() if k in _ENV_KEEP or k.startswith("LC_")}
    folders = [
        os.path.dirname(codex),
        os.path.dirname(os.path.realpath(codex)),
        *_candidate_dirs(home or Path.home()),
        *_SYSTEM_PATH,
    ]
    path: list[str] = []
    for f in folders:
        if f not in path and os.path.isdir(f) and _safe_owner(Path(f)):
            path.append(f)
    out["PATH"] = os.pathsep.join(path)
    return out


def _run(argv: list[str], timeout: float = 15) -> subprocess.CompletedProcess | None:
    """Run a Codex CLI command: trimmed environment, home folder as the working
    folder (no project config from wherever the brain was started)."""
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=child_env(argv[0]),
            cwd=str(Path.home()),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def login_status(codex: str, run: Callable[..., Any] = _run) -> str:
    """ "chatgpt", "api-key", "signed-out" or "unknown". Runs `codex login status`
    and classifies its words; the output itself is never returned or printed."""
    r = run([codex, "login", "status"])
    if r is None:
        return "unknown"
    text = f"{r.stdout or ''}\n{r.stderr or ''}".lower()
    if r.returncode != 0 or "not logged in" in text:
        return "signed-out"
    if "chatgpt" in text:
        return "chatgpt"
    if "api key" in text:
        return "api-key"
    return "unknown"


def available_features(codex: str, run: Callable[..., Any] = _run) -> set[str]:
    r = run([codex, "features", "list"])
    if r is None or r.returncode != 0:
        return set()
    return {line.split()[0] for line in r.stdout.splitlines() if line.strip()}


MCP_LIST_FAILED = "could not list Codex MCP servers, so 2PixelPilot cannot turn them off"


def mcp_server_names(codex: str, run: Callable[..., Any] = _run, flags: Sequence[str] = ()) -> list[str] | None:
    """Names of every MCP server in the user's Codex config (only the names are
    kept), or None when the list cannot be read completely. `flags` are the
    app-server's `--disable` flags: with plugins off, plugin servers are gone,
    and an override for a server Codex does not have makes it refuse to start."""
    r = run([codex, *flags, "mcp", "list", "--json"])
    if r is None or r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    names = []
    for s in data:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"]:
            return None  # an entry we cannot name is a server we cannot turn off
        names.append(s["name"])
    return names


def launch_argv(codex: str, run: Callable[..., Any] = _run) -> list[str]:
    """The locked-down `codex app-server` command line. Raises ProviderError when
    this Codex cannot be locked down (fail closed)."""
    features = available_features(codex, run)
    missing = [f for f in REQUIRED_DISABLED if f not in features]
    if missing:
        raise ProviderError(
            f"this Codex CLI cannot turn off {', '.join(missing)}, so 2PixelPilot will not run it. "
            "Update Codex (`codex --version`) and try again."
        )
    flags = [x for f in DISABLE_FEATURES if f in features for x in ("--disable", f)]
    names = mcp_server_names(codex, run, flags)
    if names is None:
        raise ProviderError(MCP_LIST_FAILED)
    argv = [codex, "app-server", *flags, "-c", 'web_search="disabled"']
    for name in names:  # every server, also those already off: the override is what we can prove
        if not _BARE_KEY.match(name):
            raise ProviderError(
                f"cannot turn off the Codex MCP server {name!r} for 2PixelPilot; rename or disable "
                "it in ~/.codex/config.toml"
            )
        argv += ["-c", f"mcp_servers.{name}.enabled=false"]
    return argv


def disabled_mcp_servers(argv: Sequence[str]) -> set[str]:
    """The MCP server names `launch_argv` turned off."""
    return {
        a[len("mcp_servers.") : -len(".enabled=false")]
        for a in argv
        if a.startswith("mcp_servers.") and a.endswith(".enabled=false")
    }


async def verify_no_mcp(client: "CodexClient", disabled: set[str]) -> None:
    """Ask the running app-server which MCP servers it has. Every one must be a
    server 2PixelPilot turned off, with no tools. Anything else, or no answer,
    stops the provider before any thread starts (fail closed)."""
    cursor = None
    for _ in range(50):
        params: dict[str, Any] = {"detail": "toolsAndAuthOnly"}
        if cursor:
            params["cursor"] = cursor
        try:
            page = await client.request("mcpServerStatus/list", params, timeout=30)
        except ProviderError as exc:
            raise ProviderError(
                f"could not confirm that Codex MCP servers are off ({exc}), so 2PixelPilot will not use this Codex"
            ) from exc
        data = page.get("data") if isinstance(page, dict) else None
        if not isinstance(data, list):
            raise ProviderError("could not confirm that Codex MCP servers are off (unexpected answer)")
        for server in data:
            name = server.get("name") if isinstance(server, dict) else None
            if name not in disabled or server.get("tools"):
                raise ProviderError(
                    f"the Codex MCP server {name!r} is still on, so 2PixelPilot will not use this Codex. "
                    "Disable it in ~/.codex/config.toml"
                )
        cursor = page.get("nextCursor")
        if not cursor:
            return
    raise ProviderError("could not confirm that Codex MCP servers are off (too many pages)")


# ---------------------------------------------------------------------- transport
class Transport:
    """One JSON-RPC peer: newline-delimited JSON objects."""

    async def send(self, msg: dict) -> None:
        raise NotImplementedError

    async def recv(self) -> dict | None:
        """Next message, or None when the peer is gone."""
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError

    def stderr_tail(self) -> str:
        return ""


_LIVE_PIDS: set[int] = set()


@atexit.register
def _kill_leftovers() -> None:
    for pid in list(_LIVE_PIDS):
        try:
            os.kill(pid, 15)
        except OSError:
            pass


class ProcessTransport(Transport):
    """Runs the Codex CLI as a child process and speaks JSON-RPC on its stdio."""

    def __init__(self, argv: list[str], cwd: str | None = None, env: dict[str, str] | None = None):
        self.argv, self.cwd = argv, cwd
        self.env = child_env(argv[0]) if env is None else env
        self.proc: asyncio.subprocess.Process | None = None
        self._err: deque[str] = deque(maxlen=20)
        self._err_task: asyncio.Task | None = None

    async def start(self) -> None:
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.argv,
                cwd=self.cwd,
                env=self.env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=32 * 1024 * 1024,
            )
        except OSError as exc:
            raise ProviderError(f"could not start the Codex CLI ({exc.strerror or exc})") from exc
        _LIVE_PIDS.add(self.proc.pid)
        self._err_task = asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        while line := await self.proc.stderr.readline():
            self._err.append(line.decode("utf-8", "replace").rstrip())

    def stderr_tail(self) -> str:
        return " | ".join(list(self._err)[-3:])[-400:]

    async def send(self, msg: dict) -> None:
        if not self.proc or not self.proc.stdin or self.proc.stdin.is_closing():
            raise ProviderError("the Codex CLI is not running")
        self.proc.stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode())
        try:
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise ProviderError("the Codex CLI closed its input") from exc

    async def recv(self) -> dict | None:
        assert self.proc and self.proc.stdout
        while True:
            try:
                line = await self.proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue  # an oversized line: skip it rather than stall
            if not line:
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                return msg

    async def close(self) -> None:
        p = self.proc
        if p is None:
            return
        if p.returncode is None:
            try:
                if p.stdin and not p.stdin.is_closing():
                    p.stdin.close()
                async with asyncio.timeout(2):
                    await p.wait()
            except (TimeoutError, ProcessLookupError, OSError):
                try:
                    p.kill()
                    await p.wait()
                except ProcessLookupError:
                    pass
        _LIVE_PIDS.discard(p.pid)
        if self._err_task:
            self._err_task.cancel()


# ------------------------------------------------------------------ JSON-RPC client
class CodexClient:
    """JSON-RPC client for `codex app-server`. Routes server requests and
    notifications to the thread they belong to."""

    def __init__(self, transport: Transport):
        self.t = transport
        self._next = 0
        self._pending: dict[Any, asyncio.Future] = {}
        self._threads: dict[str, asyncio.Queue] = {}
        self._reader: asyncio.Task | None = None
        self.closed = False
        self.account: dict | None = None
        self.loop = asyncio.get_running_loop()

    async def start(self) -> None:
        self._reader = asyncio.create_task(self._read_loop())
        await self.request(
            "initialize",
            {
                "clientInfo": {"name": "pixelpilot", "title": "2PixelPilot", "version": __version__},
                "capabilities": {"experimentalApi": True},  # needed for dynamicTools
            },
            timeout=30,
        )
        await self.t.send({"method": "initialized"})
        acct = await self.request("account/read", {}, timeout=30)
        self.account = acct.get("account") if isinstance(acct, dict) else None

    async def _read_loop(self) -> None:
        try:
            while (msg := await self.t.recv()) is not None:
                if "method" in msg:
                    tid = (msg.get("params") or {}).get("threadId") if isinstance(msg.get("params"), dict) else None
                    q = self._threads.get(tid) if tid else None
                    if q is not None:
                        q.put_nowait(msg)
                    elif "id" in msg:  # a server request for no thread we run: refuse it
                        await self._refuse(msg)
                elif "id" in msg:
                    fut = self._pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
        except ProviderError:
            pass
        finally:
            self.closed = True
            gone = ProviderError(
                "the Codex CLI stopped" + (f": {self.t.stderr_tail()}" if self.t.stderr_tail() else "")
            )
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(gone)
            self._pending.clear()
            for q in self._threads.values():
                q.put_nowait(None)

    async def _refuse(self, msg: dict) -> None:
        await self.reply(msg, error={"code": -32601, "message": "not supported by 2PixelPilot"})

    async def request(self, method: str, params: dict, timeout: float = 60) -> Any:
        if self.closed:
            raise ProviderError("the Codex CLI is not running")
        self._next += 1
        rid = self._next
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self.t.send({"method": method, "id": rid, "params": params})
        try:
            # asyncio.timeout, not wait_for: on Python 3.11 wait_for drops a
            # cancel that lands as the reply arrives (see stream()).
            async with asyncio.timeout(timeout):
                msg = await fut
        except TimeoutError as exc:
            self._pending.pop(rid, None)
            raise ProviderError(f"the Codex CLI did not answer {method} in {timeout:.0f} s") from exc
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {}
            raise ProviderError(codex_error(f"Codex {method} failed", err, None))
        return msg.get("result")

    async def reply(self, request: dict, result: Any = None, error: dict | None = None) -> None:
        body: dict[str, Any] = {"id": request["id"]}
        body.update({"error": error} if error is not None else {"result": result})
        try:
            await self.t.send(body)
        except ProviderError:
            pass

    def subscribe(self, thread_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._threads[thread_id] = q
        if self.closed:
            q.put_nowait(None)
        return q

    def unsubscribe(self, thread_id: str) -> None:
        self._threads.pop(thread_id, None)

    async def close(self) -> None:
        self.closed = True
        await self.t.close()
        if self._reader:
            self._reader.cancel()


# One app-server per command line, on the event loop that started it.
_CLIENTS: dict[tuple[str, ...], CodexClient] = {}
_LOCKS: dict[tuple[str, ...], tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = {}


async def shared_client(
    argv: list[str], cwd: str | None, transport_factory: Callable[[list[str], str | None], Transport] | None = None
) -> CodexClient:
    loop = asyncio.get_running_loop()
    key = tuple(argv)
    if key not in _LOCKS or _LOCKS[key][0] is not loop:
        _LOCKS[key] = (loop, asyncio.Lock())
    async with _LOCKS[key][1]:
        client = _CLIENTS.get(key)
        if client is not None and not client.closed and client.loop is loop:
            return client
        if transport_factory is not None:
            transport = transport_factory(argv, cwd)
        else:
            transport = ProcessTransport(argv, cwd)
        if hasattr(transport, "start"):
            await transport.start()
        client = CodexClient(transport)
        try:
            await client.start()
            await verify_no_mcp(client, disabled_mcp_servers(argv))
        except BaseException:
            await client.close()
            raise
        if not client.account:
            # A signed-out app-server is never kept: it read the login once at
            # start, so after `codex login` the next request must start a new
            # one to see it (public #1533).
            await client.close()
            raise ProviderError(f"the Codex CLI is not signed in. {SIGN_IN_HINT}")
        _CLIENTS[key] = client
        return client


async def close_all() -> None:
    """Stop every app-server this process started (tests, shutdown)."""
    for key, client in list(_CLIENTS.items()):
        _CLIENTS.pop(key, None)
        await client.close()
    _LOCKS.clear()


# ------------------------------------------------------------------------ provider
def split_lines(raw: Any) -> list[str]:
    """Tool arguments -> clean command lines (strings only, no blank lines, capped)."""
    items = raw.get("lines") if isinstance(raw, dict) else raw
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items[:MAX_LINES_PER_CALL]:
        if not isinstance(item, str):
            continue
        for line in item.replace("\r", "\n").split("\n"):
            line = line.strip()
            if line:
                out.append(line[:MAX_LINE_CHARS])
    return out[:MAX_LINES_PER_CALL]


def build_input(messages: Sequence[Message], images: Sequence[Frame], keep: bool = False) -> tuple[str, list[dict]]:
    """(instructions, turn input). Images go inline as data URLs, never to disk.
    keep: the instructions for a turn that stays open between steps."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    convo = [m for m in messages if m.role != "system" and m.content]
    if len(convo) == 1:
        text = convo[0].content
    else:
        text = "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    items: list[dict] = [{"type": "image", "url": f.data_url()} for f in images]
    items.append(
        {"type": "text", "text": text or "Look at the screen and choose the next commands.", "text_elements": []}
    )
    return (KEEP_PREAMBLE if keep else TOOL_PREAMBLE) + system, items


def answer_items(text: str, images: Sequence[Frame]) -> list[dict]:
    """A step's request and screenshots as the answer to the open tool call:
    the text first, then the images (KEEP_SCRIPT splits them at "\\ndata:image/",
    so the text itself must never hold that)."""
    text = text.replace("\ndata:image/", "\n data:image/")
    return [
        {"type": "inputText", "text": KEEP_NOTE + text},
        *({"type": "inputImage", "imageUrl": f.data_url()} for f in images),
    ]


def rate_limited(err: Any) -> bool:
    """Codex is waiting because OpenAI answered 429 (too many requests)."""
    try:
        raw = json.dumps(err)
    except (TypeError, ValueError):
        raw = str(err)
    return bool(re.search(r"\b429\b|too many requests|rate.?limit", raw, re.I))


def note(line: str) -> None:
    """One line on stderr, which the app keeps as brain.log. Never screen or task text."""
    print(f"codex: {line}", file=sys.stderr, flush=True)


class CodexTurnError(ProviderError):
    """Codex or the model service failed this turn (not a tool 2PixelPilot refuses)."""


class LiveTurn:
    """A Codex turn left open between planner steps.

    The model called pixelpilot_commands and 2PixelPilot has not answered yet:
    the answer is the next step's request and screenshot. So a task is one
    turn, however many steps it takes, and a task that follows soon after
    goes on in it. It ends when nobody continues it for KEEP_IDLE_S, when it
    grows past the caps above, when the instructions or the model change, and
    on any stop or error."""

    def __init__(self, client: "CodexClient", key: tuple, thread_id: str, queue: asyncio.Queue):
        self.client, self.key, self.thread_id, self.queue = client, key, thread_id, queue
        self.turn_id = ""
        self.call: dict | None = None  # the unanswered item/tool/call request
        self.calls_seen: set[str] = set()
        self.steps = 0
        self.input_tokens = 0
        self.spent = False  # too large to go on (the caps above)
        self.timer: asyncio.TimerHandle | None = None
        self.ended = False

    def usage(self, params: dict) -> dict:
        last = (params.get("tokenUsage") or {}).get("last") or {}
        tokens = last.get("inputTokens")
        if isinstance(tokens, int) and not isinstance(tokens, bool):
            if tokens >= KEEP_MAX_INPUT_TOKENS or (
                self.input_tokens and tokens - self.input_tokens > KEEP_MAX_STEP_TOKENS
            ):
                self.spent = True
            self.input_tokens = tokens
        return last

    def ready(self, client: "CodexClient", key: tuple) -> bool:
        """Can the next step go on in this turn?"""
        if self.ended or self.call is None or self.client is not client or client.closed or self.key != key:
            return False
        while True:  # what arrived while it waited: only bookkeeping may have
            try:
                msg = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if msg is None or "id" in msg or msg.get("method") in ("turn/completed", "error"):
                return False
            params = msg.get("params") or {}
            if msg.get("method") == "thread/tokenUsage/updated":
                self.usage(params)
            elif msg.get("method") == "item/started":
                item = params.get("item") or {}
                if item.get("type") not in ALLOWED_ITEMS or (
                    item.get("type") == "dynamicToolCall" and item.get("tool") != TOOL_NAME
                ):
                    return False  # Codex began something 2PixelPilot does not allow: the turn is stopped
        return self.steps < KEEP_MAX_STEPS and not self.spent

    def end(self, interrupt: bool = True) -> None:
        """Stop Codex's side and forget the turn. Fire and forget, so a
        cancel or a stop is never held up."""
        if self.ended:
            return
        self.ended = True
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        client, call, self.call = self.client, self.call, None
        client.unsubscribe(self.thread_id)
        interrupt = interrupt and bool(self.turn_id)
        if client.closed or not (interrupt or call):
            return

        async def stop() -> None:
            stopping = None
            if interrupt:
                stopping = asyncio.ensure_future(
                    client.request("turn/interrupt", {"threadId": self.thread_id, "turnId": self.turn_id}, timeout=5)
                )
                await asyncio.sleep(0)  # the interrupt goes out before the answer below
            if call is not None:
                await client.reply(
                    call,
                    {
                        "success": False,
                        "contentItems": [{"type": "inputText", "text": "2PixelPilot closed this turn."}],
                    },
                )
            if stopping is not None:
                try:
                    await stopping
                except ProviderError:
                    pass

        try:
            task = asyncio.ensure_future(stop())
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
        except RuntimeError:
            pass  # the event loop is already shutting down


class CodexConnection:
    """An accepted session's active process, and the turn it keeps open
    between steps. Never cache a failed launch."""

    def __init__(self, binary: str | None, workdir: str | None):
        self.key = (binary, workdir)
        self.lock = asyncio.Lock()
        self.client: CodexClient | None = None
        self.live: LiveTurn | None = None
        # Priming (ChatGPTProvider.prime): one in flight at most; `requests`
        # counts the steps asked for, so a primed turn that arrives after a
        # request began is dropped; `primed` is the parked turn no request
        # has used yet, and `unused` how many of those in a row nobody used.
        self.priming = False
        self.requests = 0
        self.primed: LiveTurn | None = None
        self.unused = 0

    def take(self, client: CodexClient, key: tuple) -> LiveTurn | None:
        """The open turn, when the next step can go on in it. One that
        cannot is ended. The caller owns it until it parks it again."""
        live, self.live = self.live, None
        if live is None:
            return None
        if live.timer is not None:
            live.timer.cancel()
            live.timer = None
        primed, self.primed = live is self.primed, None
        if live.ready(client, key):
            if primed:
                self.unused = 0
            return live
        if primed:
            self.unused += 1
        live.end()
        return None

    def park(self, live: LiveTurn) -> None:
        """Keep `live` for the next step, for KEEP_IDLE_S at most."""
        if self.live is not None and self.live is not live:
            self.live.end()
        self.live = live
        live.timer = asyncio.get_running_loop().call_later(KEEP_IDLE_S, self.expire, live)

    def expire(self, live: LiveTurn) -> None:
        if self.live is live:
            self.live = None
        if self.primed is live:
            self.primed = None
            self.unused += 1
        live.end()

    def close(self) -> None:
        """End the open turn now (the session is over)."""
        live, self.live = self.live, None
        if live is not None:
            live.end()


class ChatGPTProvider:
    """Plans with the user's ChatGPT plan through their own Codex CLI."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"
    # The tool result is complete when the parser accepts a terminal line.
    # No need to wait for Codex to write a second, unused chat reply.
    close_after_done = True
    # The app requests one tool call containing the entire batch. Other
    # consumers may still need trailing usage and completion notifications.
    single_batch = False
    # With single_batch: a task's steps share one open Codex turn (LiveTurn).
    keep_turn = True

    def __init__(
        self,
        model: str = "",
        *,
        codex_bin: str | None = None,
        workdir: str | None = None,
        effort: str = "low",
        speed: str = "",
        argv: list[str] | None = None,
        transport_factory: Callable[[list[str], str | None], Transport] | None = None,
        turn_timeout_s: float = 90.0,
        keep_turn: bool = True,
    ):
        self.model = "" if model in ("", "default") else model
        self.name = f"chatgpt:{self.model or 'default'}"
        self.codex_bin = codex_bin
        self.workdir = workdir
        self.effort = effort
        self.speed = speed
        self.connection = CodexConnection(codex_bin, workdir)
        self._argv = argv
        self._factory = transport_factory
        self.turn_timeout_s = turn_timeout_s
        self.keep_turn = keep_turn
        self._after_stall = False
        self.timing = StreamTiming()

    async def _client(self) -> CodexClient:
        # The app-server pool is keyed by argv. Building argv costs two CLI
        # subprocesses, so share discovery with a simultaneous warm-up too.
        async with self.connection.lock:
            client = self.connection.client
            if client is not None and not client.closed and client.loop is asyncio.get_running_loop():
                return client
            argv = self._argv  # injected by transport tests
            if argv is None:
                if not self.codex_bin:
                    raise ProviderError(ownership_issue() or INSTALL_HINT)
                argv = await asyncio.to_thread(launch_argv, self.codex_bin)
            if self.workdir:
                Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
            client = await shared_client(argv, self.workdir, self._factory)
            if not client.account:
                raise ProviderError(f"the Codex CLI is not signed in. {SIGN_IN_HINT}")
            self.connection.client = client
            return client

    async def warm(self) -> None:
        """Start the shared app-server now (no thread, no turn, nothing sent
        about the screen), so the first request does not wait for it. A
        failure here changes nothing: the first request reports it as before."""
        await self._client()

    def _thread_params(self, instructions: str) -> dict:
        p: dict[str, Any] = {
            "baseInstructions": instructions,
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "ephemeral": True,
            "dynamicTools": [TOOL_SPEC],
            "config": {"web_search": "disabled"},
            "serviceName": "pixelpilot",
        }
        if self.workdir:
            p["cwd"] = self.workdir
        if self.model:
            p["model"] = self.model
        if tier := SERVICE_TIERS.get(self.speed):
            p["serviceTier"] = tier
        return p

    async def models(self) -> list[dict]:
        """The models this ChatGPT plan offers in Codex (`model/list` rows)."""
        client = await self._client()
        rows: list[dict] = []
        cursor = None
        for _ in range(MAX_MODEL_PAGES):
            page = await client.request("model/list", {"cursor": cursor} if cursor else {}, timeout=20)
            page = page if isinstance(page, dict) else {}
            rows += [r for r in page.get("data") or [] if isinstance(r, dict)]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return rows

    async def _open(self, client: CodexClient, instructions: str, items: list[dict]) -> LiveTurn:
        """A new ephemeral thread with its turn started."""
        started = await client.request("thread/start", self._thread_params(instructions))
        thread_id = str(((started or {}).get("thread") or {}).get("id") or "")
        if not thread_id:
            raise ProviderError("Codex thread/start returned no thread id")
        live = LiveTurn(client, self._key(instructions), thread_id, client.subscribe(thread_id))
        try:
            turn_params: dict[str, Any] = {"threadId": thread_id, "input": items}
            if self.effort:
                turn_params["effort"] = self.effort
            turn = await client.request("turn/start", turn_params)
        except BaseException:
            client.unsubscribe(thread_id)
            raise
        live.turn_id = str(((turn or {}).get("turn") or {}).get("id") or "")
        return live

    def _key(self, instructions: str) -> tuple:
        """What an open turn was started with: a step that differs gets a new thread."""
        return (self.model, self.effort, self.speed, instructions)

    async def prime(self, system: str) -> bool:
        """Open the turn the next request will go on in, before the request
        is known: the user began to talk or opened the request field.

        The turn gets the planner's instructions and PRIME_TEXT, nothing of
        the screen and none of the user's words. The model makes its first
        tool call (the line in it is dropped, never run) and the turn is
        parked there like one a finished step left open: the request's first
        step is then the answer to that call, with no new thread and turn to
        start and the instructions already read. True when a turn is parked.

        Never in the way of a request: with a turn already open, or another
        priming under way, nothing starts; a request that begins before this
        turn reaches its call goes its own way and this turn is dropped. Any
        failure is silent: the request then starts as it always did."""
        conn = self.connection
        if not self.keep_turn or conn.live is not None or conn.priming:
            return False
        conn.priming = True
        asked = conn.requests
        live: LiveTurn | None = None
        try:
            client = await self._client()
            instructions, _ = build_input([Message("system", system)], (), keep=True)
            items = [{"type": "text", "text": PRIME_TEXT, "text_elements": []}]
            live = await self._open(client, instructions, items)
            deadline = asyncio.get_running_loop().time() + PRIME_BUDGET_S
            while True:
                async with asyncio.timeout_at(deadline):
                    msg = await live.queue.get()
                if msg is None:
                    return False
                method = msg.get("method")
                params = msg.get("params") or {}
                if "id" in msg:  # a request from Codex
                    if method != "item/tool/call" or params.get("tool") != TOOL_NAME or params.get("namespace"):
                        await self._deny(client, msg)
                        return False
                    live.calls_seen.add(str(params.get("callId") or ""))
                    live.call = msg  # answered by the request, or closed by end() below
                    if conn.requests != asked or conn.live is not None or client.closed:
                        return False  # a request came first and went its own way
                    conn.park(live)
                    conn.primed, live = live, None
                    return True
                if method == "item/started":
                    item = params.get("item") or {}
                    kind = item.get("type")
                    if kind not in ALLOWED_ITEMS or (kind == "dynamicToolCall" and item.get("tool") != TOOL_NAME):
                        return False
                elif method == "thread/tokenUsage/updated":
                    live.usage(params)
                elif method == "turn/completed" or (method == "error" and not params.get("willRetry")):
                    return False
        except (TimeoutError, ProviderError, OSError):
            return False
        finally:
            conn.priming = False
            if live is not None:
                live.end()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        conn = self.connection
        conn.requests += 1  # a turn being primed now is too late for this step (prime)
        client = await self._client()
        keep = bool(self.keep_turn and self.single_batch)
        instructions, items = build_input(messages, images, keep=keep)
        step_text = items[-1]["text"]
        live = conn.take(client, self._key(instructions)) if keep else None
        if live is not None and len(step_text) > KEEP_MAX_TEXT_CHARS:
            live.end()
            live = None
        resumed = live is not None  # this step goes on in the turn the last one left open
        parked = False  # the turn was left open for the next step
        finished = False
        sent_lines = 0
        text: list[str] = []
        # Each tool call runs once: Codex can deliver a call again (the same
        # callId), also after a retry (an `error` with willRetry), which
        # continues the reply rather than writing it again. The lines go out
        # as Deltas at their offset in the reply, so the brain passes on only
        # what did not already run (brain/stream_guard.py).
        attempt = 0
        attempt_len = 0
        loop = asyncio.get_running_loop()
        # A deadline per read, never around the yields below: those would
        # make it cancel the brain's own task. asyncio.timeout, not
        # wait_for: on Python 3.11, wait_for drops a cancel that lands as
        # the message arrives, and the brain then waits forever for a
        # turn it cancelled (an early done during the Codex turn).
        # Low-effort Fast app turns should not spend 90 seconds silently
        # waiting for the first tool call. Only a turn with no dispatched
        # commands can be retried, by Brain's normal single retry path.
        interactive = self.single_batch and self.speed == "fast" and self.effort in ("none", "minimal", "low")
        # Leave room for slower service on the one recovery attempt.
        budget = self.turn_timeout_s
        if interactive:
            budget = min(STALL_RETRY_BUDGET_S if self._after_stall else INTERACTIVE_BUDGET_S, budget)
        self._after_stall = False
        try:
            while True:  # twice at most: an open turn that ends without lines is asked again on a new thread
                if live is None:
                    live = await self._open(client, instructions, items)
                else:
                    call, live.call = live.call, None
                    await client.reply(call, {"success": True, "contentItems": answer_items(step_text, images)})
                self.timing.mark_headers()
                asked = loop.time()
                deadline = asked + budget
                try:
                    while True:
                        if deadline - loop.time() <= 0:
                            raise TimeoutError
                        async with asyncio.timeout_at(deadline):
                            msg = await live.queue.get()
                        if msg is None:
                            raise ProviderError(
                                "the Codex CLI stopped mid-turn"
                                + (f": {client.t.stderr_tail()}" if client.t.stderr_tail() else "")
                            )
                        method = msg.get("method")
                        params = msg.get("params") or {}
                        if "id" in msg:  # a request from Codex
                            if (
                                method == "item/tool/call"
                                and params.get("tool") == TOOL_NAME
                                and not params.get("namespace")
                            ):
                                call_id = str(params.get("callId") or "")
                                lines = split_lines(params.get("arguments"))
                                repeat = bool(call_id) and call_id in live.calls_seen
                                live.calls_seen.add(call_id)
                                if repeat:
                                    lines = []  # already queued: answer again, run nothing
                                if keep and lines:
                                    # No answer yet: the next step's request and
                                    # screenshot are the answer (LiveTurn).
                                    live.call = msg
                                    live.steps += 1
                                    conn.park(live)
                                    parked = True
                                else:
                                    await client.reply(msg, self._received(len(lines), keep))
                                for line in lines:
                                    self.timing.mark_token()
                                    sent_lines += 1
                                    yield Delta(line + "\n", attempt_len, attempt)
                                    attempt_len += len(line) + 1
                                if lines and self.single_batch:
                                    # The dispatcher owns these lines now, including
                                    # outstanding approvals. Nothing more is read
                                    # from Codex until the next step.
                                    return
                                continue
                            await self._deny(client, msg)
                            raise ProviderError(
                                f"Codex asked for {method or 'a tool'}, which 2PixelPilot does not allow; "
                                "the step was stopped"
                            )
                        if method == "item/started":
                            kind = (params.get("item") or {}).get("type")
                            tool = (params.get("item") or {}).get("tool")
                            if kind not in ALLOWED_ITEMS or (kind == "dynamicToolCall" and tool != TOOL_NAME):
                                raise ProviderError(
                                    f"Codex started a {kind} step, which 2PixelPilot does not allow; the step was stopped"
                                )
                        elif method == "item/agentMessage/delta":
                            text.append(str(params.get("delta") or ""))
                        elif method == "thread/tokenUsage/updated":
                            last = live.usage(params)
                            self.timing.input_tokens = last.get("inputTokens", self.timing.input_tokens)
                            self.timing.output_tokens = last.get("outputTokens", self.timing.output_tokens)
                        elif method == "error" and not params.get("willRetry"):
                            err = params.get("error") or {}
                            raise CodexTurnError(codex_error("Codex error", err, self.model))
                        elif method == "error":
                            # Codex retries the request but continues the reply: a
                            # tool call it finished was saved before it ran, so the
                            # retry does not write those lines again. Only the failed
                            # attempt's chat text is dropped. The lines already sent
                            # keep their place (attempt and offset unchanged), so a
                            # deliberate second "press tab" still runs; a call
                            # delivered twice is caught by its callId above.
                            text = []
                            if rate_limited(params.get("error")) and deadline < asked + self.turn_timeout_s:
                                # OpenAI told Codex to slow down, and Codex waits
                                # as long as it was told to. A new thread would
                                # only wait again, so this step waits here.
                                note("OpenAI asked Codex to slow down (429); waiting for it to go on")
                                deadline = min(
                                    max(deadline, loop.time() + RATE_LIMIT_WAIT_S), asked + self.turn_timeout_s
                                )
                        elif method == "turn/completed":
                            finished = True
                            t = params.get("turn") or {}
                            if t.get("status") == "failed":
                                err = t.get("error") or {}
                                raise CodexTurnError(codex_error("Codex turn failed", err, self.model))
                            break
                    if not (resumed and not sent_lines):
                        break
                    note("the open turn ended without commands; asking again on a new thread")
                except CodexTurnError as exc:
                    if not resumed or sent_lines:
                        raise
                    note(f"the open turn failed ({type(exc).__name__}); asking again on a new thread")
                # The turn left open by the last step is gone (the model ended
                # it, or the service dropped it) before it gave a line: the
                # same step on a new thread, as every step was before.
                live.end(interrupt=not finished)
                live, resumed, finished, text = None, False, False, []
            if not sent_lines and "".join(text).strip():
                # The model wrote its lines as chat text: the parser and the
                # safety gate decide what they are, as for any text provider.
                self.timing.mark_token()
                yield "".join(text).strip() + "\n"
        except TimeoutError as exc:
            if self.single_batch and live is not None and not sent_lines:
                self._after_stall = True
                raise PlanningTimeout(f"no commands from Codex within {budget:g} s") from exc
            raise ProviderError(f"the Codex turn took longer than {self.turn_timeout_s:.0f} s") from exc
        finally:
            if live is not None and not parked:
                # Finished, or stopped (Esc twice, a new utterance, an error):
                # stop Codex too, unless its turn already ended by itself.
                live.end(interrupt=not finished)
            self.timing.mark_done()

    @staticmethod
    def _received(count: int, keep: bool) -> dict:
        """The answer to a tool call whose lines 2PixelPilot took (or that had none)."""
        if keep:
            text = f"2PixelPilot received {count} line(s). Call {TOOL_NAME} again with this step's command lines."
        else:
            text = (
                f"2PixelPilot received {count} line(s). Each one goes through its safety "
                "gate; you will see the result in the next screenshot. End your turn now."
            )
        return {"success": True, "contentItems": [{"type": "inputText", "text": text}]}

    @staticmethod
    async def _deny(client: CodexClient, msg: dict) -> None:
        method = msg.get("method")
        if method in _V2_APPROVALS:
            await client.reply(msg, {"decision": "cancel"})
        elif method in _V1_APPROVALS:
            await client.reply(msg, {"decision": "abort"})
        else:
            await client.reply(msg, error={"code": -32601, "message": "not supported by 2PixelPilot"})


def create(model: str, config: Any) -> ChatGPTProvider:
    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".pixelpilot").expanduser()
    return ChatGPTProvider(
        model,
        codex_bin=find_codex(config),
        workdir=str(data_dir / "chatgpt-workdir"),
        effort=getattr(config, "codex_effort", "low"),
        speed=getattr(config, "codex_speed", ""),
        keep_turn=bool(getattr(config, "codex_keep_turn", True)),
    )
