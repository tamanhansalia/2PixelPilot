"""Replay two synthetic voice transcripts and a manual mail selection in Drive.

    PYTHONPATH=src python -m scripts.screens.mail_replay --use-chatgpt-plan

This optional run sends the local fixture's screenshots and synthetic requests
through Pilot's normal ChatGPT planner. Use --manual-only to start with the 127
matches already selected. For offline runs with no planner service use
PIXELPILOT_TEST_CHROME=1 PYTHONPATH=src python -m pytest tests/test_bulk_mail_workflow.py
"""

import argparse
import asyncio
import os
import secrets
import tempfile
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.server import serve

from pixelpilot.config import Config
from pixelpilot.providers import chatgpt
from pixelpilot.safety import acting
from pixelpilot.server import Hub

from .cases import BY_NAME, MATCHES
from .chrome import PAGES, Chrome
from .client import SimClient


class ReplayClient(SimClient):
    async def on_confirm(self, data):
        state = await self.chrome.state()
        summary = data.get("summary", "")
        self.approve = (
            self.title == "Delete this"
            and state["selected"] == MATCHES
            and state["search"] == "XYZ"
            and ('button "Delete"' in summary or (state["dialog"] and 'button "OK"' in summary))
        )
        await super().on_confirm(data)

    async def replay(self, text):
        print(text, flush=True)
        result = await self.ask(text, timeout=72, spoken=True)
        for event in self.events:
            if event["kind"] in {"command", "confirm", "task", "say", "timeout", "closed", "error"}:
                print(event, flush=True)
        return result.get("state") == "done"


async def exercise(client, manual_only):
    case = BY_NAME["mail-delete-manual-all"]
    browser = client.chrome
    await browser.goto(f"{PAGES.as_uri()}/{case.page}")
    if manual_only:
        await browser.js(case.setup)
    await client.connect(memory=False)
    if not manual_only:
        # Play back the actual Parakeet transcript of each synthetic utterance,
        # including the misheard letter. No correction is silently applied.
        for text, expected in (("Search for XYC", "XYC"), ("Search for X, Y, Z", "XYZ")):
            if not await client.replay(text):
                return False
            page = await browser.state()
            if page["search"] != expected or page["typed"] != expected or page["trash"] or page["selected"]:
                return False
            if expected == "XYC":
                await browser.click(613, 136)  # manually clear the first search
                await browser.press(["cmd", "a"])
                await browser.press(["delete"])
                await client.frame()
                await client.state()
        for x, y, count in [(289, 192, 50), (904, 235, 127)]:
            await browser.click(x, y)
            await client.frame()
            await client.state()
            if (await browser.state())["selected"] != MATCHES[:count]:
                return False
    if (await browser.state())["selected"] != MATCHES:
        return False
    completed = await client.replay("Delete this")
    state = await browser.state()
    print("Moved", len(state["trash"]), "remaining", len(state["inbox"]), "pending", state["pending"])
    return completed and case.check(state)


async def run(directory, manual_only):
    config = Config(
        provider="chatgpt:gpt-6.1-terra",
        decider="local",
        codex_speed="standard",
        codex_prime=False,
        stt="off",
        memory=False,
        memory_learn=False,
        app_notes=False,
        data_dir=str(directory / "data"),
        runs_dir=str(directory / "runs"),
        max_turns=6,
        max_seconds=65,
    )
    token = secrets.token_hex(32)
    hub = Hub(config, owner_token=token)
    browser = Chrome()
    try:
        await browser.start()
        async with serve(hub.websocket, "127.0.0.1", 0, max_size=16 << 20, origins=[None]) as server:
            client = ReplayClient(browser, server.sockets[0].getsockname()[1], token)
            try:
                return await exercise(client, manual_only)
            finally:
                await client.close()
    finally:
        await browser.close()
        await chatgpt.close_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--use-chatgpt-plan", action="store_true", required=True)
    parser.add_argument("--manual-only", action="store_true")
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith("PIXELPILOT_"):
            del os.environ[key]
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        with patch.object(acting, "lock_path", return_value=directory / acting.FILE_NAME):
            return 0 if asyncio.run(run(directory, args.manual_only)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
