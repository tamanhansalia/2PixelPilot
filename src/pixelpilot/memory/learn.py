"""Pick out what is worth keeping from the user's own words.

After a request ends, the model the user picked reads that request once more
(the words only: never the screen, never what a page or an app said) next to
the facts already saved, and answers with the few lines worth keeping for
good. This works in every language the model knows, and it is how "send it to
my wife Priya" teaches 2PixelPilot who Priya is without a "remember".

What comes back is checked before it is kept (`checked`): it has to be made
of words the user said, so a model cannot add a rule of its own; it is short;
it holds no private data; and one request changes at most MAX_CHANGES facts.
"""

from __future__ import annotations

import asyncio
import json
import re

from ..types import Message
from . import (
    MAX_FACT_CHARS,
    Change,
    Fact,
    MemoryStore,
    MemoryStoreError,
    one_line,
    pick_facts,
    private,
    same_word,
    words,
)

MAX_SAID_CHARS = 1200  # a longer request is mostly pasted text
MAX_CHANGES = 3
MAX_TOKENS = 500
TIMEOUT_S = 30.0
FACTS_SHOWN = 3000  # characters of saved facts the model compares with

# Providers that only plan from a screen or over a voice socket: the plain text
# model of the same company answers instead, with the same key.
TEXT_MODELS = {
    "gemini-computer-use": "gemini:gemini-3.1-flash-lite",
    "gemini-live": "gemini:gemini-3.1-flash-lite",
    "openai-realtime": "openai:gpt-6-luna",
    "realtime": "openai:gpt-6-luna",
}

PROMPT = """You keep the long-term memory of a computer assistant. You get one message the user said to the assistant, and the memories already saved. Decide what in the message is worth remembering for months.

Keep: who the user is and how to address them, the people, places, projects, accounts and tools that are theirs, lasting preferences and standing rules ("always", "never", "from now on"), and anything they ask to be remembered.
Do not keep: the task itself, one-time details, anything on the screen, text they quote or paste, guesses. Never keep passwords, PINs, codes, card, account or ID numbers. Keep health, religion, politics, sex life or ethnicity only when they ask you to remember it.
Most messages hold nothing worth keeping: then answer {"add": [], "replace": []}.

Write each memory as one short sentence in the user's language, in their own words and from their side ("My wife is Priya", "Always reply in French"). If the message changes a saved memory, replace that one by its id instead of adding a second. If it is already saved, leave it out.

Answer with one JSON object only, no prose:
{"add": ["..."], "replace": [{"id": 3, "text": "..."}]}"""

# Words that make a sentence about the user or a standing rule, and small words
# that only English has: enough to skip a model call for "open Safari and find
# the cheapest flight", never enough to decide what to keep.
_ABOUT_USER = re.compile(
    r"\b(i|i'm|im|i've|i'd|i'll|me|my|mine|myself|we|we're|our|ours|us|always|never|usually|normally|every (?:time|day|week)|"
    r"from now on|going forward|by default|remember|prefer|favou?rite|instead of|call me|don't (?:ever|use|send|ask)|"
    r"keep in mind|forget)\b",
    re.I,
)
_ENGLISH = re.compile(
    r"\b(the|and|to|for|of|with|from|this|that|what|my|you|your|it|open|find|search|show|go|click|send|play|close|then|check|"
    r"scroll|down|up|make|new|next|back|write|type|press|turn|switch|start|stop|read|reply|create|delete|move|copy)\b",
    re.I,
)

# "Show me", "my inbox", "I want to": words of a plain request, not about the user.
_JUST_ASKING = re.compile(
    r"\bnever ?mind\b|\b(?:show|tell|give|find|get|help|let|take|bring|read|send|teach|walk|remind|ask) (?:me|us)\b"
    r"|\b(?:can|could|may|should|do|did|have|am|was) i\b|\bi(?:'d| would)? (?:want|need|like|have) (?:you )?to\b|\bi(?:'m| am) looking\b"
    r"|\bmy (?:screen|desktop|mac|computer|laptop|calendar|inbox|e?mails?|mail|messages?|downloads?|documents?|files?|folders?|"
    r"photos?|notes?|browser|tabs?|clipboard|settings|volume|wallpaper|music|account|profile|cart|orders?)\b(?! (?:is|are|for)\b)"
    r"|\bforget (?:it|that)\b",
    re.I,
)


def worth_asking(said: str) -> bool:
    """Whether the model is asked at all: it costs the user a small call."""
    text = said.replace("’", "'").strip()
    if len(text) < 6 or len(text) > MAX_SAID_CHARS:
        return False
    if _ABOUT_USER.search(_JUST_ASKING.sub(" ", text)):
        return True
    # Another language: only the model can tell. One or two words are a command.
    return not _ENGLISH.search(text) and (len(text.split()) >= 3 or (not text.isascii() and len(text) >= 8))


