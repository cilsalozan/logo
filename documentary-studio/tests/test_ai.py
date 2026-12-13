from types import SimpleNamespace

import pytest

from documentary_studio.ai.base import AIError, AIUnavailableError, ChatMessage, LLMRequest, parse_json_text
from documentary_studio.ai.claude_provider import ClaudeProvider
from documentary_studio.ai.manager import ProviderConfigDTO
from documentary_studio.ai.null_provider import NullProvider


def test_default_is_null_provider(ctx):
    p = ctx.ai.default()
    assert isinstance(p, NullProvider) and not p.available
    with pytest.raises(AIUnavailableError):
        p.complete(LLMRequest(messages=[ChatMessage(role="user", content="hi")]))


def test_provider_config_keys_go_to_secret_store_not_db(ctx):
    cfg = ctx.ai.save_config(ProviderConfigDTO(provider_type="claude_api", display_name="Claude"), api_key="sk-x")
    assert cfg.has_key and cfg.is_default
    assert ctx.ai.secrets.values == {f"ai-provider-{cfg.id}": "sk-x"}
    with ctx.app_engine.connect() as c:
        dump = "\n".join(str(r) for r in c.exec_driver_sql("SELECT * FROM ai_provider_configs"))
    assert "sk-x" not in dump
    p = ctx.ai.default()
    assert isinstance(p, ClaudeProvider) and p.model == "claude-opus-5-5"
    # second provider becomes default only when asked
    cfg2 = ctx.ai.save_config(ProviderConfigDTO(provider_type="ollama", display_name="Local", model="llama3.1"))
    assert not cfg2.is_default
    ctx.ai.set_default(cfg2.id)
    assert ctx.ai.default().provider_type == "ollama"
    ctx.ai.delete_config(cfg.id)
    assert ctx.ai.secrets.values == {}
    # key removal keeps config; provider without key is skipped
    ctx.ai.save_config(ProviderConfigDTO(provider_type="openai", display_name="O", is_default=True), api_key="")
    assert ctx.ai.default().provider_type == "ollama"


def test_parse_json_text_tolerates_fences():
    assert parse_json_text('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_text('Here: {"a": 2} done') == {"a": 2}
    with pytest.raises(AIError):
        parse_json_text("no json")


class _FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.message


def test_claude_request_shape_and_refusal():
    p = ClaudeProvider("sk-test")
    calls = []
    msg = SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text='{"ok": true}')],
        stop_reason="end_turn",
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=10, output_tokens=5),
    )

    def stream(**kw):
        calls.append(kw)
        return _FakeStream(msg)

    p._client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    r = p.complete(
        LLMRequest(
            system="sys",
            messages=[ChatMessage(role="user", content="x")],
            json_schema={"type": "object"},
            effort="medium",
        )
    )
    assert r.data == {"ok": True}
    kw = calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert "temperature" not in kw
    msg.stop_reason = "refusal"
    with pytest.raises(AIError):
        p.complete(LLMRequest(messages=[ChatMessage(role="user", content="x")]))


def test_claude_without_key_is_unavailable():
    assert not ClaudeProvider(None).available
    assert not ClaudeProvider(None).health().ok
