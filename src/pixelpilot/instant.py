"""Instant commands: a small English grammar matched before any model call.

    open <app or folder>       -> open "<name>"
    scroll up|down [N]         -> scroll X Y 0 DY   (N notches of 3 lines, default 3)
    scroll down a [full] page | page down | scroll up 2 pages | half a page
                               -> scroll X Y 0 DY   (a page is 85% of the frame height)
    next tab | previous tab    -> press control+tab | press control+shift+tab
    switch Chrome profiles     -> Chrome's profile menu, optionally followed by a verified native row
    zoom in | zoom out         -> press cmd+= | press cmd+-   (ctrl on Windows and Linux)
    find | open the find bar | go back | go forward | reload | new tab | undo
    (and Spanish: buscar en esta página, atrás, adelante, recargar, nueva pestaña, deshacer)
                               -> press cmd+f | cmd+[ | cmd+] | cmd+r | cmd+t | cmd+z
                                  (ctrl+f, alt+left, alt+right, ctrl+r, ctrl+t, ctrl+z off macOS)
                                  all but undo only in a known browser (is_browser)
    go down | go up [a bit | a lot | more]
                               -> the same scroll as "scroll down|up", in a known browser
    open <site or app> here | now | for me
                               -> the same without the last words, when the name is a
                                  well-known site, an address or an app seen in front
    open <site> in a new tab   -> open "<its address>"   (a well-known site or an address)
    go to | switch to <app>    -> open "<app>"   (only an app that was in front in this session)
    hello | are you there | can you hear me
                               -> say "I'm here. ..."   (no model: the app is listening)
    okay, ... | now ... | I want you to ... | can you ...
                               -> the command after the lead-in, when it opens, scrolls
                                  or presses a key (never a click at the pointer or typed text)
    press <key chord>          -> press <chord>
    click | double click | right click   -> at the pointer
    type <text>                -> type "<text>"
    again | a little more      -> within 15 s of a scroll: the same scroll
                                  (a little more: half of it)
    another page | one more page -> the same scroll again within 15 s, else one page down

A match becomes ordinary command lines. The session runs them through the
safety gate and its mode (dry-run, background, drive) exactly like lines a
model wrote. Anything else, including a phrase that only looks like one of
these ("open the settings and turn on dark mode", "type a reply to Anna"),
returns None and goes to the model as before. No model, network or key is
needed for a match.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Iterable

from . import chrome_profiles
from .act.keys import parse_combo
from .audio.utterance import SPOKEN_NAME
from .platforms import resolve_platform
from .commands import MAX_TYPE_CHARS, quote
from .commands import MAX_OPEN_CHARS as MAX_LINK_CHARS
from .open_links import instant_link, known_site, link_error

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120  # one scroll notch: 3 lines of 40 px in screenshot space
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
MAX_OPEN_CHARS = 60
PAGE_FRACTION = 0.85  # a page: this much of the frame height, so a little context stays
MAX_PAGES = 10

# Words that make a phrase a task for the model rather than an instant command.
_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(rf"^(?:please\s+|(?:hey\s+)?{SPOKEN_NAME}[,\s]+|can you\s+|could you\s+)+", re.I)
# For trailing words (also app, folder and key below), match only the last
# separator and strip the rest. On a miss, \s+ retries at every space in a run.
_PLEASE_SUFFIX = re.compile(r"\splease[.!]*$", re.I)
# How people start a spoken command ("Okay, go down.", "I want you to
# refresh this page.", both sent to the model before, 2 to 5 s each). The
# command after it runs only when it opens something, scrolls or presses a
# key: a sentence cut short after "I want you to click" or "now type" must
# not click at the pointer or type, so those still go to the model.
_LEAD_IN = re.compile(
    r"^(?:(?:ok(?:ay)?|alright|all\s+right|now|so|well|and|then|yes|yeah)[,.\s]+|"
    r"i\s+want\s+(?:you\s+)?to\s+|i\s+need\s+you\s+to\s+|i(?:\s+would|['’]d)\s+like\s+(?:you\s+)?to\s+|"
    r"(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+)+",
    re.I,
)
_ASKS = re.compile(r"^(?:can|could|would|will)\s+you\b", re.I)
LED_KINDS = frozenset({"open", "scroll", "press", "repeat", "chrome_profile"})
# "Hello?", "Are you there?": the user checks that the app hears them. The
# model took 2.5 to 7.7 s to say hello back; this answers at once.
_HELLO = re.compile(
    r"^(?:(?:hello|hi|hey)(?:\s+there)?|(?:(?:hello|hi|hey)[,.?!\s]+)?"
    r"(?:are\s+you\s+(?:still\s+)?(?:there|here|listening)|can\s+you\s+hear\s+me|you\s+there))$",
    re.I,
)
HELLO_REPLY = "I'm here. What would you like me to do?"
# "go down", "go up a bit": a scroll, where nothing else can be meant (a
# browser; in Finder or an editor "go up" may be the folder above or a line).
_GO_SCROLL = re.compile(r"^go\s+(up|down)(?:\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$", re.I)
# "Go to Chrome.", "Switch to Finder": 3 to 5.5 s through the model, 0.8 s as
# an open. Only for an app this session has seen in front (`apps`), by its
# name or its name without the maker ("Chrome" for Google Chrome): "go to
# settings" or "go to YouTube" may be a page, a tab or a menu, and the model
# reads the screen for those.
_GO_TO = re.compile(
    r"^(?:go|switch|jump|move)(?:\s+back)?\s+to\s+(?:the\s+)?(.+?)(?:\s+(?:app|application|window))?$", re.I
)
_MAKER = re.compile(r"^(?:google|microsoft|apple|adobe|mozilla|jetbrains)\s+", re.I)


def app_named(said: str, apps: Iterable[str]) -> str | None:
    """The one app in `apps` that `said` names, as the client reported it."""
    key = re.sub(r"\s+", " ", said.strip().lower())
    found = {a for a in apps if isinstance(a, str) and key in (a.strip().lower(), _MAKER.sub("", a.strip().lower()))}
    return found.pop() if len(found) == 1 else None


def sure_open(said: str, name: str, apps: Iterable[str]) -> bool:
    """`name` (from "open <name>", said as `said`) can only be an address, a
    well-known site, an app this session has seen in front, or was called an app."""
    return bool(
        name.startswith(("https://", "mailto:"))
        or known_site(name)
        or app_named(name, apps)
        or re.search(r"\s(?:app|application)[.!]*$", said.strip(), re.I)
    )


# Same well-known locations as the Mac client's OpenTarget.folders.
_MAC_FOLDERS = frozenset("home desktop documents downloads pictures music movies public applications".split())


def needs_screen(intent: Intent, said: str, apps: Iterable[str]) -> bool:
    """Keep references out of the launcher and away from the pointer.

    Only used for a Mac app session with a planner and a known foreground
    app. Let the model distinguish an unfamiliar app from an item in the
    current window. The local app inventory itself never goes to the model.
    """
    words = " ".join(said.casefold().split()).rstrip(" .!?")
    words = words.removesuffix(" please").rstrip(",")
    if intent.kind == "click":
        return words.endswith((" it", " that"))
    if intent.kind == "type":
        # "type it again" refers to text, while 'type "it again"' is literal.
        return not any(q in said for q in "\"'“”") and bool(
            re.fullmatch(r"(?:it|this|that|them)(?:\s+(?:again|here|there|instead))?", intent.text, re.I)
        )
    if intent.kind != "open" or sure_open(words, intent.text, apps):
        return False
    # Explicit destinations stay local, including folders outside the Dock.
    return not (
        words.endswith(".app")
        or intent.text.startswith(("/", "~/"))
        or intent.text == "~"
        or intent.text.casefold() in _MAC_FOLDERS
        or intent.text.casefold() == "system settings"
    )


# Where the first step of a longer request ends: "Go to Chrome, open my email
# and ...", "Open Notes and then write ...".
_NEXT_STEP = re.compile(r"\s*[,;.]\s+(?:and\s+|then\s+)*|\s+(?:and\s+then|and|then)\s+", re.I)
# Speech often arrives without the comma ("Go to Chrome open email, ..."). Then
# a verb ends it, but only after the name of an app that is there: "Google Play
# Console" is one name.
_NEXT_VERB = re.compile(r"(?<=\w)\s+(?=(?:open|search|find|look|click|type|write|play|select|delete|check)\s+\w)", re.I)


def first_open(
    text: str,
    *,
    platform: str | None = None,
    app: str | None = None,
    apps: Iterable[str] = (),
    at_hand: Iterable[str] = (),
):
    """The `open` a longer request starts with, or None. It runs at once and
    the model gets the rest: planned like any other step, "go to Chrome" took
    it 3 s, and nothing moved on the screen until then. Only a name that is
    surely an app, a site or an address, and only the first step: what comes
    after it depends on the screen."""
    if not isinstance(text, str) or len(text) > 600 or any(q in text for q in '"“”«»\n'):
        return None
    request = _POLITE.sub("", text.strip())
    if lead := _LEAD_IN.match(request):
        request = request[lead.end() :]
    if not request.strip():
        return None
    known, first = (*apps, *at_hand), len(request.split(None, 1)[0]) + 1

    def step(end):
        if end is None or not end.start() or not request[end.end() :].strip(" .!?"):
            return None
        said = request[: end.start()]
        found = match(said, platform=platform, app=app, apps=apps, at_hand=at_hand)
        sure = found and found.kind == "open" and sure_open(said, found.text, known)
        return replace(found, said=said) if sure else None

    end, verb = _NEXT_STEP.search(request), _NEXT_VERB.search(request, first)
    if verb and (end is None or verb.start() < end.start()):
        if (found := step(verb)) and app_named(found.text, known):
            return found
    return step(end)


# "Open Gmail here", "open Notes for me": the last words are not the name.
# One separator only, as for the other trailing words above.
_OPEN_TAIL = re.compile(r"\s(?:(?:right\s+)?(?:here|now)|for\s+me)$", re.I)
# End the name at a non-space so a long separator is scanned only once.
_IN_NEW_TAB = re.compile(r"^(.*\S)\s+in\s+(?:a\s+|the\s+)?new\s+tab$", re.I)
_SCROLL = re.compile(
    r"^scroll\s+(?:(?:it|this|the page|back)\s+)?(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$",
    re.I,
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$", re.I)
# Common app shortcuts, English and Spanish, by exact phrasing only: anything
# longer ("find Jev on this page", "go back to the inbox") goes to the model.
# Each is one key chord, so nothing is typed and no text field is involved.
_SHORTCUT_PHRASES = {
    "find": (
        r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?"
        r"|search\s+(?:on\s+)?(?:this|the)\s+page"
        r"|abr[ea]\s+(?:la\s+)?barra\s+de\s+b[uú]squeda|buscar\s+en\s+(?:la|esta)\s+p[aá]gina"
    ),
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page|(?:ir\s+)?atr[aá]s|vuelve\s+atr[aá]s|volver(?:\s+atr[aá]s)?|regresar",
    "forward": r"go\s+forward|(?:ir\s+)?adelante|avanzar",  # a bare "forward" could mean an email
    "reload": (
        r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?"
        r"|(?:recarga|recargar|actualiza|actualizar)(?:\s+(?:la|esta)\s+p[aá]gina)?"
    ),
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab|(?:abr[ea]\s+)?(?:una\s+)?nueva\s+pesta[nñ]a",
    "undo": r"undo(?:\s+(?:that|it|this))?|deshac(?:er|e)(?:\s+eso)?",
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{name}>{rx})" for name, rx in _SHORTCUT_PHRASES.items()) + ")$", re.I)
# These keys mean something else outside a browser: cmd+r is Run in Xcode and
# Reply in Mail, cmd+[ outdents in code editors, cmd+t opens the Fonts panel
# in Mail, cmd+f finds in the source, not on a page. They run locally only
# when the app input goes to is a known browser; anywhere else (or when the
# brain does not know the app) the phrase goes to the model. Undo is global.
BROWSER_ONLY = frozenset({"find", "back", "forward", "reload", "new_tab"})
# Browser app names as the clients report them (macOS localizedName, the
# Windows and Linux target's name), lowercased, without ".exe".
_BROWSER_NAMES = frozenset(
    {
        "chrome",
        "msedge",
        "edge",
        "arc",
        "orion",
        "zen",
        "zen browser",
        "duckduckgo",
        "librewolf",
        "tor browser",
        "mullvad browser",
        "waterfox",
        "floorp",
        "vivaldi",
        "sigmaos",
        "dia",
        "comet",
        "thorium",
        "yandex",
        "whale",
        "naver whale",
        "epiphany",
        "gnome web",
        "konqueror",
    }
)
# Families with channels and editions: "Google Chrome Canary", "Firefox
# Developer Edition", "Safari Technology Preview", "Microsoft Edge Beta".
_BROWSER_FAMILY = re.compile(
    r"^(?:google\s+chrome|chromium|microsoft\s+edge|mozilla\s+firefox|firefox|safari|brave(?:\s+browser)?|opera)"
    r"(?:\s.*)?$"
)


def is_browser(app: str | None) -> bool:
    """True when `app` (a reported or target app name) is a known web browser."""
    if not isinstance(app, str):
        return False
    name = re.sub(r"\.exe$", "", app.strip().lower()).strip()
    return name in _BROWSER_NAMES or bool(_BROWSER_FAMILY.match(name))


def _shortcut_keys(name: str, platform: str | None) -> tuple[str, ...]:
    mac = resolve_platform(platform) == "macos"
    if name == "back":
        return ("cmd", "[") if mac else ("alt", "left")
    if name == "forward":
        return ("cmd", "]") if mac else ("alt", "right")
    key = {"find": "f", "reload": "r", "new_tab": "t", "undo": "z"}[name]
    return ("cmd" if mac else "control", key)


_REPEAT = re.compile(
    r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
    r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$",
    re.I,
)


class InstantError(ValueError):
    """A matched command that cannot run here; the message is for the user."""


@dataclass(frozen=True)
class Intent:
    kind: str  # open | scroll | press | click | type | repeat | say | chrome_profile
    text: str = ""  # open: the name; type: the text; say: the reply
    said: str = ""  # first_open: the words of that step, out of the longer request
    keys: tuple[str, ...] = ()
    dx: int = 0
    dy: int = 0
    button: str = "left"
    count: int = 1
    scale: float = 1.0  # repeat: 1 = again, 0.5 = a little more
    pages: float = 0.0  # scroll: signed pages (down > 0); plan() turns it into pixels of the frame


def _quoted(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“":
        return s[1:-1]
    if len(s) >= 2 and s[0] == "“" and s[-1] == "”":
        return s[1:-1]
    return None


def match(
    text: str,
    *,
    last_scroll: tuple[float, int, int] | None = None,
    now: float | None = None,
    platform: str | None = None,
    app: str | None = None,
    apps: Iterable[str] = (),
    at_hand: Iterable[str] = (),
    spoken: bool = True,
) -> Intent | None:
    """The instant command `text` asks for, or None (send it to the model).

    `last_scroll` is (time, dx, dy) of the last scroll that ran in this
    session; "again" and "a little more" match only within 15 s of it.
    `platform` (session.create; None: the brain's own OS): zoom uses ctrl off macOS.
    `app` is the app input goes to (the target app, else the frontmost app
    the client reports; None: unknown). Find, back, forward, reload and new
    tab match only when it is a known browser (BROWSER_ONLY).
    `apps`: the apps this session has seen in front, as the client names
    them; "go to <one of them>" opens it.
    `at_hand`: the apps in the Dock or running. The same, but in a browser
    "go to messages", "notes" or "photos" may be a part of the page, so there
    it takes a browser's name, a name of two words, or the word "app".
    `spoken`: also the commands as people say them (a greeting, a lead-in,
    "go down", "go to <app>", "open <site> in a new tab"). False for a
    request that arrives while a task runs: those wait for it, as before.
    """
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 16:
        return None
    # Do this before stripping sentence punctuation: a final dot or ! may
    # belong to the address. Keep multi-part requests on the planner path.
    if spoken and _HELLO.match(text.strip().rstrip(" .!?").replace("’", "'")):
        return Intent("say", text=HELLO_REPLY)
    if spoken and (asked := text.strip()).endswith("?"):
        # "Can you scroll down?", and "Open Chrome?" with a rising voice:
        # speech recognition writes the question mark. A bare "Undo?" may be
        # a doubt, so a key needs the "can you".
        bare = asked.rstrip("? ")
        led = match(bare, last_scroll=last_scroll, now=now, platform=platform, app=app, apps=apps, at_hand=at_hand)
        if led is not None and led.kind in (LED_KINDS if _ASKS.match(bare) else ("open", "scroll")):
            return led
    request = _POLITE.sub("", text.strip())
    if spoken and (lead := _LEAD_IN.match(request)) and lead.end() < len(request):
        said = request[lead.end() :]
        led = match(said, last_scroll=last_scroll, now=now, platform=platform, app=app, apps=apps, at_hand=at_hand)
        if led is None or led.kind not in LED_KINDS:
            return None
        # "I want to open my email" is a sentence about the screen more often
        # than a name: after a lead-in, only a name that is surely an app, a
        # site or an address opens. The rest goes to the model, as before.
        return led if led.kind != "open" or sure_open(said, led.text, (*apps, *at_hand)) else None
    if please := _PLEASE_SUFFIX.search(request):
        request = request[: please.start()].rstrip().removesuffix(",")
    profile = chrome_profiles.requested(request)
    if chrome_profiles.is_chrome(app) and re.fullmatch(
        r"(switch|change) (?:to )?(?:the |my |another |a different )?profiles?", request.rstrip(" .!?"), re.I
    ):
        profile = ""
    if profile is not None:
        # "Open Chrome profile menu" must never launch an app by that name.
        if not chrome_profiles.is_chrome(app):
            return None
        return Intent("chrome_profile", text=profile, keys=chrome_profiles.shortcut(platform))
    if match_open := re.fullmatch(r"open\s+(.+)", request, re.I):
        rest = match_open[1]
        quoted = _quoted(rest)
        if quoted is not None or not any(c.isspace() for c in rest):
            link = instant_link(quoted or rest)
            # A dictated sentence ends in a full stop: "Open Amazon.com."
            # Retry an unquoted bare name without one trailing period, and
            # keep the result only when it is an https link to a host with a
            # real TLD. Quoted addresses and anything with a path, query or
            # fragment keep the period, which may belong to the address.
            # App names win: "Notes." and "Safari.app." are no host, so they
            # stay app names below. The retry runs before accepting a
            # scheme-like reading ("example.org:8443." reads as a scheme).
            if (
                quoted is None
                and rest.endswith(".")
                and not any(c in rest for c in "/#?")
                and (link is None or not link.startswith("https://"))
            ):
                retry = instant_link(rest[:-1])
                if retry is not None and retry.startswith("https://"):
                    link = retry
            if link:
                return Intent("open", text=link)
    s = request.replace("’", "'").rstrip(" .!").strip()
    if not s:
        return None
    low = s.lower()
    # Split the verb on any whitespace run, not just a literal space: pasted
    # or dictated text may carry a tab or nonbreaking space after the verb
    # ("press\tcmd+t"), which must not send the command to the model (#422).
    verb_match = re.match(r"^(\S+)(?:\s+(.*))?$", s, re.S)
    if verb_match is None:
        return None
    verb = verb_match.group(1).lower()
    rest = (verb_match.group(2) or "").strip()

    # Quoted words are text to act on, never a shortcut ("search 'undo'").
    if not any(q in s for q in "\"'“”‘«»"):
        # Dictation and some keyboards send decomposed accents ("atra" plus a
        # combining acute), which the phrases below never match. Normalise
        # only this copy: the text that gets typed must stay as it was sent.
        m = _SHORTCUT.match(unicodedata.normalize("NFC", low).lstrip("¡¿").strip())
        if m and m.lastgroup:
            if m.lastgroup in BROWSER_ONLY and not is_browser(app):
                # Not here, and not as anything else either: "open the find
                # bar" must not become `open "find bar"`.
                return None
            return Intent("press", keys=_shortcut_keys(m.lastgroup, platform))

    if verb == "type" and rest:
        q = _quoted(rest)
        if q is not None:
            body = q
        else:
            # Unquoted: literal text only when it does not read like a task
            # ("type a reply to Anna" goes to the model; quote it to type it).
            body = rest
            if _ARTICLE.match(body) or _TASKY.search(body):
                return None
        if not body or len(body) > MAX_TYPE_CHARS or "\n" in body or not body.isprintable():
            return None
        return Intent("type", text=body)

    if spoken and verb == "open" and rest and (tab := _IN_NEW_TAB.match(rest)):
        # "Open YouTube in new tab": a site, so its address (the browser
        # opens an address in a new tab). An app name or anything else that
        # is no address goes to the model, as before.
        site = known_site(tab[1]) or (instant_link(tab[1]) if not any(c.isspace() for c in tab[1]) else None)
        return Intent("open", text=site) if site and site.startswith("https://") else None

    if spoken and verb == "open" and rest and (tail := _OPEN_TAIL.search(rest)):
        # No app or folder is called "Gmail here": that failed and ended the
        # request. The name before it opens when it surely is one; anything
        # else ("open the menu here") is about the screen, for the model.
        bare = rest[: tail.start()].strip()
        led = match(f"open {bare}", platform=platform, app=app, apps=apps, at_hand=at_hand) if bare else None
        return led if led and led.kind == "open" and sure_open(f"open {bare}", led.text, (*apps, *at_hand)) else None

    if verb == "open" and rest:
        name = re.sub(r"^(the|my)\s+", "", rest, flags=re.I).strip()
        name = re.sub(r"\s(app|application)$", "", name, flags=re.I).strip()
        name = re.sub(r"\sfolder$", "", name, flags=re.I).strip()
        if (
            not name
            or len(name) > MAX_OPEN_CHARS
            or len(name.split()) > 4
            or not _OPEN_NAME.match(name)
            or _ARTICLE.match(name)
            or _TASKY.search(name)
            # Descriptions of page content must not launch an app or folder.
            or re.search(
                r"\b(?:above|below|earlier|previous|upper|lower|video|trailer|thumbnail|poster|link|results?|ones?|"
                r"these|those|them|both|all)$|^(?:first|second|third|fourth|fifth|last|next|latest|newest|other)\s",
                name,
                re.I,
            )
            or name.lower() in {"tab", "window", "it", "this", "that", "up", "a new tab", "new tab"}
        ):
            return None
        return Intent("open", text=name)

    # A short follow-up keeps the direction and distance of a recent
    # scroll. Explicit direction always wins. Never trim a longer task.
    if re.fullmatch(r"scroll(?: (?:it|this|the page))?(?: (?:again|more|back|a bit|a little))?", low):
        small = low.endswith(("a bit", "a little"))
        if last_scroll is not None and now is not None:
            t, dx, dy = last_scroll
            if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
                sign = -1 if low.endswith("back") else 1
                return Intent("repeat", dx=sign * dx, dy=sign * dy, scale=0.5 if small else 1.0)
        if low.endswith(("back", "again", "more")):
            return None
        return Intent("scroll", dy=NOTCH_PX if small else NOTCH_PX * DEFAULT_NOTCHES)

    m = _SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        notches = DEFAULT_NOTCHES
        if m.group(2):
            notches = int(m.group(2))
            if not 1 <= notches <= MAX_NOTCHES:
                return None
        elif m.group(3):
            word = m.group(3)
            notches = 8 if "lot" in word else DEFAULT_NOTCHES if word == "more" else 1
        return Intent("scroll", dy=sign * notches * NOTCH_PX)

    m = _GO_SCROLL.match(low)
    if spoken and m and is_browser(app):
        word = m.group(2) or ""
        notches = 8 if "lot" in word else 1 if word and word != "more" else DEFAULT_NOTCHES
        return Intent("scroll", dy=(1 if m.group(1) == "down" else -1) * notches * NOTCH_PX)

    m = _PAGE_SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        if m.group(2):
            return Intent("scroll", pages=sign * 0.5)
        n = _NUM.get(m.group(3)) or int(m.group(3))
        if not 1 <= n <= MAX_PAGES:
            return None
        return Intent("scroll", pages=float(sign * n))

    m = _PAGE_KEY.match(low)
    if m:
        return Intent("scroll", pages=1.0 if m.group(1) == "down" else -1.0)

    if _ANOTHER_PAGE.match(low):
        if last_scroll is not None and now is not None:
            t, dx, dy = last_scroll
            if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
                return Intent("repeat", dx=dx, dy=dy)
        if low.startswith("another") and "page" not in low and "screen" not in low:
            return None  # a bare "another" means nothing without a scroll just before
        return Intent("scroll", pages=1.0)

    m = _TAB.match(low)
    if m:
        keys = ("control", "tab") if m.group(1) == "next" else ("control", "shift", "tab")
        return Intent("press", keys=keys)

    m = _ZOOM.match(low)
    if m:
        shortcut = "cmd" if resolve_platform(platform) == "macos" else "control"  # ctrl on Windows and Linux
        return Intent("press", keys=(shortcut, "=") if m.group(1) == "in" else (shortcut, "-"))

    if verb == "press" and rest:
        chord = re.sub(r"^(the\s+)", "", rest, flags=re.I)
        chord = re.sub(r"\s(key|keys)$", "", chord, flags=re.I).strip()
        words = chord.replace("+", " ").split()
        if not words or len(words) > 5:
            return None
        keys = parse_combo("+".join(words))
        if keys is None:
            return None
        return Intent("press", keys=tuple(keys))

    m = _CLICK.match(low)
    if m:
        modifier = m.group(1)
        if modifier == "double":
            return Intent("click", count=2)
        if modifier == "right":
            return Intent("click", button="right")
        return Intent("click")

    m = _GO_TO.match(s)
    if spoken and m:
        if name := app_named(m.group(1), apps):
            return Intent("open", text=name)
        name = app_named(m.group(1), at_hand)
        page = is_browser(app) and not re.search(r"\s(?:app|application)$", s, re.I)
        if name and not (page and not is_browser(name) and " " not in name.strip()):
            return Intent("open", text=name)

    m = _REPEAT.match(low)
    if m and last_scroll is not None and now is not None:
        t, dx, dy = last_scroll
        if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
            return Intent("repeat", dx=dx, dy=dy, scale=0.5 if m.group(2) else 1.0)
    return None


def _scaled(v: int, k: float) -> int:
    """`v` times `k`, at least one 40 px line, same direction."""
    if not v:
        return 0
    return int(math.copysign(max(40, round(abs(v) * k)), v))


def plan(intent: Intent, width: int, height: int, pointer: tuple[int, int] | None = None) -> list[str]:
    """Command lines for `intent` on a frame of `width` x `height` pixels.

    `pointer` is the user's pointer in that frame's pixels, or None when it
    is unknown or outside the frame. Scrolls land at the pointer when known
    (the pointer then does not jump), else at the frame centre. A click
    needs the pointer.
    """
    if width <= 0 or height <= 0:
        raise InstantError("no screen frame yet")
    if pointer is not None and not (0 <= pointer[0] < width and 0 <= pointer[1] < height):
        pointer = None
    x, y = pointer if pointer is not None else (width // 2, height // 2)
    k = intent.kind
    if k == "scroll":
        dy = intent.dy
        if intent.pages:
            dy = int(math.copysign(max(NOTCH_PX, round(abs(intent.pages) * height * PAGE_FRACTION)), intent.pages))
        return [f"scroll {x} {y} {intent.dx} {dy}"]
    if k == "repeat":
        return [f"scroll {x} {y} {_scaled(intent.dx, intent.scale)} {_scaled(intent.dy, intent.scale)}"]
    if k in ("press", "chrome_profile"):
        return ["press " + "+".join(intent.keys)] if intent.keys else []
    if k == "type":
        return ["type " + quote(intent.text)]
    if k == "say":
        return ["say " + quote(intent.text)]
    if k == "open":
        if error := link_error(intent.text):
            raise InstantError(error)
        if len(intent.text) > MAX_LINK_CHARS:
            raise InstantError(f"open address exceeds {MAX_LINK_CHARS} characters")
        return ["open " + quote(intent.text)]
    if k == "click":
        if pointer is None:
            raise InstantError(
                "Point at what to click, then hold the talk keys and say “click”: "
                "the pointer is not over the screen 2PixelPilot sees."
            )
        if intent.count == 2:
            return [f"double {x} {y}"]
        return [f"click {x} {y}" + (" right" if intent.button == "right" else "")]
    raise InstantError(f"unknown instant command {k!r}")


def pointer_in_frame(gx: float, gy: float, frame, displays: dict) -> tuple[int, int] | None:
    """Global Quartz point -> pixels of `frame`, or None when outside it.

    A cropped frame (target-app capture) carries `region` [x, y, w, h] in
    global points; a whole-display frame maps through its display's origin
    and size from `session.create`.
    """
    if not (isinstance(gx, (int, float)) and isinstance(gy, (int, float)) and math.isfinite(gx) and math.isfinite(gy)):
        return None
    region = frame.meta.get("region")
    if isinstance(region, list) and len(region) == 4 and all(isinstance(v, (int, float)) for v in region):
        ox, oy, w_pt, h_pt = region
    else:
        d = displays.get(frame.meta.get("display"))
        if not d:
            return None
        try:
            ox, oy = float(d["origin"][0]), float(d["origin"][1])
            w_pt, h_pt = float(d["width_pt"]), float(d["height_pt"])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    if not (w_pt > 0 and h_pt > 0):
        return None
    lx, ly = gx - ox, gy - oy
    if not (0 <= lx < w_pt and 0 <= ly < h_pt):
        return None
    return int(lx * frame.width / w_pt), int(ly * frame.height / h_pt)
