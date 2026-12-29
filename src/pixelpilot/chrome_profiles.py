"""Chrome's profile menu is browser UI. Page accounts are never candidates."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass

from .platforms import resolve_platform

_CHROME = re.compile(
    r"(?:(?:google )?chrome(?: beta| dev| canary|\.exe)?|com\.google\.chrome(?:\.(?:beta|dev|canary))?)", re.I
)
_PROFILE = r"(?:(?:google )?chrome(?:'s)?|browser) profiles?"
_SWITCH = re.compile(
    rf"(?:switch|change|open|show|choose|select)(?: to)? (?:the |my |another |a different |a |your )?"
    rf"(?:{_PROFILE}(?: menu| picker| switcher)?(?: (?:to|named|called) (.+))?"
    rf"|profiles? (?:in|on) (?:google )?chrome(?: to (.+))?"
    rf"|(.+?) (?:{_PROFILE}|profile (?:in|on) (?:google )?chrome))",
    re.I,
)
# A name is compared with a complete menu row. Multi-step requests still need planning.
_MORE = re.compile(r"\b(?:and|then|instead|after|before|except|without|account|accounts)\b|[,;:!?]", re.I)
ASK = "Which Chrome profile would you like to use?"
MISSING = "I couldn't verify a single matching Chrome profile. Please choose one in Chrome’s profile menu."
CHANGED = "Chrome or its profile menu changed. Please check the current window."
HINT = (
    "For a Chrome browser profile, use the profile menu shortcut once in Chrome. "
    "Never use a Google Account avatar, a page sign-in or the current account. "
    "Wait for the menu, then choose only an exact name under Other Chrome profiles. "
    "If no name was given or the match is unclear, ask which profile and stop. "
    "Never claim a switch just because the menu opened."
)


def is_chrome(app) -> bool:
    return isinstance(app, str) and bool(_CHROME.fullmatch(app.strip()))


def is_menu_target(target):
    return bool(re.search(r"\b(?:chrome(?:['’]s)?|browser)\b.{0,28}\b(?:profiles?|avatar)\b", target, re.I))


def in_chrome(s) -> bool:
    front = s.state.get("frontmost_app")
    if not is_chrome(s.target_app or front):
        return False
    if s.target_app and s.mode == "background":
        return True
    bundle = s.state.get("frontmost_bundle")
    return is_chrome(front) and (not bundle or resolve_platform(s.platform) != "macos" or is_chrome(bundle))


def incomplete(text):
    return bool(
        re.fullmatch(
            r"(?:(?:please|can you|could you|i want (?:you )?to) )?(?:switch|change) (?:to )?"
            r"(?:the |my )?(?:google )?chrome pro(?:f(?:i(?:l)?)?)?[ .,…-]*",
            text.strip(),
            re.I,
        )
    )


def requested(text: str) -> str | None:
    """The requested name, empty to show the menu, None for other tasks."""
    if len(text) > 180 or "profile" not in text.lower():
        return None
    clean = " ".join(text.replace("’", "'").split()).rstrip(" .!?")
    clean = re.sub(r"^no[, ]+(?:i (?:said|want (?:you )?to) )?(?=switch |change )", "", clean, flags=re.I)
    clean = re.sub(r",? not (?:the |my )?google account$", "", clean, flags=re.I)
    clean = re.sub(
        r"^switch to (?:the )?chrome profile (?!menu\b|picker\b|switcher\b|named\b|called\b)",
        "switch Chrome profile to ",
        clean,
        flags=re.I,
    )
    # A mid-word restart in the same transcript. Never run "Chrome pro" alone.
    clean = re.sub(
        r"^(?:switch|change) (?:the |my )?(?:google )?chrome pro[, .…-]+(?:i want (?:you )?to )?(?=switch |change )",
        "",
        clean,
        flags=re.I,
    )
    if not (m := _SWITCH.fullmatch(clean)):
        return None
    name = next((part for part in m.groups() if part), "").strip(' "“”')
    if len(name) > 80 or _MORE.search(name):
        return None
    return name


def shortcut(platform) -> tuple[str, ...]:
    return ("cmd" if resolve_platform(platform) == "macos" else "control", "shift", "m")


def answer(s, text):
    """A short answer to our own question can only pick an already open row."""
    question = getattr(s, "profile_question", None)
    if not question:
        return None
    when, generation = question
    if s.clock.now() - when > 25 or generation != s.recent_work.generation or not in_chrome(s):
        return None
    name = re.sub(r"^(?:the |switch to |choose |select |use )", "", text.strip(" .!?"), flags=re.I)
    name = re.sub(r"(?: profile)?(?:,? please)?$", "", name, flags=re.I)
    if (
        not name
        or len(name) > 80
        or len(name.split()) > 4
        or _MORE.search(name)
        or re.match(
            r"^(?:no|yes|cancel|stop|pause|never ?mind|open|send|click|delete|type|search|go|press|scroll)\b",
            name,
            re.I,
        )
    ):
        return None
    return name


def _key(text):
    return unicodedata.normalize("NFC", " ".join(text.split())).casefold()


def row_name(row):
    if (
        row.get("chrome_profile") != "other"
        or row.get("role") not in {"AXButton", "AXMenuItem"}
        or row.get("enabled") is False
    ):
        return ""
    text = row.get("title") or row.get("label")
    return _key(text) if isinstance(text, str) else ""


@dataclass(frozen=True)
class ProfileStep:
    generation: int
    name: str = ""

    def current(self, s):
        return (
            in_chrome(s)
            and self.generation == s.recent_work.generation
            and s.frames_held is None
            and not s.held
            and not s.state.get("held")
            and not s.guard_tripped()
        )

    async def verify(self, s, cmd):
        """Recheck the actual hit at dispatch. The page behind a closed menu can
        have an identically named account at the same screen position."""
        if cmd.verb == "press":
            return not self.name and tuple(cmd.args["keys"]) == shortcut(s.platform)
        if cmd.verb != "click" or "ax.at" not in s.capabilities:
            return False
        x, y = cmd.args["x"], cmd.args["y"]
        reply = await s.ax_at(x, y)
        frame = s.ring.newest()
        if not (
            frame
            and isinstance(reply, dict)
            and is_chrome(reply.get("app"))
            and reply.get("at") == [x, y]
            and reply.get("frame") == [frame.width, frame.height]
        ):
            return False
        els = reply.get("elements")
        if not isinstance(els, list) or not els or not isinstance(els[-1], dict):
            return False
        row = els[-1]
        if center(row) != (x, y):
            return False
        return row_name(row) == _key(self.name) if self.name else is_button(row)


def is_button(row):
    return row.get("chrome_profile") == "menu" and row.get("role") == "AXButton" and row.get("enabled") is not False


def center(row):
    if not all(type(row.get(k)) is int for k in "xywh") or row["w"] <= 1 or row["h"] <= 1:
        return None
    return row["x"] + row["w"] // 2, row["y"] + row["h"] // 2


async def switch(s, name, run, *, followup=False):
    """One menu opener and at most one exact native row through the regular gate.
    Return a question for the user, or None if the command results stand alone."""
    s.recent_work.sync(s)
    s.profile_question = None
    menu = ProfileStep(s.recent_work.generation)
    if not menu.current(s):
        return CHANGED
    can_check = {"ax.query", "ax.at"}.issubset(s.capabilities)
    rows = await s.ax_query(chrome_profiles=True) if can_check else None
    if not menu.current(s):
        return CHANGED
    if not any(row_name(row) for row in rows or []):
        if followup:
            return MISSING
        buttons = [row for row in rows or [] if is_button(row)]
        if buttons:
            if len(buttons) != 1 or not (point := center(buttons[0])):
                return MISSING
            line = f"click {point[0]} {point[1]}"
        else:
            line = "press " + "+".join(shortcut(s.platform))
        if not await run(line, menu):
            return None
        rows = None
    if not menu.current(s):
        return CHANGED
    if not name:
        s.profile_question = s.clock.now(), menu.generation
        return ASK
    if not can_check:
        return MISSING
    # Query again after the popup opens. Never reuse a find ref or a point
    # from a previous screen, and never guess a row by its order.
    until = s.clock.now() + 1.5
    while menu.current(s):
        if rows is None:
            rows = await s.ax_query(chrome_profiles=True)
        if not menu.current(s):
            return CHANGED
        profiles = [r for r in rows or [] if row_name(r)]
        if profiles:
            matches = [r for r in profiles if row_name(r) == _key(name)]
            if len(matches) != 1 or not (point := center(matches[0])):
                return MISSING
            await run(f"click {point[0]} {point[1]}", ProfileStep(menu.generation, name))
            return None
        if rows is None or s.clock.now() >= until:
            return MISSING
        rows = None
        await asyncio.sleep(0.12)
    return CHANGED
