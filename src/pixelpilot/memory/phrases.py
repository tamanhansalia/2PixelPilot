"""What the user says to the memory itself, matched before any model call.

    remember that I use Arc            -> save "I use Arc"
    from now on, answer in French      -> save "From now on, answer in French"
    forget that I use Chrome           -> forget what matches
    forget that                        -> take back what was just saved
    forget everything you know about me -> asks first (session.py)
    what do you remember about me?     -> list it

English only, and strict: these end a request without looking at the screen
or calling a model, so anything that could also ask for something ("remember
that Sarah is my boss and open Slack", "remember this page", "remember to buy
milk") returns None and goes to the planner as before. The model then picks
out what to keep (learn.py), which is also how every other language works.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..audio.utterance import SPOKEN_NAME

_POLITE = re.compile(
    rf"^(?:(?:hey|hi|hello|ok|okay|so|oh|also|and|well|please|pls|just|now|{SPOKEN_NAME}|"
    r"can you|could you|would you|will you|i want you to|i'd like you to|i need you to|you should|you must|always)"
    r"[\s,.!:]+)+",
    re.I,
)
_TAIL = re.compile(r"(?:[\s,]+(?:please|pls|thanks|thank you|ok|okay))*[\s.!?]*$", re.I)

_REMEMBER = re.compile(
    r"^(?:remember|memori[sz]e|keep in mind|bear in mind|don'?t (?:ever )?forget|do not forget|note)\b"
    r"(?P<that>\s+(?:this|that)\s*:|\s*:|\s+that\b)?[\s,]*(?P<rest>.+)$",
    re.I | re.S,
)
_TO_MEMORY = re.compile(
    r"^(?:save|add|put|store)\s+(?P<rest>.+?)\s+(?:to|in|into)\s+(?:your|my|the)\s+memory$"
    r"|^(?:save|add|put|store)\s+(?:this\s+|that\s+)?(?:to|in|into)\s+(?:your|my|the)\s+memory\s*[:,]\s*(?P<after>.+)$",
    re.I | re.S,
)
_FROM_NOW_ON = re.compile(
    r"^(?:from now on|from today on|going forward|in (?:the )?future)\b[\s,:]*(?P<rest>\S.*)$", re.I | re.S
)
# "remember to always use Arc" is a rule; "remember to buy milk" is a chore.
_TO_RULE = re.compile(r"^to\s+(?P<rule>(?:always|never|not)\b.+)$", re.I | re.S)
_CHORE = re.compile(r"^(?:to|when|where|what|how|who|which|why|if (?:i|we|you))\b", re.I)
# Things on the screen: only the planner can see what they are.
_ON_SCREEN = re.compile(
    r"^(?:this|that|these|those|it|here|the (?:page|window|tab|screen|file|link|address|text|number|image|picture|"
    r"document|selection|first|second|last|current)\b)",
    re.I,
)
# A sentence that states something: it has one of these.
_STATES = re.compile(
    r"\b(?:is|are|was|were|am|i'm|i've|we're|has|have|had|like|likes|love|hate|prefer|prefers|use|uses|want|wants|need|"
    r"needs|live|lives|work|works|always|never|don't|do not|speak|speaks|go by|call me|called|means|sign|only)\b",
    re.I,
)
# More to do than remembering: "... and open Slack", "... then send it".
_AND_DO = re.compile(
    r"(?:[,;.]|\band\b|\bthen\b)\s*(?:and\s+|then\s+|now\s+|also\s+|please\s+|can you\s+|could you\s+)*"
    r"(?:open|go|click|send|search|find|write|type|create|close|start|play|show|tell|check|look|email|mail|message|"
    r"make|add|scroll|switch|reply|book|buy|order|move|copy|paste|download|run|set|turn|summari[sz]e|translate|read|"
    r"schedule|remind|launch|quit|save|delete|remove|draft|press|select|fill|give|help|what|who|when|where|how)\b",
    re.I,
)

_FORGET_LAST = re.compile(
    r"^(?:forget (?:that|it|this)|don'?t (?:remember|save) (?:that|it|this)|undo (?:that|the) memory)$", re.I
)
_ALL = r"(?:everything|all)"
_FORGET_ALL = re.compile(
    rf"^(?:forget {_ALL}(?: (?:that )?(?:you (?:know|remember|saved|have saved)|about me|i(?:'ve)? told you|you know about me|"
    r"you remember about me))+|(?:clear|wipe|erase|reset|delete|empty) (?:all (?:of )?)?(?:your|my|the) "
    r"(?:whole |entire )?memor(?:y|ies)(?: (?:of|about) me)?)$",
    re.I,
)
_YES_ALL = re.compile(r"^(?:yes[\s,.!]+)?(?:please[\s,]+)?forget everything$", re.I)
_FROM_MEMORY = re.compile(
    r"^(?:delete|remove|erase|clear|drop)\s+(?P<a>.+?)\s+from\s+(?:your|my|the)\s+memor(?:y|ies)$"
    r"|^(?:delete|remove|erase|forget|clear|drop)\s+(?:the|your|my|any|all)?\s*memor(?:y|ies)\s+(?:about|of|that)\s+(?P<b>.+)$"
    r"|^stop remembering\s+(?:that\s+)?(?P<c>.+)$",
    re.I | re.S,
)
_FORGET = re.compile(
    r"^forget\s+(?P<how>that\s+|about\s+|what i (?:said|told you) about\s+|everything about\s+|all about\s+)?(?P<rest>.+)$",
    re.I | re.S,
)
_RECALL = re.compile(
    r"^(?:what|tell me what|show me what|list what|show what)\s+(?:do|did|have|can|are)?\s*(?:you\s+)"
    r"(?:know|remember|remembered|saved|learned|learnt|stored)(?:\s+(?:about|of)\s+(?:me|myself))?(?:\s+so far)?$"
    r"|^(?:show|list|read)(?: me)?\s+(?:all )?(?:your|my|the)\s+(?:saved )?memor(?:y|ies)$"
    r"|^what(?:'s| is)\s+in\s+(?:your|my|the)\s+memory$",
    re.I,
)

MAX_CHARS = 600  # longer than this is a task or pasted text, not a sentence to remember


@dataclass(frozen=True)
class Said:
    """kind: remember, forget, forget-last, forget-all, yes-forget-all, recall.

    `sure` (forget): the words name the memory itself, so "nothing saved about
    that" is an answer. Without it an unknown subject goes to the planner.
    `about` (forget): earlier tasks about the subject are forgotten too."""

    kind: str
    text: str = ""
    sure: bool = False
    about: bool = False


def plain(text: str) -> str:
    """`text` without the polite words around it."""
    text = " ".join(text.replace("’", "'").split())
    return _TAIL.sub("", _POLITE.sub("", text)).strip()


def _sentence(text: str) -> str:
    text = text.strip(" ,.;:\"'“”")
    return text[:1].upper() + text[1:]


def match(text: str) -> Said | None:
    """What `text` tells the memory, or None when it is a request to plan."""
    if len(text) > MAX_CHARS or not text.strip():
        return None
    said = plain(text)
    if _RECALL.match(said):
        return Said("recall")
    if _FORGET_ALL.match(said):
        return Said("forget-all")
    if _YES_ALL.match(said):
        return Said("yes-forget-all")
    if _FORGET_LAST.match(said):
        return Said("forget-last")
    if m := _FROM_MEMORY.match(said):
        return Said(
            "forget", (m.group("a") or m.group("b") or m.group("c")).strip(), sure=True, about=bool(m.group("b"))
        )
    if (m := _FORGET.match(said)) and not _AND_DO.search(m.group("rest")):
        how = (m.group("how") or "").strip().lower()
        return Said("forget", m.group("rest").strip(), about="about" in how)
    if (fact := _to_remember(said)) is not None:
        return Said("remember", fact)
    return None


def _to_remember(said: str) -> str | None:
    if m := _FROM_NOW_ON.match(said):
        return None if _AND_DO.search(m.group("rest")) else _sentence(said)
    if m := _TO_MEMORY.match(said):
        rest = re.sub(r"^that\s+", "", m.group("rest") or m.group("after"), flags=re.I)
        explicit = True
    elif m := _REMEMBER.match(said):
        rest = m.group("rest")
        explicit = m.group("that") is not None
        if said[:4].lower() == "note" and not explicit:
            return None  # "note the total": for the planner
    else:
        return None
    rest = rest.strip()
    if rule := _TO_RULE.match(rest):
        rest, explicit = rule.group("rule"), True
    if _CHORE.match(rest) or _ON_SCREEN.match(rest) or _AND_DO.search(rest):
        return None
    if not (explicit or _STATES.search(rest)):
        return None  # "remember the milk"
    return _sentence(rest) if len(rest) > 2 else None
