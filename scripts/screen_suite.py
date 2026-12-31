"""Screen suite: does 2PixelPilot do what was meant in the app that is in front,
and how long does it take?

    .venv/bin/python scripts/screen_suite.py                       # every case once
    .venv/bin/python scripts/screen_suite.py --case mail-select-all-delete --runs 3
    .venv/bin/python scripts/screen_suite.py --provider fake:scripted --list

A person says "select all and delete it" with a mailbox in front. That means
the mailbox's own select-all box and its Delete button, not Cmd+A and the
Delete key. Each case here is such a request on a small web app drawn like a
real one (scripts/screens/pages: a mailbox, a file list, a document, a task
list) inside a fake macOS menu bar and browser window, so the frame is what
Drive captures from a full screen.

What is real: the brain (Hub, Session, planner loop, safety gate, the app's
wire protocol), and the planner model you name with --provider (by default the
ChatGPT plan through your own signed-in Codex CLI, as the app runs it, so
every run uses that plan). What is simulated: the screen and the input. A
headless browser with its own empty profile shows the page; clicks and keys go
to that page only (screens/chrome.py). The real mouse, keyboard, mailbox and
files are never touched. Confirmations are answered yes at once and counted.

Per case it reports: passed (the page's own state shows exactly what was asked
and nothing else), time from the request to the task ending, time to the
first input, planner turns, command lines, and confirmations asked.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import socket
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from screens.cases import BY_NAME, CASES  # noqa: E402
from screens.chrome import Chrome  # noqa: E402
from screens.client import SimClient  # noqa: E402

PAGES = ROOT / "scripts" / "screens" / "pages"
ACTS = {"click", "double", "drag", "scroll", "type", "press", "open", "hold", "release"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_log(runs_dir: Path, seen: set[Path]) -> list[dict]:
    events = []
    for p in sorted(set(runs_dir.glob("*.jsonl")) - seen):
        seen.add(p)
        events += [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    return events


async def run_case(case, chrome: Chrome, port: int, token: str, args, runs_dir: Path, seen: set[Path]) -> dict:
    await chrome.goto(f"file://{PAGES}/{case.page}")
    if case.setup:
        await chrome.js(case.setup)
        await asyncio.sleep(0.1)
    client = SimClient(
        chrome,
        port,
        token,
        approve=not args.deny,
        approve_after_s=args.approve_after,
        absent=args.absent,
        ax=not args.no_ax,
        front="Finder" if case.page.startswith("desktop") else "Google Chrome",
    )
    out: dict = {"case": case.name, "asks": []}
    t_start = time.monotonic()
    try:
        await client.connect(args.mode)
        for i, text in enumerate(case.asks):
            final = await client.ask(text, timeout=args.timeout, typing_s=args.typing if i == 0 else 0.0)
            ev = list(client.events)
            cmds = [e for e in ev if e["kind"] == "command"]
            acts = [e for e in cmds if e["line"].split()[0] in ACTS]
            ended = next((e["t"] for e in ev if e["kind"] in ("task", "timeout", "closed")), None)
            out["asks"].append(
                {
                    "text": text,
                    "state": final.get("state") or "timeout",
                    "seconds": ended,
                    "first_input_s": acts[0]["t"] if acts else None,
                    "lines": [e["line"] for e in cmds],
                    "confirms": [e["summary"] for e in ev if e["kind"] == "confirm"],
                    # With --absent: which questions went ahead by themselves, and which waited (and timed out).
                    "went_ahead": [e["summary"] for e in ev if e["kind"] == "confirm" and e.get("auto_s")],
                    "said": [e["text"] for e in ev if e["kind"] == "say"],
                    "errors": [f"{e.get('code')}: {e.get('message')}" for e in ev if e["kind"] == "error"],
                    "notes": final.get("notes"),
                }
            )
            await asyncio.sleep(0.3)
            if i < len(case.checkpoints):
                passed = bool(case.checkpoints[i](await chrome.state()))
                out["asks"][-1]["checkpoint_passed"] = passed
                if i == 0:
                    out["first_step_passed"] = passed
                if not passed:
                    break
    finally:
        state = await chrome.state()
        await client.close()
    await asyncio.sleep(0.3)  # the session closes its log
    log = read_log(runs_dir, seen)
    turns = [e for e in log if e.get("type") == "turn_done"]
    out.update(
        passed=all(ask.get("checkpoint_passed", True) for ask in out["asks"]) and bool(case.check(state)),
        seconds=round(sum(a["seconds"] or args.timeout for a in out["asks"]), 2),
        first_input_s=out["asks"][0]["first_input_s"],
        turns=len(turns),
        ttft_ms=[round(e["ttft_ms"]) for e in turns if isinstance(e.get("ttft_ms"), (int, float))],
        input_tokens=[e.get("input_tokens") for e in turns],
        lines=sum(len(a["lines"]) for a in out["asks"]),
        confirms=sum(len(a["confirms"]) for a in out["asks"]),
        ax_queries=client.ax_queries,
        page_log=state.get("log", []),
        sent=state.get("sent"),
        went_ahead=sum(len(a["went_ahead"]) for a in out["asks"]),
        wall_s=round(time.monotonic() - t_start, 2),
    )
    if args.keep_contexts:
        out["contexts"] = [e.get("context") for e in log if e.get("type") == "turn"]
    return out


async def main_async(args) -> dict:
    from websockets.asyncio.server import serve

    from pixelpilot.config import load_config
    from pixelpilot.safety import acting
    from pixelpilot.server import Hub

    scratch = Path(args.scratch or tempfile.mkdtemp(prefix="pp-screen-suite-")).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    runs_dir = scratch / "runs"
    empty = scratch / "config.toml"
    empty.write_text("", encoding="utf-8")
    # The suite's own acting lock, so the real app is never refused a task while this runs.
    acting.lock_path = lambda: scratch / acting.FILE_NAME
    for k in [k for k in os.environ if k.startswith("PIXELPILOT_")]:
        del os.environ[k]
    overrides = {
        "provider": args.provider,
        "decider": args.decider,
        "runs_dir": str(runs_dir),
        "data_dir": str(scratch / "data"),
        "stt": "fake:",
    }
    if args.confirm_auto:
        overrides["confirm_auto_s"] = args.confirm_auto
    if args.provider.startswith("chatgpt:"):
        overrides["codex_speed"] = args.codex_speed
        if args.codex_effort is not None:
            overrides["codex_effort"] = args.codex_effort
    cfg = load_config(str(empty), overrides)
    cfg.log_sessions = True
    token = secrets.token_hex(32)
    hub = Hub(cfg, owner_token=token)
    port = free_port()
    cases = [BY_NAME[n] for n in args.case] if args.case else CASES
    chrome = Chrome()
    await chrome.start()
    if not args.cold:
        # The app is long running when a request arrives: its planner's own
        # process (the Codex app-server) is already up. Start it here too, so
        # the first case is not the only one that pays for that.
        from pixelpilot.providers import get_provider

        warm = getattr(get_provider(cfg.provider, cfg), "warm", None)
        if warm is not None:
            t0 = time.monotonic()
            await warm()
            print(f"planner warmed in {time.monotonic() - t0:.1f} s", flush=True)
    results: list[dict] = []
    seen: set[Path] = set()
    try:
        async with serve(hub.websocket, "127.0.0.1", port, max_size=16 << 20, origins=[None]):
            for case in cases:
                for i in range(1, args.runs + 1):
                    try:
                        r = await run_case(case, chrome, port, token, args, runs_dir, seen)
                    except Exception as exc:  # a broken run is a result, not the end of the suite
                        r = {
                            "case": case.name,
                            "passed": False,
                            "error": f"{type(exc).__name__}: {exc}"[:300],
                            "asks": [],
                        }
                    r["run"] = i
                    results.append(r)
                    lines = " | ".join("; ".join(a["lines"]) for a in r["asks"])
                    print(
                        f"{case.name} {i}: {'PASS' if r['passed'] else 'FAIL'} {r.get('seconds')} s, first input "
                        f"{r.get('first_input_s')} s, turns {r.get('turns')}, confirms {r.get('confirms')}"
                        f"{' (' + str(r.get('went_ahead')) + ' went ahead unanswered)' if args.absent else ''}"
                        f"{' ERROR ' + r['error'] if r.get('error') else ''}\n    {lines[:600]}",
                        flush=True,
                    )
                    for a in r["asks"]:
                        for e in a["errors"] + [f"said: {s}" for s in a["said"]]:
                            print(f"    {e[:300]}", flush=True)
    finally:
        await chrome.close()
        try:
            from pixelpilot.providers import chatgpt

            await chatgpt.close_all()
        except Exception:
            pass
    return {
        "provider": args.provider,
        "decider": args.decider,
        "mode": args.mode,
        "label": args.label,
        "results": results,
    }


def summary(report: dict) -> str:
    rows = report["results"]
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["case"], []).append(r)
    out = [f"{'case':<28}{'pass':>6}{'time s':>9}{'first s':>9}{'turns':>7}{'lines':>7}{'asks':>6}"]

    def med(rs, key):
        xs = [r[key] for r in rs if isinstance(r.get(key), (int, float))]
        return f"{statistics.median(xs):.1f}" if xs else "-"

    for name, rs in by.items():
        ok = sum(1 for r in rs if r["passed"])
        out.append(
            f"{name:<28}{f'{ok}/{len(rs)}':>6}{med(rs, 'seconds'):>9}{med(rs, 'first_input_s'):>9}"
            f"{med(rs, 'turns'):>7}{med(rs, 'lines'):>7}{med(rs, 'confirms'):>6}"
        )
    passed = sum(1 for r in rows if r["passed"])
    out.append(
        f"{'all':<28}{f'{passed}/{len(rows)}':>6}{med(rows, 'seconds'):>9}{med(rows, 'first_input_s'):>9}"
        f"{med(rows, 'turns'):>7}{med(rows, 'lines'):>7}{med(rows, 'confirms'):>6}"
    )
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--case", action="append", choices=sorted(BY_NAME), help="run only this case (repeatable)")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--provider", default="chatgpt:gpt-6.1-terra")
    ap.add_argument("--decider", default="local")
    ap.add_argument("--codex-speed", default="fast", choices=["fast", "standard"])
    ap.add_argument("--codex-effort", default=None)
    ap.add_argument("--mode", default="drive", choices=["drive", "background", "dry-run"])
    ap.add_argument("--timeout", type=float, default=150.0, help="seconds one request may take")
    ap.add_argument("--approve-after", type=float, default=0.0, help="seconds before a confirmation is answered")
    ap.add_argument("--deny", action="store_true", help="answer every confirmation no")
    ap.add_argument(
        "--absent",
        action="store_true",
        help="nobody answers a confirmation: one that offers auto_s goes ahead after it, any other times out",
    )
    ap.add_argument("--confirm-auto", type=float, default=0.0, help="the brain's confirm_auto_s (0 = off)")
    ap.add_argument(
        "--typing",
        type=float,
        default=0.0,
        help="seconds the request field is open before a case's first request is sent (the user types it)",
    )
    ap.add_argument("--no-ax", action="store_true", help="answer ax.query with no elements (Accessibility not granted)")
    ap.add_argument("--cold", action="store_true", help="do not start the planner's process before the first case")
    ap.add_argument("--keep-contexts", action="store_true", help="keep each turn's planner context in the result file")
    ap.add_argument("--label", default="run")
    ap.add_argument("--scratch", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list:
        for c in CASES:
            print(f"{c.name:<33} {c.page.split('?')[0]:<19} {' -> '.join(c.asks)}")
        return 0
    report = asyncio.run(main_async(args))
    print("\n" + summary(report))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0 if all(r["passed"] for r in report["results"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
