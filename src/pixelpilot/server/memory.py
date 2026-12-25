"""One session's use of the user's memory (pixelpilot/memory).

Off until the client turns it on (memory.set `enabled: true`), which it does
only after the user accepted the companies session.created names and only
while its own Memory setting is on. Then:

- "remember ...", "forget ..." and "what do you remember about me" from the
  user are answered here, at once and without a model (`answer`);
- every planned request gets what the memory holds that helps with it
  (`remind`), as private hints: in the prompt, never in the run log;
- a finished request of the user is kept with how it ended (`keep`), and
  their own words are read once more for lasting facts (`learn`).

Only the user's own requests teach it anything: a History replay, an MCP
client's task, a task the model or the Live model wrote never does, and none
of those gets the user's earlier tasks.
"""

from __future__ import annotations

import asyncio
import time

from .. import memory
from ..memory import MemoryStore, MemoryStoreError
from ..memory import learn, phrases
from ..providers import get_provider
from ..safety import egress
from .dispatch import scripted

# "forget that" takes back a memory saved this recently; "yes, forget
# everything" answers a question asked this recently.
JUST_NOW_S = 120.0
LIST_SHOWN = 15  # facts read out by "what do you remember about me"
LIVE_HEARD = 5  # Live sentences about the user that are read together

CAPABILITY = "memory"

# Reads still running when their session ended (a command-line client leaves as
# soon as its task is done): each finishes within learn's own time limit.
_finishing: set[asyncio.Task] = set()


