"""What a click the risk check let through is about to press.

Drive on the whole screen has no element table, so a click is judged by the
request's words alone: "Message Priya that I'm late" has no risky word, and a
click on Send ran with no question. The brain now asks the Mac what is under
the point just before such a click goes out (Brain._looked) and reads the
answer here.

This can only add a question, and only for a button, a menu item or a short
link whose own words say what cannot be taken back: send, publish, pay, sign,
sign in, delete, allow. Everything else runs as it did: a link named by the
title of a page ("How to delete a branch"), a button named by what it plays
("Play Send My Love") or by the message in it, a row, a tab, a text field, and
a control nobody can name. So the words are read as an action (at the start
of the name, or anywhere in a short one), not as any risk word anywhere, which
is what the gate does for a request's own text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..commands import element_describe, element_dialog, element_name, element_role, quote
from ..decide.local import (
    RISKY,
    RISKY_HINGLISH,
    RISKY_I18N,
    RISKY_I18N_PLAIN,
    normalize,
    readings,
    risky,
)
from .gate import _NAV_NOUNS, Verdict, always_ask_target, empties_bin_target, generic_confirm, split_name

# What a press acts through: a button, a menu item, or a link that is short
# enough to be an action ("Delete account") and not a headline.
_ACT_ROLES = {"button", "pushbutton", "menubutton", "popupbutton", "menuitem"}
_LINK_WORDS = 3
# A longer name holds content: a chat row that is a button carries the last
# message, a video's button its title.
_NAME_WORDS = 8
_SHORT_WORDS = 3
_CLAUSES = re.compile(r"\s*(?:[,;:.!?|•·…]+|\s[-–—]\s|&|\+|\band\b)\s*")
# What follows these is the name of the thing shown, played or copied.
_PLAYS = re.compile(r"(?:play|pause|resume|watch|listen|replay|queue)\b")
_SHOWS = re.compile(
    r"(?:open|show|view|hide|see|read|preview|expand|collapse|copy|search|find|filter|sort|go to|back|more|"
    r"select|unselect|deselect|like|unlike|save|download|mute|unmute|options|menu|skip|jump|add to|learn|about|help|"
    r"new)\b"
)
_LEAD = re.compile(r"(?:(?:yes|ok|okay|please|now|just|permanently|finish|confirm|agree)\b\s*)+")
# Places and lists, not actions.
_PLACES = re.compile(r"\b(?:sent|posts|replies|submissions|transfers|deletions|post office)\b")
# Harmless in the app they are in: arranging, styling, a browser's Forward,
# and taking something off the screen (as the word lists do for "hatao").
_HARMLESS = re.compile(
    r"\bsend(?: to)? back(?:wards?)?\b|\bformat(?:s|ting)?\b(?! (?:the |this )?(?:disk|drive|volume|card))|"
    r"\b(?:remove|delete)\b.*\b(?:filters?|formatting|highlight(?:s|ing)?|popup|pop-up|ads?|banner|notifications?|"
    r"overlay|selection|background|effects?|links?|hyperlinks?)\b|"
    r"\bremove\b.*\bfrom (?:the |my |your )?(?:queue|cart|basket|bag|playlist|library|wish ?list|favou?rites|"
    r"bookmarks|up next|watch later|suggestions|recents?)\b"
)
# "Payment history", "Post insights": a page about it, unless it is deleted.
_ABOUT = re.compile(
    r"(?!(?:delete|erase|clear|remove|reset)\b).*\b(?:history|settings|preferences|options|info(?:rmation)?|details|"
    r"insights|notifications|news|policy|terms|guide|tips|methods?|activity|status)"
)
# What nobody can take back, whatever the list of risky words says of it.
# Also what never answers itself yes (server.dispatch, `confirm_auto_s`).
_THINGS = (
    r"(?:account|repositor(?:y|ies)|repo|database|table|project|workspace|organi[sz]ation|server|instance|volume|"
    r"disk|partition|backups?|profile|channel)"
)
FOR_GOOD = re.compile(
    r"\bimmediately\b|\birreversibl[ey]\b|\b(?:can ?not|can[’']?t|won[’']?t|will not|unable to) be "
    r"(?:undone|recovered|restored|reversed)\b|\b(?:can ?not|can[’']?t) undo\b|"
    r"\bfor everyone\b|\b(?:from|on) all (?:of )?(?:your |my |the )?(?:other )?devices\b|"
    rf"\b(?:delete|remove|drop|destroy|close|terminate|deactivate|disable)\b(?: \w+){{0,3}} {_THINGS}\b|"
    r"\b(?:cancel|end)\b(?: \w+){0,2} (?:subscription|membership|plan|order|booking|reservation)\b|"
    r"\btransfer\b.*(?:\b(?:money|funds|ownership)\b|[$€£₹]|\brs\b)|\bwithdraw\b|\bfactory reset\b|\bwipe\b|\berase\b|"
    r"\bdeactivate\b",
    re.I,
)
# A link is a place first: "Buy iPhone 17", "Post Malone" and "Sign in" open a
# page. It asks only when its whole name is the action.
_LINK_REST = {
    *(
        "now it this that these them all my your the a an and for account message messages mail email order payment"
    ).split(),
    *(
        "permanently forever immediately repository project database subscription membership everyone money invite"
    ).split(),
    *("comment post file files item items selected conversation").split(),
}
# These open a place to write, and send only what was written there. A button
# that says only Post is left out: that is the composer's own.
_OPENS_OR_SENDS = re.compile(r"(?:reply(?: all| to all)?|forward|share|comment|respond)")
_POST = re.compile(r"(?:new )?(?:post|tweet)")
# Buttons that let an app or a site do something from now on. "Allow all" is
# what a cookie banner says.
_ALLOWS = re.compile(
    r"(?:always )?allow(?: once| always| access| this time| for one day| while using (?:the |this )?(?:app|site))?|"
    r"authori[sz]e(?: \w+)?|grant(?: access| permission)?"
)


# How the name of something starts that ends, empties or agrees to something
# when it is pressed: "Cancel booking", "Leave group", "Yes, I'm sure".
ENDS = re.compile(
    r"\W*(?:(?:yes|ok|okay|please|now|just)\b\W+)*(?:cancel|revoke|leave|exit|quit|clear|empty|drop|void|block|"
    r"disconnect|unlink|unfollow|unfriend|reject|decline|end|terminate|discard|revert|reset|purge|destroy|opt out|"
    r"unsubscribe|unsend|withdraw|stop|kick|ban|confirm|proceed|continue|go ahead|do it|agree|accept|approve|undo|"
    r"i(?:['’]?m| am) sure|move to|yes|yep|ok|okay|sure)\b",
    re.I,
)
_ROW_WORDS = 4  # longer words on a row are what it holds ("Cancel my order? - Priya"), not a button


def only_a_place(el: dict) -> bool:
    """A link or a list row that only goes somewhere, as far as its words
    tell, in a request that deletes: there a click on it runs with no
    question (server.dispatch.only_looks). So this reads far more words as an
    action than `check`, which adds questions to everything else. Never in a
    dialog: what is left to press there is the answer to it."""
    if element_dialog(el) or el.get("icon"):
        return False
    under = el.get("under")
    names = [under] if under else _shown_names(el)
    if element_role(el) in ("row", "cell"):
        names = [n for n in names if len(n.split()) <= _ROW_WORDS]

    def place(n: str) -> str:  # "Payments", "Sent": a part of the site
        return _PLACES.sub(" ", _NAV_NOUNS.sub(" ", n))

    return not any(ENDS.match(n) or risky(place(n)) or FOR_GOOD.search(n) or generic_confirm(n) for n in names)


def acts(el: dict) -> bool:
    """A control that does something when pressed, by its role and, for a
    link, by the length of its name (Freefall's unread_target reads the same)."""
    role = element_role(el).replace(" ", "")
    name = str(el.get("title") or el.get("label") or "")
    return role in _ACT_ROLES or (role == "link" and len(name.split()) <= _LINK_WORDS)


def _shown_names(el: dict) -> list[str]:
    """The names a person sees or hears; the id only when none has a word."""
    names = [v.strip() for k in ("title", "label", "help") if isinstance(v := el.get(k), str) and v.strip()]
    if not any(sum(c.isalpha() for c in n) >= 2 for n in names) and isinstance(el.get("id"), str):
        names.append(split_name(el["id"]))
    return names


def _starts_risky(text: str) -> bool:
    return any(p.match(r) for r in readings(text) for p in (RISKY, RISKY_I18N, RISKY_HINGLISH, RISKY_I18N_PLAIN))


def _clauses(name: str, link: bool) -> list[str]:
    """The parts of a control's name that say what it does: the first and the
    last clause ("I understand the consequences, delete this repository"). A
    link of two parts is a title ("Delete - Wikipedia")."""
    n = " ".join(normalize(name).replace("_", " ").split())
    if len(n.split()) > _NAME_WORDS or _PLAYS.match(n):
        return []
    parts = [p for p in _CLAUSES.split(n) if p]
    if link and len(parts) > 1:
        return []
    out = [q for p in parts[:1] + parts[-1:] for q in (p, _LEAD.sub("", p, count=1) if _LEAD.match(p) else "") if q]
    return [p for p in dict.fromkeys(out) if not _SHOWS.match(p) and not _ABOUT.fullmatch(p)]


def _final(clause: str, link: bool, wrote: bool) -> bool:
    if _ALLOWS.fullmatch(clause):
        return True
    if _OPENS_OR_SENDS.fullmatch(clause) or (link and _POST.fullmatch(clause)):
        return wrote
    clause = _HARMLESS.sub(" ", _PLACES.sub(" ", _NAV_NOUNS.sub(" ", clause))).strip()
    if link and clause in ("trash", "delete", "bin"):
        return clause == "delete"
    if not clause or (link and any(w not in _LINK_REST for w in clause.split()[1:])):
        return False
    if FOR_GOOD.match(clause):
        return True
    return risky(clause) if len(clause.split()) <= _SHORT_WORDS else _starts_risky(clause)


def check(els: Sequence[dict], context: str = "", wrote: bool = False, app: str | None = None) -> Verdict | None:
    """A question about the control a click lands on (`els`: the control,
    then the text on it), or None when the click runs as it did. `context`:
    the task, as the gate reads it. `wrote`: this task typed text it has not
    sent, so Reply or Share may send it. `app`: the bundle id of the app in
    front ("Empty" in Finder empties the Trash)."""
    if not els or not acts(els[0]):
        return None
    if element_role(els[0]) != "link" and (why := empties_bin_target(els[:1], app=app, context=context)):
        return Verdict("confirm", why)
    el = els[0]
    link = element_role(el) == "link"
    dialog = element_dialog(el)
    if dialog and generic_confirm(element_name(el)):
        # OK or Continue does what its dialog says: a charge, or a question
        # about sending or deleting ("Message sent" [OK] only tells).
        if why := always_ask_target(el, (), context):
            return Verdict("confirm", f"always asks: {why}", force=True)
        if ("?" in dialog or FOR_GOOD.search(dialog)) and risky(dialog):
            return Verdict("confirm", f"target is {element_describe(el)} in dialog {quote(dialog[:80])}")
        return None
    for name in _shown_names(el):
        for clause in _clauses(name, link):
            own = {"role": el["role"], "title": _NAV_NOUNS.sub(" ", clause)}
            if not link and (why := always_ask_target(own, (), context)):
                category = why.split(":", 1)[0]
                return Verdict("confirm", f"always asks: {category}: {element_describe(el)}", force=True)
            if _final(clause, link, wrote):
                return Verdict("confirm", f"target is {element_describe(el)}")
    return None