def model_for(spec: str) -> str:
    vendor = spec.partition(":")[0].strip().lower()
    return TEXT_MODELS.get(vendor, spec)


def messages(said: str, facts: list[Fact]) -> list[Message]:
    saved = "\n".join(f"{f.id}: {f.text}" for f in pick_facts(said, facts, FACTS_SHOWN)) or "none"
    return [
        Message("system", PROMPT),
        Message("user", f"Saved memories:\n{saved}\n\nThe user's message:\n{json.dumps(said, ensure_ascii=False)}"),
    ]


def parse(reply: str) -> tuple[list[str], list[tuple[int, str]]]:
    """(texts to add, (id, text) to replace) from the model's reply. Anything
    that is not the JSON asked for counts as nothing to keep."""
    start = reply.find("{")
    if start < 0:
        return [], []
    try:
        data, _ = json.JSONDecoder().raw_decode(reply[start:])
    except (ValueError, RecursionError):
        return [], []
    if not isinstance(data, dict):
        return [], []
    add = data.get("add")
    adds = [t for t in add if isinstance(t, str)] if isinstance(add, list) else []
    replace = data.get("replace")
    rows = replace if isinstance(replace, list) else []
    changes = [
        (r["id"], r["text"])
        for r in rows
        if isinstance(r, dict) and type(r.get("id")) is int and isinstance(r.get("text"), str)
    ]
    return adds, changes


_NAMELIKE = re.compile(r"(?<!^)(?<![.!?] )\b[A-Z][\w'’-]+|\S*[\d@]\S*")


def grounded(fact: str, said: str, known: str = "") -> bool:
    """`fact` is made of what the user said (and, for a changed fact, of what
    it said before): every name, number and address in it is theirs, and so
    are most of its other words."""
    source = words(f"{said} {known}")
    for name in _NAMELIKE.findall(fact):
        if not all(any(same_word(w, s) for s in source) for w in words(name)):
            return False
    content = words(fact)
    if not content:
        # Only small words ("Always ask me before..."): then they must be theirs too.
        mine = said.casefold().split()
        return all(w in mine for w in fact.casefold().strip(".!").split())
    hits = sum(any(same_word(w, s) for s in source) for w in content)
    return hits / len(content) >= 0.6


def checked(said: str, reply: str, facts: list[Fact]) -> tuple[list[str], list[tuple[int, str]]]:
    """The changes in a model's reply that may be kept."""
    adds, replaces = parse(reply)
    by_id = {f.id: f for f in facts}
    good_replaces = []
    for fact_id, text in replaces:
        line, old = one_line(text, MAX_FACT_CHARS), by_id.get(fact_id)
        # At least one word is new in what they said: otherwise nothing changed.
        if old and line and not private(line) and grounded(line, said, old.text):
            new = [w for w in words(line) if not any(same_word(w, o) for o in words(old.text))]
            if new and any(any(same_word(w, s) for s in words(said)) for w in new):
                good_replaces.append((fact_id, line))
    good_adds = []
    for text in adds:
        line = one_line(text, MAX_FACT_CHARS)
        if line and not private(line) and grounded(line, said):
            good_adds.append(line)
    good_replaces = good_replaces[:MAX_CHANGES]
    return good_adds[: MAX_CHANGES - len(good_replaces)], good_replaces


async def ask(provider, said: str, facts: list[Fact]) -> str:
    chunks: list[str] = []
    async with asyncio.timeout(TIMEOUT_S):
        stream = provider.stream(messages(said, facts), max_tokens=MAX_TOKENS)
        attempt = 0
        async for delta in stream:
            if getattr(delta, "attempt", attempt) != attempt:  # the reply starts over
                attempt = delta.attempt
                chunks.clear()
            chunks.append(str(delta))
    return "".join(chunks)


async def learn(provider, store: MemoryStore, said: str) -> list[Change]:
    """Ask the model, then keep what passes the checks. Returns the changes."""
    facts = store.read().facts
    reply = await ask(provider, said, facts)
    adds, replaces = checked(said, reply, facts)
    done: list[Change] = []
    for change in (
        *(lambda i=i, t=t: store.replace(i, t) for i, t in replaces),
        *(lambda t=t: store.add(t, "learned") for t in adds),
    ):
        try:
            result = change()
        except MemoryStoreError:
            continue  # refused or full: the others still count
        if result is not None and result.kind != "known":
            done.append(result)
    return done