class SessionMemory:
    def __init__(self, session):
        self.s = session
        self.store: MemoryStore | None = None
        self.last: tuple[float, int] | None = None  # (session clock, fact id) of the newest saved fact
        self.asked_all: float | None = None  # when "forget everything" was asked about
        self.heard: list[str] = []  # Live: the user's sentences about themselves, not read yet
        self.learning: set[asyncio.Task] = set()
        self.closed = False

    # -------------------------------------------------------------- on, off
    @property
    def offered(self) -> bool:
        """This brain keeps the memory of this client."""
        s = self.s
        return (
            CAPABILITY in s.capabilities
            and not s.local
            and getattr(s.cfg, "memory", True) is True
            and bool(getattr(s.cfg, "data_dir", ""))
        )

    @property
    def on(self) -> bool:
        return self.store is not None

    def turn(self, on: bool) -> None:
        self.store = MemoryStore.in_data_dir(self.s.cfg.data_dir) if on and self.offered else None
        if self.store is None:
            self.last = self.asked_all = None
            self.heard.clear()
            for task in self.learning:
                task.cancel()

    async def close(self) -> None:
        """The session ended. What the user said last is still learned."""
        self.closed = True
        for task in self.learning:
            _finishing.add(task)
            task.add_done_callback(_finishing.discard)

    async def _tell(self, action: str, facts=()) -> None:
        """memory.updated: the client shows what was saved, with Undo."""
        if CAPABILITY in self.s.capabilities and not self.closed:
            await self.s.emit("memory.updated", action=action, items=[{"id": f.id, "text": f.text} for f in facts])

    # -------------------------------------------------------------- what the user says to it
    def command(self, text: str) -> phrases.Said | None:
        """What `text` tells the memory, or None: then it is a request."""
        if self.store is None or (said := phrases.match(text)) is None:
            return None
        now = self.s.clock.now()
        if said.kind == "forget-last":
            return said if self.last and now - self.last[0] <= JUST_NOW_S else None
        if said.kind == "yes-forget-all" and not (self.asked_all is not None and now - self.asked_all <= JUST_NOW_S):
            return phrases.Said("forget-all")
        if said.kind == "forget" and not said.sure:
            # "forget the last step": only a request about something saved is the memory's.
            try:
                c = self.store.read()
            except MemoryStoreError:
                return None
            query = memory.words(said.text)
            past = said.about and any(
                memory.overlap(query, memory.words(f"{t.request} {t.result}")) == 1 for t in c.tasks if query
            )
            if not past and not memory.matching(said.text, c.facts):
                return None
        return said

    @staticmethod
    def title(said: phrases.Said, text: str) -> str:
        """The task's title: never the PIN itself, clients keep a history."""
        return "remember something private (not saved)" if memory.private(text) else text

    async def answer(self, said: phrases.Said) -> str:
        """Do it and say what was done."""
        try:
            return await self._answer(said)
        except MemoryStoreError as exc:
            if str(exc) == memory.PRIVATE_REFUSED:
                return "I did not save that: passwords, PINs, keys and card, account or ID numbers are never saved."
            return f"The memory did not change: {exc}"

    async def _answer(self, said: phrases.Said) -> str:
        store, now = self.store, self.s.clock.now()
        assert store is not None
        if said.kind != "forget-all":
            asked, self.asked_all = self.asked_all, None
        match said.kind:
            case "remember":
                change = store.add(said.text)
                self.last = (now, change.fact.id)
                if change.kind == "known":
                    return f"I already remember that: {change.fact.text}"
                await self._tell(change.kind, [change.fact])
                return f"{'Updated' if change.kind == 'updated' else 'Remembered'}: {change.fact.text}"
            case "forget-last":
                fact_id = self.last[1] if self.last else 0
                self.last = None
                before = next((f.text for f in store.read().facts if f.id == fact_id), None)
                fact = store.undo(fact_id)
                if fact is None or before is None:
                    return "That was already forgotten."
                await self._tell("forgotten")
                return f"Forgotten: {before}" + (f". Back to: {fact.text}" if fact.text != before else "")
            case "forget":
                facts, tasks = store.forget(said.text, tasks=said.about)
                if not facts and not tasks:
                    return f"I have nothing saved about “{said.text}”."
                await self._tell("forgotten")
                parts = [f"Forgotten: {'; '.join(facts)}"] if facts else []
                if tasks:
                    parts.append(f"{tasks} earlier task{'' if tasks == 1 else 's'} about it forgotten")
                return ". ".join(parts)
            case "forget-all":
                c = store.read()
                if c.empty:
                    return "My memory is empty."
                self.asked_all = now
                return (
                    f"That deletes {_count(len(c.facts), 'memory', 'memories')}, "
                    f"{_count(len(c.tasks), 'earlier task', 'earlier tasks')}"
                    f"{' and your instructions' if c.instructions else ''} for good. "
                    "To do it, say: yes, forget everything."
                )
            case "yes-forget-all":
                assert asked is not None
                store.clear()
                self.last = None
                self.s.forget_history()
                await self._tell("cleared")
                return "Done. I forgot everything."
            case _:
                return _listed(store.read())

    # -------------------------------------------------------------- what a model gets
    def remind(self, brain, request: str, user: bool) -> None:
        """Add what helps with `request` to the planner's hints."""
        if (c := self._contents()) is None:
            return
        blocks = [memory.facts_block(request, c)]
        if user:
            local = egress.is_local("provider", self.s.cfg.provider, self.s.cfg)
            blocks.append(memory.tasks_block(request, c, on_device=local, now=time.time(), skip=self._in_prompt()))
            if learn.worth_asking(request):
                blocks.append(memory.SAVES_ITSELF)
        for block in blocks:
            if block:
                brain.hints.append(block)
                brain.private_hints.append(block)

    def _in_prompt(self) -> frozenset[str]:
        """Requests of this session the prompt already has, with more detail.
        Only looks: Session.history drops what another mode did."""
        s = self.s
        if s.mode == "guide":
            return frozenset(q for q, _ in s.guide_history)
        return frozenset(h[2] for h in s._history if h[1] == s.mode)

    def for_live(self) -> str:
        """The same for a Live model, once, when Live starts."""
        if (c := self._contents()) is None:
            return ""
        tasks = memory.tasks_block("", c, on_device=False, now=time.time())
        about = [b for b in (memory.facts_block("", c), tasks) if b]
        about.append(
            "2PixelPilot saves what the user asks you to remember by itself: confirm it in a few words, and never open "
            "an app or write a note for it."
        )
        return "\n\n" + "\n\n".join(about)

    def _contents(self) -> memory.Contents | None:
        if self.store is None:
            return None
        try:
            return self.store.read()
        except MemoryStoreError as exc:
            _log(f"memory not used: {exc}")  # a broken file never fails a task
            return None

    # -------------------------------------------------------------- what is kept
    def keep(self, request: str, result: str, status: str) -> None:
        """A finished request of the user, with how it ended."""
        s = self.s
        if self.store is None or scripted(s.cfg.provider):
            return
        front = s.state.get("frontmost_app")
        app = s.target_app or (front if isinstance(front, str) else "")
        end = "dry-run" if s.mode == "dry-run" else status if status in ("done", "asked", "stopped") else "failed"
        try:
            local = egress.screen_stays_local(s.cfg)
            self.store.record(request, result, end, app, local=local)
        except MemoryStoreError as exc:
            _log(f"task not remembered: {exc}")

    def learn(self, said: str) -> None:
        """Read the user's words for lasting facts, in the background."""
        cfg = self.s.cfg
        if self.store is None or getattr(cfg, "memory_learn", True) is not True or scripted(cfg.provider):
            return
        if not learn.worth_asking(said) or memory.private(said):
            return
        task = asyncio.create_task(self._learn(self.store, said))
        self.learning.add(task)
        task.add_done_callback(self.learning.discard)

    async def _learn(self, store: MemoryStore, said: str) -> None:
        try:
            changes = await learn.learn(get_provider(learn.model_for(self.s.cfg.provider), self.s.cfg), store, said)
            for kind in ("saved", "updated"):
                if facts := [c.fact for c in changes if c.kind == kind]:
                    self.last = (self.s.clock.now(), facts[-1].id)
                    await self._tell(kind, facts)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The request itself is done: nothing the user has to act on.
            _log(f"nothing learned from the last request: {type(exc).__name__}")

    async def live_said(self, text: str) -> None:
        """One whole sentence the user said in Live."""
        if self.store is None:
            return
        said = self.command(text)
        if said is not None and said.kind != "recall":  # the Live model knows the memory: it answers that
            await self.s.emit("say", text=await self.answer(said))
        elif said is None and learn.worth_asking(text):
            self.heard.append(text.strip())
            if len(self.heard) >= LIVE_HEARD:
                self.live_ended()

    def live_ended(self) -> None:
        """Read what the user said about themselves in Live."""
        heard, self.heard = self.heard, []
        if heard:
            self.learn("\n".join(heard)[: learn.MAX_SAID_CHARS])


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _listed(c: memory.Contents) -> str:
    if c.empty:
        return "I don't remember anything about you yet. Say “remember that ...” and I will."
    parts = []
    if c.instructions:
        parts.append("Your instructions: " + " ".join(c.instructions.splitlines()))
    if c.facts:
        shown = [f.text.rstrip(".") for f in c.facts[:LIST_SHOWN]]
        more = len(c.facts) - len(shown)
        parts.append("I remember: " + ". ".join(shown) + (f". And {more} more" if more else ""))
    if c.tasks:
        parts.append(f"I also keep {_count(len(c.tasks), 'earlier task', 'earlier tasks')} of yours")
    return ". ".join(p.rstrip(".") for p in parts) + "."


def _log(line: str) -> None:
    from .session import log

    log(line)
