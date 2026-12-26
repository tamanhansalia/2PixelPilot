"""URL rules for open. No DNS, network calls or application lookup."""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

from .tlds import TLDS

SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
# \\server\share and //server/share (looking at one sends the user's Windows
# credentials to that server), and the device forms \\?\ and \\.\
_NETWORK_OR_DEVICE = re.compile(r"^[\\/]{2}")
# Programs, scripts, installers and shortcuts in a ~ path. open shows a
# folder or starts an app by name; it never runs a file. Windows drops
# trailing dots and spaces, so "setup.exe." is setup.exe.
_PROGRAM = re.compile(
    r"\.(?:exe|bat|cmd|ps1|lnk|msi|msp|com|scr|pif|vbs|vbe|js|jse|wsf|wsh|hta|cpl|msc|reg|url|appref-ms)[. ]*$",
    re.I | re.ASCII,
)
# Never infer a web address from an absolute path or an application suffix.
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.I | re.ASCII)
REFUSED = "open_scheme_refused: use an HTTP or HTTPS link or a mailto draft"
PATH_REFUSED = "open_path_refused: open a folder on this computer, not a program, a network share or a device"
INVALID = "open_invalid_url: check the address and encode spaces as %20"


def instant_link(name: str) -> str | None:
    """Recognize explicit schemes even when invalid, so the planner never retries them.

    A bare name becomes an https link only when it parses as a host whose
    top-level domain is real (IANA root zone): "budget.csv" or "Notes" stay
    names for the client to resolve as an app or folder.
    """
    host = re.split(r"[/#?]", name, maxsplit=1)[0]
    domain, _, port = host.partition(":")
    # Preserve bundle identifiers and common local names such as Notes.app.
    local = domain.lower().startswith(("com.", "org.", "net.", "io.")) and domain.count(".") >= 2
    local |= domain.lower().endswith((".app", ".exe", ".txt", ".md", ".pdf", ".docx", ".xlsx"))
    real = domain.rpartition(".")[2].lower() in TLDS
    if not local and real and _DOMAIN.fullmatch(domain) and (not port or port.isdecimal()):
        return "https://" + name
    if SCHEME.match(name):
        return name
    return None


# Sites people ask for by name alone ("open YouTube"). Read only after the
# computer said it has no app or folder of that name (see known_site), so an
# installed app of the same name always wins.
SITES = {
    "youtube": "https://www.youtube.com",
    "youtube studio": "https://studio.youtube.com",
    "facebook": "https://www.facebook.com",
    "meta business suite": "https://business.facebook.com",
    "instagram": "https://www.instagram.com",
    "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com",
    "twitter": "https://x.com",
    "linkedin": "https://www.linkedin.com",
    "reddit": "https://www.reddit.com",
    "tiktok": "https://www.tiktok.com",
    "pinterest": "https://www.pinterest.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "google drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com",
    "google slides": "https://slides.google.com",
    "google calendar": "https://calendar.google.com",
    "google maps": "https://maps.google.com",
    "google photos": "https://photos.google.com",
    "google meet": "https://meet.google.com",
    "outlook": "https://outlook.live.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "wikipedia": "https://www.wikipedia.org",
    "amazon": "https://www.amazon.com",
    "netflix": "https://www.netflix.com",
    "spotify": "https://open.spotify.com",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
    "canva": "https://www.canva.com",
}


def known_site(name: str) -> str | None:
    """The address of a well-known site asked for by name, or None.

    For an `open "Name"` the client refused with open_not_found: "open
    YouTube" then opens the site instead of failing. Nothing is looked up
    and no model is asked; a name that is not in SITES stays not found."""
    key = re.sub(r"\s+", " ", name.strip().lower())
    key = re.sub(r"\s(?:website|site|web ?page|homepage)$", "", key)
    return SITES.get(key)


def link_error(name: str) -> str | None:
    """Plain app and folder names are resolved by the client as before."""
    name = name.strip()
    if _NETWORK_OR_DEVICE.match(name):
        return PATH_REFUSED
    # A ~ path goes to the client, which opens it only when it is an
    # existing folder; here it is never a program. A Windows drive path
    # ("C:\x", "C:/x") stays an unknown scheme below until a client can
    # check that it is a folder.
    if name == "~" or name.startswith(("~/", "~\\")):
        return PATH_REFUSED if _PROGRAM.search(name) else None
    if not SCHEME.match(name):
        return None
    if name.partition(":")[0].lower() not in {"http", "https", "mailto"}:
        return REFUSED
    if re.search(r'[\s\\"<>]|%(?![0-9a-fA-F]{2})', name) or not unquote(name).isprintable():
        return INVALID
    try:
        url = urlsplit(name)
        if url.scheme == "mailto":
            # Only ordinary draft fields. Never allow arbitrary mail-client options.
            if name[7:].startswith("//") or "#" in name or not re.fullmatch(r"[^@/:,;?&%]+@[\w.-]+", url.path):
                return INVALID
            if url.query and any(
                field.partition("=")[0].lower() not in {"subject", "body"} or "=" not in field
                for field in url.query.split("&")
            ):
                return INVALID
        elif not url.hostname or "@" in url.netloc or "%" in url.netloc or url.port == 0 or url.netloc.endswith(":"):
            return INVALID
    except ValueError:
        return INVALID
    return None
