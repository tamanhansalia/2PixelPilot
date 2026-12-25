"""The models the user can pick for one provider (`pixelpilot models`, the app's
model picker).

`catalog.py` reads the public lists of OpenRouter and Vercel, with no key.
The lists here depend on the user's own account, so they are asked for with
what that provider already uses, and nothing is cached:

- `chatgpt`: the user's own Codex CLI (`model/list`). 2PixelPilot sees no token.
- `openai`, `anthropic`, `gemini`, `deepseek`: GET <base url>/models with that
  provider's key, sent only to the base URL the planner itself uses.
- `ollama`: the models pulled on this computer, no key.

Only the list is asked for: no prompt, no screen, nothing billed.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx

from .catalog import CATALOG_VENDORS, MAX_BYTES, TIMEOUT, USER_AGENT, Catalog, CatalogError, Model
from .config import Config, _is_loopback

KEYED = ("openai", "anthropic", "gemini", "deepseek")
ACCOUNT_VENDORS = ("chatgpt", *KEYED, "ollama")
VENDORS = (*CATALOG_VENDORS, *ACCOUNT_VENDORS)

# OpenAI's list holds every model of the account. These cannot plan from a
# screenshot over the Responses API.
_OPENAI_CHAT = re.compile(r"(gpt-(?!3)|chatgpt-|o\d)")
_NOT_A_PLANNER = re.compile(
    r"audio|realtime|transcribe|translate|tts|image|embedding|moderation|instruct|search|whisper|live|robotics|veo|aqa"
)
_DATED = re.compile(r"-(\d{4}-\d{2}-\d{2}|\d{8})$")


def _planner(id: str, name: str = "", vision: bool = True, fast: bool = False) -> Model:
    return Model(id=id, name=name or id, vision=vision, tools=True, fast=fast)


def _drop_dated(models: list[Model]) -> list[Model]:
    """Without the dated copy of a model that is listed by its short name too."""
    ids = {m.id for m in models}
    return [m for m in models if _DATED.sub("", m.id) == m.id or _DATED.sub("", m.id) not in ids]


def _rows(body: Any, key: str) -> list[dict]:
    rows = body.get(key) if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise CatalogError("no model list in the answer")
    return [r for r in rows if isinstance(r, dict)]


def _ids(body: Any) -> list[str]:
    return [r["id"] for r in _rows(body, "data") if isinstance(r.get("id"), str) and r["id"]]


def parse(vendor: str, body: Any) -> list[Model]:
    """A provider's own answer -> the models that can plan from a screenshot."""
    if vendor == "openai":
        rows = [r for r in _rows(body, "data") if isinstance(r.get("id"), str)]
        rows.sort(key=lambda r: r["created"] if isinstance(r.get("created"), int) else 0, reverse=True)
        ids = [r["id"] for r in rows if _OPENAI_CHAT.match(r["id"]) and not _NOT_A_PLANNER.search(r["id"])]
        return _drop_dated([_planner(i) for i in ids])
    if vendor == "anthropic":
        rows = [r for r in _rows(body, "data") if isinstance(r.get("id"), str) and r["id"]]
        return _drop_dated([_planner(r["id"], str(r.get("display_name") or "")) for r in rows])
    if vendor == "gemini":
        out = []
        for r in _rows(body, "models"):
            model = str(r.get("name") or "").removeprefix("models/")
            if not model.startswith("gemini-") or _NOT_A_PLANNER.search(model):
                continue
            if "generateContent" in (r.get("supportedGenerationMethods") or []):
                out.append(_planner(model, str(r.get("displayName") or "")))
        return out
    if vendor == "ollama":
        from .first_model import VISION_HINTS

        return [_planner(i, vision=any(h in i.lower() for h in VISION_HINTS)) for i in _ids(body)]
    return [_planner(i) for i in _ids(body)]


def _headers(vendor: str, key: str | None) -> dict[str, str]:
    if vendor == "anthropic":
        return {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
    if vendor == "gemini":
        return {"x-goog-api-key": key or ""}
    return {"authorization": f"Bearer {key}"} if key else {}


def _get(vendor: str, cfg: Config, transport: httpx.BaseTransport | None) -> Any:
    key = cfg.api_key(vendor) if vendor in KEYED else None
    if vendor in KEYED and not key:
        raise CatalogError(f"no {vendor} key: save it first, then the list can load")
    url = httpx.URL(f"{cfg.base_url(vendor)}/models")
    params = {"anthropic": {"limit": "1000"}, "gemini": {"pageSize": "1000"}}.get(vendor)
    # follow_redirects=False: the key never goes to another host.
    with httpx.Client(
        timeout=TIMEOUT,
        transport=transport,
        follow_redirects=False,
        trust_env=not _is_loopback(url.host),
        headers={"user-agent": USER_AGENT, "accept": "application/json", **_headers(vendor, key)},
    ) as c:
        try:
            resp = c.get(url, params=params)
        except httpx.HTTPError as exc:
            hint = "; is Ollama running?" if vendor == "ollama" else ""
            raise CatalogError(f"{url.host} did not answer ({type(exc).__name__}){hint}") from None
        if resp.status_code in (401, 403):
            raise CatalogError(f"{url.host} refused the key")
        if resp.status_code != 200:
            raise CatalogError(f"HTTP {resp.status_code} from {url.host}")
        if len(resp.content) > MAX_BYTES:
            raise CatalogError(f"the model list from {url.host} is too large")
        try:
            return resp.json()
        except ValueError:
            raise CatalogError(f"the model list from {url.host} is not JSON") from None


def parse_codex(rows: list[dict]) -> list[Model]:
    """Codex `model/list` rows, in Codex's own order (newest first)."""
    out = []
    for r in rows:
        model = r.get("model") or r.get("id")
        if not isinstance(model, str) or not model or r.get("hidden"):
            continue
        # An older Codex does not say: every ChatGPT-plan model took images then.
        if "image" not in (r.get("inputModalities") or ["image"]):
            continue
        tiers = [t for t in r.get("serviceTiers") or [] if isinstance(t, dict)]
        fast = any(t.get("id") == "priority" for t in tiers) or "fast" in (r.get("additionalSpeedTiers") or [])
        out.append(_planner(model, str(r.get("displayName") or ""), fast=fast))
    return out


async def _codex_rows(cfg: Config) -> list[dict]:
    from .providers import chatgpt

    try:
        return await chatgpt.create("", cfg).models()
    finally:
        await chatgpt.close_all()


def load(vendor: str, cfg: Config, *, transport: httpx.BaseTransport | None = None) -> Catalog:
    """The models `vendor` offers this user now, asked for fresh each time."""
    from .providers.base import ProviderError

    if vendor == "chatgpt":
        try:
            models = parse_codex(asyncio.run(_codex_rows(cfg)))
        except ProviderError as exc:
            raise CatalogError(str(exc)) from None
        source = "your Codex CLI"
    elif vendor in ACCOUNT_VENDORS:
        models = parse(vendor, _get(vendor, cfg, transport))
        source = "network"
    else:
        raise CatalogError(f"no model list for {vendor!r}; pick one of: {', '.join(VENDORS)}")
    return Catalog(vendor, models, time.time(), source)
