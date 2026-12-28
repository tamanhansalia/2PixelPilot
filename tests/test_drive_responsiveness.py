"""Terminal Codex responses, client timeouts and sanitized Drive failure reporting."""

import asyncio
import json

from pixelpilot.config import Config
from pixelpilot.server.session import Session
from pixelpilot.server.dispatch import refusal_reason
from pixelpilot.providers.chatgpt import ChatGPTProvider
from test_stream_stop import Silent
from test_takeover_recovery import make


def test_terminal_done_finishes_without_waiting_for_unused_text():
    async def run():
        brain, _, _ = make("")
        provider = Silent('done "ready"\n')
        provider.close_after_done = ChatGPTProvider.close_after_done
        brain.provider = provider
        async with asyncio.timeout(2):
            result = await brain.run("read the title")
        assert result.status == "done" and result.summary == "ready"
        assert result.commands == 1 and provider.closed == 1 and not provider.waiting.is_set()

    asyncio.run(run())


def test_confirmation_timeout_does_not_count_as_approval_or_deliberate_decline():
    async def run():
        session = Session(Config(provider="fake"))
        for value, expected in [(dict(approved=True, timed_out=True), None), (dict(approved=False), False)]:
            answer = session.pending["q"] = asyncio.get_running_loop().create_future()
            await session.receive(json.dumps(dict(type="confirm.reply", data=dict(confirm_id="q", **value))))
            assert answer.result() is expected

    asyncio.run(run())


def test_history_reports_only_known_categories_and_no_screen_data():
    assert "not found" in refusal_reason("open_not_found: private-file")
    assert "private" not in refusal_reason("open_not_found: private-file")
    assert "private" not in refusal_reason("custom message with private data")
    assert "safety" in refusal_reason(None, True)
