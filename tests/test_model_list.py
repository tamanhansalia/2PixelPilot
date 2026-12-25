"""`pixelpilot models` for the user's own accounts (model_list.py) and the
ChatGPT plan's Fast speed. No network, no real CLI: httpx.MockTransport and
tests/codex_stub.py."""

import json

import httpx
import pytest
from test_chatgpt_provider import codex, collect, provider_for  # noqa: F401  (codex is a fixture)

from pixelpilot import catalog, model_list
from pixelpilot.catalog import CatalogError
from pixelpilot.cli import main
from pixelpilot.config import Config, ConfigError, load_config

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}


def listed(vendor, body, monkeypatch, status=200, key="not-a-real-key"):
    """Load `vendor`'s list from a fake server; returns (ids, the request)."""
    seen = []
    if vendor in KEYS:
        monkeypatch.setenv(KEYS[vendor], key)

    def answer(request):
        seen.append(request)
        return httpx.Response(status, json=body, headers={"location": "https://elsewhere.example/"})

    cat = model_list.load(vendor, Config(), transport=httpx.MockTransport(answer))
    assert len(seen) == 1
    return cat.models, seen[0]


def test_openai_lists_planners_newest_first_and_sends_the_key_only_to_openai(monkeypatch):
    rows = [("gpt-6-luna", 5), ("gpt-6.1-terra", 9), ("gpt-6-luna-2026-09-01", 5), ("gpt-3.5-turbo", 1)]
    rows += [("text-embedding-4", 9), ("gpt-4o-mini-transcribe", 9), ("gpt-realtime-2", 9), ("gpt-image-2", 9)]
    models, req = listed("openai", {"data": [{"id": i, "created": t} for i, t in rows]}, monkeypatch)
    assert [m.id for m in models] == ["gpt-6.1-terra", "gpt-6-luna"]
    assert req.url.host == "api.openai.com" and req.url.path == "/v1/models"
    assert req.headers["authorization"] == "Bearer not-a-real-key" and "k-secret" not in str(req.url)


def test_anthropic_lists_names(monkeypatch):
    body = {"data": [{"id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5"}, {"id": "claude-opus-5-6"}]}
    models, req = listed("anthropic", body, monkeypatch)
    assert [(m.id, m.name) for m in models] == [
        ("claude-haiku-5-5", "Claude Haiku 5.5"),
        ("claude-opus-5-6", "claude-opus-5-6"),
    ]
    assert all(m.vision and m.tools for m in models)
    assert req.headers["x-api-key"] == "not-a-real-key" and req.headers["anthropic-version"]


def test_gemini_lists_only_models_that_plan(monkeypatch):
    def row(name, *methods):
        return {"name": f"models/{name}", "displayName": name.title(), "supportedGenerationMethods": list(methods)}

    body = {"models": [row("gemini-3.5-flash-lite", "generateContent"), row("gemini-embedding-2", "embedContent")]}
    body["models"] += [row("gemini-3.1-flash-tts", "generateContent"), row("gemma-4", "generateContent")]
    models, req = listed("gemini", body, monkeypatch)
    assert [m.id for m in models] == ["gemini-3.5-flash-lite"]
    assert req.headers["x-goog-api-key"] == "not-a-real-key" and "k-secret" not in str(req.url)


def test_ollama_marks_the_models_that_see_and_sends_no_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    models, req = listed("ollama", {"data": [{"id": "qwen3-vl:4b-instruct"}, {"id": "llama3:8b"}]}, monkeypatch)
    assert [(m.id, m.vision) for m in models] == [("qwen3-vl:4b-instruct", True), ("llama3:8b", False)]
    assert "authorization" not in req.headers


@pytest.mark.parametrize(
    "status, body, why",
    [
        (401, {}, "refused the key"),
        (302, {}, "HTTP 302"),  # never followed: the key stays with its provider
        (500, {}, "HTTP 500"),
        (200, {"oops": 1}, "no model list"),
        (200, [], "no model list"),
    ],
)
def test_a_failed_list_says_why_without_the_key(monkeypatch, status, body, why):
    with pytest.raises(CatalogError, match=why) as exc:
        listed("anthropic", body, monkeypatch, status=status)
    assert "k-secret" not in str(exc.value)


def test_no_key_means_no_request(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def never(request):
        raise AssertionError("asked without a key")

    with pytest.raises(CatalogError, match="no anthropic key"):
        model_list.load("anthropic", Config(), transport=httpx.MockTransport(never))


def test_openrouter_batch_models_are_left_out():
    """They answer from a queue, hours later at worst: no use for a live task."""
    row = {
        "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
        "supported_parameters": ["tools"],
    }
    models = catalog.parse("openrouter", {"data": [{"id": "a/b", **row}, {"id": "a/b:batch", **row}]})
    assert [m.id for m in models] == ["a/b"]


# ------------------------------------------------------------------ ChatGPT plan
def test_chatgpt_lists_what_the_users_codex_offers(codex, monkeypatch, capsys, tmp_path):  # noqa: F811
    monkeypatch.setenv("PIXELPILOT_CODEX_BIN", codex.exe)
    monkeypatch.setenv("PIXELPILOT_DATA_DIR", str(tmp_path / "data"))
    assert main(["models", "--provider", "chatgpt", "--vision", "--tools", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [(m["id"], m["name"], m["fast"]) for m in data["models"]] == [
        ("gpt-stub-terra", "Stub Terra", True),
        ("gpt-stub-slow", "gpt-stub-slow", False),
    ]
    assert not [e for e in codex.entries() if (e.get("in") or {}).get("method") in ("thread/start", "turn/start")]


def test_chatgpt_signed_out_is_a_plain_error(codex, monkeypatch, capsys):  # noqa: F811
    codex.mode("signed-out")
    monkeypatch.setenv("PIXELPILOT_CODEX_BIN", codex.exe)
    assert main(["models", "--provider", "chatgpt", "--json"]) == 1
    said = capsys.readouterr()
    assert said.out == "" and said.err.startswith("error: ") and "not signed in" in said.err


@pytest.mark.parametrize("speed, tier", [("fast", "priority"), ("standard", "default"), ("", None)])
def test_codex_speed_reaches_codex(codex, speed, tier):  # noqa: F811
    assert collect(provider_for(codex, speed=speed))
    started = [e["in"]["params"] for e in codex.entries() if (e.get("in") or {}).get("method") == "thread/start"]
    assert [p.get("serviceTier") for p in started] == [tier]
    assert speed or "serviceTier" not in started[0]  # unset: the user's own Codex config decides


def test_codex_speed_setting(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert load_config().codex_speed == ""
    assert load_config(overrides={"codex_speed": "Fast"}).codex_speed == "fast"
    with pytest.raises(ConfigError, match="codex_speed must be standard or fast"):
        load_config(overrides={"codex_speed": "ultrafast"})
    # A cloned repo's pixelpilot.toml may not spend more of the user's plan.
    (tmp_path / "pixelpilot.toml").write_text('codex_speed = "fast"\n', encoding="utf-8")
    assert load_config().codex_speed == ""
