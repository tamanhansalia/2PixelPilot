"""A headless Chrome page driven over the DevTools protocol: the screen and the
input of the screen suite (scripts/screen_suite.py).

Its own process and its own empty profile folder, so the user's Chrome, its
windows and its sign-ins are never touched. Frames are screenshots of the
page; clicks, keys and typing go to the page as DevTools input events, never
to the real mouse or keyboard.
"""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlsplit

CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
)
W, H = 1280, 800

# DevTools modifier bits.
ALT, CTRL, META, SHIFT = 1, 2, 4, 8
MODS = {"cmd": META, "command": META, "control": CTRL, "ctrl": CTRL, "option": ALT, "alt": ALT, "shift": SHIFT}
# 2PixelPilot key name -> (DOM key, code, Windows virtual key).
KEYS = {
    "return": ("Enter", "Enter", 13),
    "enter": ("Enter", "NumpadEnter", 13),
    "tab": ("Tab", "Tab", 9),
    "escape": ("Escape", "Escape", 27),
    "space": (" ", "Space", 32),
    "delete": ("Backspace", "Backspace", 8),  # the Mac's delete key
    "forwarddelete": ("Delete", "Delete", 46),
    "up": ("ArrowUp", "ArrowUp", 38),
    "down": ("ArrowDown", "ArrowDown", 40),
    "left": ("ArrowLeft", "ArrowLeft", 37),
    "right": ("ArrowRight", "ArrowRight", 39),
    "home": ("Home", "Home", 36),
    "end": ("End", "End", 35),
    "pageup": ("PageUp", "PageUp", 33),
    "pagedown": ("PageDown", "PageDown", 34),
}
# What a Mac browser does itself for these chords in a text field.
EDIT_COMMANDS = {
    frozenset({"cmd", "a"}): "selectAll",
    frozenset({"cmd", "z"}): "undo",
    frozenset({"cmd", "shift", "z"}): "redo",
}
PAGES = Path(__file__).resolve().parent / "pages"


def allowed_press(keys, held=0) -> bool:
    """No system clipboard, browser shortcuts or external file pickers.
    Include modifiers delivered as separate hold commands."""
    mods = held
    main = []
    for key in keys:
        if key in MODS:
            mods |= MODS[key]
        else:
            main.append(key)
    if len(main) != 1:
        return False
    key = main[0]
    if mods & (META | CTRL | ALT):
        if mods & SHIFT:
            return mods in (META | SHIFT, CTRL | SHIFT) and key == "z"
        return mods in (META, CTRL) and key in ("a", "z", "return", "enter")
    if mods & SHIFT and key in ("delete", "forwarddelete"):
        return False  # Shift+Delete can cut to the clipboard
    return key in KEYS or len(key) == 1


def fixture_url(url: str) -> bool:
    parts = urlsplit(url)
    path = Path(unquote(parts.path)).resolve()
    return parts.scheme == "file" and not parts.netloc and path.parent == PAGES and path.suffix == ".html"


def find_chrome() -> str | None:
    return next((p for p in CANDIDATES if Path(p).exists()), None)


