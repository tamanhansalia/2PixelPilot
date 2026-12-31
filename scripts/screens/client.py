"""A stand-in for the Mac app, for the screen suite: it speaks the app's wire
protocol to a real brain, shows it a headless browser page as the screen and
runs the brain's command lines on that page (screens/chrome.py).

It reports what the app would: Google Chrome in front, the pointer, and the
focused element. It answers a confirmation the way `approve` says, after
`approve_after_s`, and counts every one.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import secrets
import struct
import time
import uuid

from PIL import Image, ImageChops, ImageDraw

from pixelpilot.commands import parse_line
from pixelpilot.draw import ALL_DRAW_VERBS

from .chrome import MODS, H, W, Chrome, allowed_press

HEADER = struct.Struct(">BdI")
# What the Mac app's ax.query answers for the app in front: its windows' named
# controls, text and rows, by accessibility role, in frame px (the app reads
# them from the browser's accessibility tree; LiveSupport.swift `collect`).
# Here the same list is read from the page: a control counts only by its tag
# or its `role` attribute, as the browser would report it.
_AX_LIST = """JSON.stringify(((focused) => {
  const out = [];
  const clip = (s) => (s || "").replace(/\\s+/g, " ").trim().slice(0, 120);
  const roleOf = (e) => {
    const r = (e.getAttribute("role") || "").toLowerCase(), t = e.tagName, ty = (e.type || "").toLowerCase();
    if (r === "button" || t === "BUTTON") return "AXButton";
    if (r === "checkbox" || (t === "INPUT" && ty === "checkbox")) return "AXCheckBox";
    if (r === "link" || (t === "A" && e.hasAttribute("href"))) return "AXLink";
    if (r === "menuitem") return "AXMenuItem";
    if (r === "tab") return "AXRadioButton";
    if (r === "row" || t === "TR") return "AXRow";
    if (r === "combobox") return "AXComboBox";
    if (r === "searchbox" || (t === "INPUT" && ty === "search")) return "AXSearchField";
    if (t === "INPUT" && ["text", "email", "url", "tel"].includes(ty)) return "AXTextField";
    if (t === "TEXTAREA" || (e.isContentEditable && !(e.parentElement && e.parentElement.isContentEditable))) return "AXTextArea";
    if (!e.children.length && clip(e.textContent)) return "AXStaticText";
    return "";
  };
  for (const e of document.querySelectorAll("body *")) {
    if (out.length >= 300) break;
    const role = roleOf(e);
    let leaf = null;
    // Words beside other elements ("<b>Subject</b> - first line") are a text of their own on a Mac.
    if (!role && e.children.length && !["SCRIPT", "STYLE"].includes(e.tagName)) {
      for (const n of e.childNodes) {
        if (n.nodeType !== 3 || !clip(n.textContent)) continue;
        const range = document.createRange(); range.selectNodeContents(n);
        const r = range.getBoundingClientRect();
        if (r.width <= 1 || r.height <= 1 || r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth) continue;
        out.push({role: "AXStaticText", value: clip(n.textContent), x: Math.max(0, Math.round(r.left)), y: Math.max(0, Math.round(r.top)), w: Math.round(r.width), h: Math.round(r.height)});
      }
    }
    if (!role) continue;
    const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
    if (r.width <= 1 || r.height <= 1 || r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth) continue;
    if (cs.visibility === "hidden" || cs.display === "none") continue;
    const el = {role, x: Math.max(0, Math.round(r.left)), y: Math.max(0, Math.round(r.top)), w: Math.round(r.width), h: Math.round(r.height)};
    const label = clip(e.getAttribute("aria-label") || e.labels?.[0]?.innerText || e.getAttribute("title"));
    const text = clip(e.textContent);
    if (role === "AXStaticText") {
      el.value = text;
      if (focused && e.closest("[role=status], [role=alert]")) el.role = "AXStatus";
      // Its box is the words', as on a Mac, not the whole column's.
      const words = document.createRange(); words.selectNodeContents(e);
      const w = words.getBoundingClientRect(), right = Math.min(r.right, w.right), left = Math.max(r.left, w.left, 0);
      if (right - left > 1) { el.x = Math.round(left); el.w = Math.round(right - left); }
    }
    else if (["AXTextField", "AXSearchField", "AXTextArea", "AXComboBox"].includes(role)) {
      if (focused && e === document.activeElement && !e.disabled && !e.readOnly) el.focused = true;
      if (label) el.label = label;
      if (e.getAttribute("placeholder")) el.placeholder = clip(e.getAttribute("placeholder"));
      const v = clip(e.value !== undefined ? e.value : e.textContent);
      if (v) el.value = v;
    } else if (role === "AXRow") { if (label) el.label = label; }
    else if (label || text) {
      el.title = label || text;
      if (!e.children.length && text) leaf = {role: "AXStaticText", x: el.x + 2, y: el.y + 2, w: Math.max(2, el.w - 4), h: Math.max(2, el.h - 4), value: text};
    }
    else {
      const row = e.closest("[role=row], tr");
      if (row) el.ancestor = clip(row.textContent).slice(0, 60);
    }
    const around = e.closest("dialog[open], [role=dialog], [role=alertdialog]");
    if (around) {
      const info = {layer: "dialog", dialog: simDialogText(around)};
      Object.assign(el, info);
      if (leaf) Object.assign(leaf, info);
    }
    out.push(el);
    if (leaf) out.push(leaf);
  }
  return out;
})(%s))"""
AX_JS = _AX_LIST % "false"
FOCUSED_AX_JS = _AX_LIST % "true"
# One point (`ax.query` with `at`), as a Chromium page answers the Mac app's
# hit test: the text under the point when there is some, then every element
# up the tree that Accessibility would list, up to and including the first
# control. A plain div or span is left out of that tree; a paragraph, a list
# item, a table cell, and anything given a label or a tab stop without a
# role, is a group.
AX_AT_JS = """JSON.stringify(((X, Y) => {
  const clip = (s) => (s || "").replace(/\\s+/g, " ").trim().slice(0, 120);
  const CONTROLS = ["AXButton", "AXCheckBox", "AXLink", "AXMenuItem", "AXRadioButton", "AXSearchField", "AXTextField", "AXTextArea", "AXComboBox"];
  const roleOf = (e) => {
    const r = (e.getAttribute("role") || "").toLowerCase(), t = e.tagName, ty = (e.type || "").toLowerCase();
    if (r === "button" || t === "BUTTON") return "AXButton";
    if (r === "checkbox" || (t === "INPUT" && ty === "checkbox")) return "AXCheckBox";
    if (r === "link" || (t === "A" && e.hasAttribute("href"))) return "AXLink";
    if (r === "menuitem") return "AXMenuItem";
    if (r === "tab") return "AXRadioButton";
    if (r === "row" || t === "TR") return "AXRow";
    if (r === "combobox") return "AXComboBox";
    if (r === "searchbox" || (t === "INPUT" && ty === "search")) return "AXSearchField";
    if (t === "INPUT" && ["text", "email", "url", "tel"].includes(ty)) return "AXTextField";
    if (t === "TEXTAREA" || (e.isContentEditable && !(e.parentElement && e.parentElement.isContentEditable))) return "AXTextArea";
    if (t === "IMG" || t === "svg") return "AXImage";
    if (["P", "LI", "TD", "TH", "H1", "H2", "H3", "LABEL", "UL", "OL", "TABLE"].includes(t)) return "AXGroup";
    if (r || e.hasAttribute("aria-label") || e.hasAttribute("tabindex")) return "AXGroup";
    return "";
  };
  const box = (r) => ({x: Math.max(0, Math.floor(r.left)), y: Math.max(0, Math.floor(r.top)),
                       w: Math.max(1, Math.ceil(r.right) - Math.max(0, Math.floor(r.left))),
                       h: Math.max(1, Math.ceil(r.bottom) - Math.max(0, Math.floor(r.top)))});
  let e = document.elementFromPoint(X, Y);
  if (!e) return [];
  const out = [];
  // The text itself, when the point is on it (never an input's own value).
  for (const n of e.childNodes) {
    if (n.nodeType !== 3 || !clip(n.textContent)) continue;
    const range = document.createRange();
    range.selectNodeContents(n);
    const r = range.getBoundingClientRect();
    if (r.left <= X && X < r.right && r.top <= Y && Y < r.bottom) { out.push({role: "AXStaticText", value: clip(n.textContent), ...box(r)}); break; }
  }
  for (; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
    const role = roleOf(e);
    if (!role) continue;
    const r = e.getBoundingClientRect();
    if (!(r.left <= X && X < r.right && r.top <= Y && Y < r.bottom)) break;
    const el = {role, ...box(r)};
    const label = clip(e.getAttribute("aria-label") || e.labels?.[0]?.innerText || e.getAttribute("title"));
    if (["AXTextField", "AXSearchField", "AXTextArea", "AXComboBox"].includes(role)) {
      if (label) el.label = label;
      if (e.getAttribute("placeholder")) el.placeholder = clip(e.getAttribute("placeholder"));
      const v = clip(e.value !== undefined ? e.value : e.textContent);
      if (v) el.value = v;
    } else if (label) el.label = label;
    else if (CONTROLS.includes(role) && clip(e.textContent)) el.title = clip(e.textContent);
    else if (CONTROLS.includes(role)) {
      const row = e.closest("[role=row], tr");
      if (row) el.ancestor = clip(row.textContent).slice(0, 60);
    }
    out.push(el);
    if (CONTROLS.includes(role)) break;
  }
  const around = document.elementFromPoint(X, Y).closest("dialog[open], [role=dialog], [role=alertdialog]");
  if (around) for (const el of out) Object.assign(el, {layer: "dialog", dialog: simDialogText(around)});
  return out;
})(%d, %d))"""
FOCUS_JS = """JSON.stringify((() => {
  const e = document.activeElement;
  if (!e || e === document.body) return {role: "AXWebArea", title: document.title};
  const name = e.getAttribute("aria-label") || e.labels?.[0]?.innerText || e.getAttribute("placeholder") || e.getAttribute("title") || "";
  const dialog = e.closest("dialog[open], [role=dialog], [role=alertdialog]");
  const context = dialog ? {context: simDialogText(dialog)} : {};
  if ((e.getAttribute("role") || "") === "combobox") return {role: "AXComboBox", title: name, ...context};
  if (e.tagName === "INPUT") return {role: /search/i.test(name) ? "AXSearchField" : "AXTextField", title: name, ...context};
  if (e.tagName === "TEXTAREA" || e.isContentEditable) return {role: "AXTextArea", title: name || document.title, ...context};
  if (dialog) return {role: e.tagName === "BUTTON" ? "AXButton" : "AXGroup", title: name || e.innerText, context: simDialogText(dialog)};
  return {role: "AXGroup", title: name || document.title};
})())"""


def changed_rect(before: bytes | None, after: bytes) -> list[int]:
    """[x, y, w, h] of what differs between two frames, [] when nothing does."""
    if before is None:
        return [0, 0, W, H]
    if before == after:
        return []
    a, b = Image.open(io.BytesIO(before)).convert("L"), Image.open(io.BytesIO(after)).convert("L")
    box = ImageChops.difference(a, b).point(lambda v: 255 if v > 24 else 0).getbbox()
    return [box[0], box[1], box[2] - box[0], box[3] - box[1]] if box else []


class SimClient:
    def __init__(
        self,
        chrome: Chrome,
        port: int,
        owner_token: str,
        *,
        approve: bool = True,
        approve_after_s: float = 0.0,
        absent: bool = False,
        ax: bool = True,
        front: str = "Google Chrome",
    ):
        self.chrome = chrome
        self.ax = ax  # answer ax.query with the page's controls, as the Mac app does with Accessibility granted
        self.port = port
        self.owner_token = owner_token
        self.approve = approve
        self.approve_after_s = approve_after_s
        # Nobody answers a confirmation: what the Mac app does then. One that
        # offers `auto_s` goes ahead after that long; any other times out.
        self.absent = absent
        self.ws = None
        self.t0 = time.monotonic()
        self.seq = 0
        self.last_jpeg: bytes | None = None
        self.last_sent = 0.0
        self.last_cmd = ""
        self.held = 0  # modifier bits held by `hold`
        self.front = front
        self.marks: list[tuple] = []  # the drawings on screen: (until, rect, label)
        self.events: list[dict] = []  # everything that happened, with times since the request
        self.asked_t: float | None = None
        self.done = asyncio.Event()
        self.final: dict = {}
        self.title = ""
        self._send_lock = asyncio.Lock()
        self._frame_lock = asyncio.Lock()  # a screenshot never overlaps an input: its capture time is true
        self.ax_queries = 0
        self.surface_key = secrets.token_bytes(16)  # one isolated window per session
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ wire
    def now(self) -> float:
        return time.monotonic() - self.t0

    async def event(self, kind: str, **data) -> None:
        async with self._send_lock:
            await self.ws.send(json.dumps(dict(type=kind, id=uuid.uuid4().hex, session="", ts=self.now(), data=data)))

    def note(self, kind: str, **data) -> None:
        since = None if self.asked_t is None else round(time.monotonic() - self.asked_t, 3)
        self.events.append({"t": since, "kind": kind, **data})

    async def frame(self, force: bool = False) -> None:
        """Send the page as it looks now, when it changed (or `force`: a heartbeat)."""
        async with self._frame_lock:
            captured = self.now()
            jpeg = self.drawn(await self.chrome.screenshot())
            rect = changed_rect(self.last_jpeg, jpeg)
            if not rect and not force:
                return
            self.seq += 1
            self.last_jpeg = jpeg
            self.last_sent = time.monotonic()
            async with self._send_lock:
                await self.ws.send(HEADER.pack(1, self.now(), self.seq) + jpeg)
            await self.event(
                "media.frame.meta",
                seq=self.seq,
                width=W,
                height=H,
                display=1,
                scale=1.0,
                changed_rect=rect,
                captured=captured,
            )

    def drawn(self, jpeg: bytes) -> bytes:
        self.marks = [m for m in self.marks if m[0] > time.monotonic()]
        if not self.marks:
            return jpeg
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
        pen = ImageDraw.Draw(im)
        for _, (x1, y1, x2, y2), label in self.marks:
            pen.rectangle((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), outline=(255, 59, 48), width=3)
            pen.text((min(x1, x2), max(y1, y2) + 4), label, fill=(255, 59, 48))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=70)
        return out.getvalue()

    async def open(self, what: str) -> bool:
        """Only the desktop and new tab can open another bundled page.
        No model-supplied path or URL goes to the browser."""
        current = await self.chrome.js("location.pathname.split('/').pop()")
        if current not in {"desktop.html", "newtab.html"}:
            return False
        page = "mail.html?brand=Gmail&host=mail.google.com" if "mail" in what.lower() else "newtab.html"
        await self.chrome.goto((await self.chrome.js("location.href")).rsplit("/", 1)[0] + "/" + page)
        self.front = "Google Chrome"
        return True

    async def state(self) -> None:
        focus = json.loads(await self.chrome.js(FOCUS_JS) or "{}")
        if self.last_cmd:
            focus["after_cmd"] = self.last_cmd
        x, y = self.chrome.pointer
        await self.event(
            "client.state",
            held=[],
            frontmost_app=self.front,
            frontmost_bundle="com.apple.finder" if self.front == "Finder" else "com.google.Chrome",
            pointer={"x": round(x), "y": round(y)},
            drive_consent=True,
            ax_focus=focus,
            apps_at_hand=["Finder", "Google Chrome", "Notes", "Music"],
        )

    async def capture_loop(self) -> None:
        """4 frames a second while the page changes (the app's Capture maxFPS),
        a heartbeat every 2 s. The time a screenshot takes is part of the
        quarter second: added to it, frames came slowly enough that a page
        that never holds still looked still between two of them."""
        due, missed = time.monotonic(), 0
        while True:
            due = max(due + 0.25, time.monotonic() + 0.02)
            await asyncio.sleep(due - time.monotonic())
            try:
                old = self.seq
                await self.frame(force=time.monotonic() - self.last_sent >= 2.0)
                if self.seq != old:
                    await self.state()  # asynchronous dialogs can take focus after a command's reply
                missed = 0
            except Exception:
                missed += 1  # a page that is just loading has no picture for a moment
                if missed > 8:
                    return

    # -------------------------------------------------------------- commands
    async def run_line(self, line: str) -> tuple[bool, str]:
        cmd = parse_line(line)
        verb, a = getattr(cmd, "verb", None), getattr(cmd, "args", {})
        c = self.chrome
        if verb is None:
            return False, "bad_command"
        if (
            verb == "copy"
            or (verb == "press" and not allowed_press(a["keys"], self.held))
            or (verb == "click" and a.get("button", "left") != "left")
        ):
            return False, "unsupported_command"
        if verb == "click":
            await c.click(a["x"], a["y"], a.get("button", "left"), a.get("count", 1), self.held)
        elif verb == "double":
            await c.click(a["x"], a["y"], "left", 2, self.held)
        elif verb == "move":
            await c.move(a["x"], a["y"])
        elif verb == "drag":
            await c.drag(a["x1"], a["y1"], a["x2"], a["y2"])
        elif verb == "scroll":
            await c.scroll(a["x"], a["y"], a.get("dx", 0), a.get("dy", 0))
        elif verb == "type":
            await c.type(a["text"])
        elif verb == "press":
            await c.press(list(a["keys"]), self.held)
        elif verb in ("hold", "release"):
            key = a.get("key")
            if key in MODS:
                self.held = self.held | MODS[key] if verb == "hold" else self.held & ~MODS[key]
            elif key == "all":
                self.held = 0
        elif verb == "wait":
            await asyncio.sleep(min(a.get("ms", 0), 10000) / 1000)
        elif verb == "open":
            if not await self.open(a.get("target") or a.get("name") or a.get("text") or line):
                return False, "open_not_found"
        elif verb == "clear":
            self.marks = []
        elif verb in ALL_DRAW_VERBS and "x" in a:
            # In the frames, as in the Mac app's Drive: a mark stays 6 s and fades.
            rect = (a["x"], a["y"], a["x"] + a.get("w", 80), a["y"] + a.get("h", 24))
            self.marks.append((time.monotonic() + 6.8, rect, str(a.get("label") or a.get("text") or "")))
        # Everything else (drawings, say, note, done) changes nothing in the page.
        return True, ""

    async def on_commands(self, data: dict) -> None:
        for c in data.get("cmds", []):
            line = c["line"]
            async with self._frame_lock:
                ok, error = await self.run_line(line)
                at = self.now()
            self.last_cmd = c["cmd_id"]
            self.note("command", line=line, ok=ok)
            result = dict(cmd_id=c["cmd_id"], ok=ok, at=at)
            if error:
                result["error"] = error
            await self.event("computer.command.results", results=[result])
            await asyncio.sleep(0.03)  # let the page paint what the input did
            await self.frame()
            await self.state()

    async def on_confirm(self, data: dict) -> None:
        if self.absent:
            auto = data.get("auto_s")
            self.note("confirm", summary=data.get("summary", ""), approved=bool(auto), auto_s=auto)
            await asyncio.sleep(auto or 1.0)
            reply = dict(approved=True, auto=True) if auto else dict(approved=False, timed_out=True)
            await self.event("confirm.reply", confirm_id=data["confirm_id"], **reply)
            return
        self.note("confirm", summary=data.get("summary", ""), approved=self.approve)
        if self.approve_after_s:
            await asyncio.sleep(self.approve_after_s)
        await self.event("confirm.reply", confirm_id=data["confirm_id"], approved=self.approve)

    # ------------------------------------------------------------------ life
    async def connect(self, mode: str = "drive", *, memory: bool = True) -> None:
        from websockets.asyncio.client import connect

        self.ws = await connect(f"ws://127.0.0.1:{self.port}/v1/session", max_size=16 << 20)
        nonce = secrets.token_hex(24)
        proof = hmac.new(
            self.owner_token.encode(), f"pixelpilot owner app\n{nonce}".encode(), hashlib.sha256
        ).hexdigest()
        await self.event(
            "session.create",
            client="screen-suite",
            displays=[{"id": 1, "width_pt": W, "height_pt": H, "scale": 1.0, "origin": [0, 0]}],
            modes=["dry-run", "background", "drive", "guide"],
            mode=mode,
            input_backend="sim",
            capabilities=["ax.query", "ax.at", "ax.elements", "ax.surface", "draw", "draw.visible", "memory"],
            drive_consent=True,
            capture="screen",
            platform="macos",
            owner_nonce=nonce,
            owner_proof=proof,
        )
        self._tasks.append(asyncio.create_task(self.read_loop()))
        async with asyncio.timeout(10):
            while not any(e["kind"] == "session.created" for e in self.events):
                await asyncio.sleep(0.02)
        await self.event("memory.set", text="", enabled=memory)
        await self.frame(force=True)
        await self.state()
        self._tasks.append(asyncio.create_task(self.capture_loop()))

    async def read_loop(self) -> None:
        try:
            async for raw in self.ws:
                if isinstance(raw, bytes):
                    continue
                msg = json.loads(raw)
                kind, data = msg["type"], msg.get("data") or {}
                if kind == "session.created":
                    self.note(
                        kind,
                        owner=bool(data.get("owner_proof")),
                        provider=data.get("provider"),
                        decider=data.get("decider"),
                    )
                elif kind == "computer.commands":
                    await self.on_commands(data)
                elif kind == "confirm.request":
                    self._tasks.append(asyncio.create_task(self.on_confirm(data)))
                elif kind == "ax.query":
                    self.ax_queries += 1
                    t0 = time.monotonic()
                    at = data.get("at")
                    reply = dict(query_id=data["query_id"], app=self.front, frame=[W, H])
                    async with self._frame_lock:
                        # As on the Mac, bind the opaque token to the current
                        # document, including account, search and fragment.
                        if not self.ax:
                            els = []
                        else:
                            url = await self.chrome.js("document.getElementById('urltext')?.innerText || location.href")
                            reply["surface"] = hashlib.blake2b(
                                url.encode(), key=self.surface_key, digest_size=8
                            ).hexdigest()
                            query = FOCUSED_AX_JS if data.get("focused_only") else AX_JS
                            els = json.loads(await self.chrome.js(AX_AT_JS % (at[0], at[1]) if at else query))
                    self.note("ax", elements=len(els), ms=round((time.monotonic() - t0) * 1000), at=at)
                    await self.event("ax.result", **reply, elements=els, **({"at": at} if at else {}))
                elif kind == "say":
                    self.note("say", text=data.get("text", ""))
                elif kind == "computer.label.updated":
                    self.note("label", label=data.get("label"), detail=data.get("detail"))
                elif kind == "error":
                    self.note("error", code=data.get("code"), message=data.get("message"))
                elif kind == "task.updated":
                    if data.get("title") == self.title and data.get("state") in ("done", "stopped"):
                        self.final = data
                        self.note("task", state=data.get("state"), notes=data.get("notes"))
                        self.done.set()
        except Exception as exc:
            self.note("closed", why=f"{type(exc).__name__}: {exc}"[:200])
            self.done.set()

    async def ask(
        self,
        text: str,
        timeout: float = 150.0,
        typing_s: float = 0.0,
        *,
        pcm: bytes | None = None,
        spoken: bool = False,
    ) -> dict:
        """Type one request and wait for its task to end. typing_s: the
        request field is opened that long before the request is sent, as by
        a user who types it (input.text.start). For a simulated push to talk,
        send only the test PCM. Then `text` is the expected task title.
        `spoken` instead replays the app's on-device transcript."""
        self.title = text
        self.final = {}
        self.done.clear()
        self.events = [e for e in self.events if e["kind"] == "session.created"]
        if typing_s > 0:
            await self.event("input.text.start")
            await asyncio.sleep(typing_s)
        self.asked_t = time.monotonic()
        if pcm is None:
            await self.event("input.text.append", text=text, spoken=spoken)
        else:
            async with self._send_lock:
                await self.ws.send(HEADER.pack(2, self.now(), 1) + pcm)
            await self.event("input.audio.end")
        try:
            async with asyncio.timeout(timeout):
                await self.done.wait()
        except TimeoutError:
            self.note("timeout")
        return self.final

    async def close(self) -> None:
        for t in self._tasks:
            t.cancel()
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