class Chrome:
    def __init__(self, binary: str | None = None):
        self.binary = binary or find_chrome()
        self.proc: subprocess.Popen | None = None
        self.profile = ""
        self.ws = None
        self._id = 0
        self._waiting: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self.pointer = (W // 2, H // 2)

    async def start(self) -> None:
        from websockets.asyncio.client import connect

        if not self.binary:
            raise RuntimeError("no Chrome, Chromium or Edge found for the screen suite")
        self.profile = tempfile.mkdtemp(prefix="pp-screens-")
        self.proc = subprocess.Popen(
            [
                self.binary,
                "--headless=new",
                "--remote-debugging-port=0",
                f"--user-data-dir={self.profile}",
                f"--window-size={W},{H}",
                "--hide-scrollbars",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-sync",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        port_file = Path(self.profile) / "DevToolsActivePort"
        deadline = time.monotonic() + 20
        while not port_file.exists():
            if time.monotonic() > deadline or self.proc.poll() is not None:
                raise RuntimeError("Chrome did not start for the screen suite")
            await asyncio.sleep(0.05)
        port = int(port_file.read_text().split()[0])
        pages = []
        while not pages:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
                pages = [t for t in json.load(r) if t.get("type") == "page"]
            if not pages:
                await asyncio.sleep(0.05)
        self.ws = await connect(pages[0]["webSocketDebuggerUrl"], max_size=64 << 20)
        self._reader = asyncio.create_task(self._read())
        await self.send("Page.enable")
        await self.send("Network.enable")
        await self.send("Network.setBlockedURLs", urls=["http:*", "https:*", "ftp:*", "ws:*", "wss:*"])
        await self.send("Browser.setDownloadBehavior", behavior="deny")
        await self.send("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                fut = self._waiting.pop(msg.get("id"), None)
                if fut is not None and not fut.done():
                    fut.set_result(msg)
        except Exception:
            pass
        for fut in self._waiting.values():
            if not fut.done():
                fut.set_exception(RuntimeError("Chrome closed"))

    async def send(self, method: str, **params):
        self._id += 1
        fut = asyncio.get_running_loop().create_future()
        self._waiting[self._id] = fut
        await self.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        async with asyncio.timeout(20):
            msg = await fut
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error'].get('message')}")
        return msg.get("result", {})

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.profile:
            shutil.rmtree(self.profile, ignore_errors=True)

    # ------------------------------------------------------------------ page
    async def goto(self, url: str) -> None:
        if not fixture_url(url):
            raise ValueError("the screen suite only opens its local fixture pages")
        await self.send("Page.navigate", url=url)
        for _ in range(200):
            if await self.js("document.readyState === 'complete' && typeof window.simState === 'function'"):
                return
            await asyncio.sleep(0.05)
        raise RuntimeError(f"page did not load: {url}")

    async def js(self, expr: str):
        r = await self.send("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return (r.get("result") or {}).get("value")

    async def state(self) -> dict:
        return json.loads(await self.js("JSON.stringify(window.simState())"))

    async def screenshot(self, quality: int = 70) -> bytes:
        if not fixture_url(await self.js("location.href")):
            raise RuntimeError("the browser left its local fixture")
        r = await self.send("Page.captureScreenshot", format="jpeg", quality=quality)
        return base64.b64decode(r["data"])

    # ----------------------------------------------------------------- input
    async def move(self, x: float, y: float) -> None:
        self.pointer = (x, y)
        await self.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)

    async def click(self, x: float, y: float, button: str = "left", count: int = 1, mods: int = 0) -> None:
        await self.move(x, y)
        for n in range(1, count + 1):
            for kind in ("mousePressed", "mouseReleased"):
                await self.send(
                    "Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, clickCount=n, modifiers=mods
                )

    async def drag(self, x1: float, y1: float, x2: float, y2: float) -> None:
        await self.move(x1, y1)
        await self.send("Input.dispatchMouseEvent", type="mousePressed", x=x1, y=y1, button="left", clickCount=1)
        for i in range(1, 9):
            await self.send(
                "Input.dispatchMouseEvent",
                type="mouseMoved",
                x=x1 + (x2 - x1) * i / 8,
                y=y1 + (y2 - y1) * i / 8,
                button="left",
                buttons=1,
            )
        await self.send("Input.dispatchMouseEvent", type="mouseReleased", x=x2, y=y2, button="left", clickCount=1)
        self.pointer = (x2, y2)

    async def scroll(self, x: float, y: float, dx: float, dy: float) -> None:
        await self.send("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=dx, deltaY=dy)

    async def type(self, text: str) -> None:
        # Line breaks are Return presses, as a keyboard types them.
        pieces = text.replace("\r\n", "\n").split("\n")
        for i, part in enumerate(pieces):
            if part:
                await self.send("Input.insertText", text=part)
            if i < len(pieces) - 1:
                await self.press(["return"])

    async def press(self, keys: list[str], held: int = 0) -> None:
        if not allowed_press(keys, held):
            raise ValueError("shortcut unavailable on the isolated page")
        mods = held
        main = []
        for k in keys:
            if k in MODS:
                mods |= MODS[k]
            else:
                main.append(k)
        names = {k if k not in ("command",) else "cmd" for k in keys}
        command = EDIT_COMMANDS.get(frozenset(names))
        for k in main or [""]:
            if not k:
                continue
            if k in KEYS:
                key, code, vk = KEYS[k]
                text = "\r" if key == "Enter" else " " if key == " " else ""
            elif len(k) == 1:
                key = k.upper() if mods & SHIFT else k
                code = f"Key{k.upper()}" if k.isalpha() else f"Digit{k}" if k.isdigit() else ""
                vk = ord(k.upper())
                text = "" if mods & (META | CTRL | ALT) else key
            else:
                key, code, vk, text = k, k, 0, ""
            down = dict(type="keyDown" if text else "rawKeyDown", key=key, code=code, modifiers=mods)
            down["windowsVirtualKeyCode"] = down["nativeVirtualKeyCode"] = vk
            if text:
                down["text"] = text
            if command:
                down["commands"] = [command]
            await self.send("Input.dispatchKeyEvent", **down)
            await self.send(
                "Input.dispatchKeyEvent",
                type="keyUp",
                key=key,
                code=code,
                modifiers=mods,
                windowsVirtualKeyCode=vk,
                nativeVirtualKeyCode=vk,
            )
