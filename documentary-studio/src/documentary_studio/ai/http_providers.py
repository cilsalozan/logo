"""OpenAI-compatible and Ollama providers over plain HTTP.

* ``OpenAIProvider`` — OpenAI's Chat Completions API (paid). Also works with other services that implement the
  same API (set a custom base URL).
* ``OllamaProvider`` — a local model served by Ollama (free, runs on your GPU; nothing leaves the PC).
"""

from __future__ import annotations

import logging

import httpx

from documentary_studio.ai.base import (
    AIError,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    ProviderHealth,
    parse_json_text,
)

log = logging.getLogger(__name__)
TIMEOUT = httpx.Timeout(600.0, connect=10.0)


def _messages(request: LLMRequest) -> list[dict]:
    msgs = [{"role": "system", "content": request.system}] if request.system else []
    return msgs + [m.model_dump() for m in request.messages]


def _http_error(name: str, exc: httpx.HTTPError) -> AIError:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return AIError(f"{name}: the API key was rejected ({code}).")
        if code == 429:
            return AIError(f"{name}: rate limit or quota reached. Try again later.")
        detail = exc.response.text[:300]
        return AIError(f"{name} error {code}: {detail}")
    return AIError(f"Could not reach {name}: {exc}")


class OpenAIProvider(LLMProvider):
    provider_type = "openai"
    display_name = "OpenAI-compatible API"
    is_paid = True

    def __init__(self, api_key: str | None, model: str | None, base_url: str | None = None) -> None:
        self.api_key = api_key
        self.model = model or "gpt-5"
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> dict:
        if not self.api_key:
            raise AIError("No API key is saved for this provider (Settings → AI providers).")
        return {"Authorization": f"Bearer {self.api_key}"}

    def complete(self, request: LLMRequest) -> LLMResponse:
        body: dict = {"model": self.model, "messages": _messages(request)}
        if request.json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "schema": request.json_schema, "strict": False},
            }
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=self._headers(), timeout=TIMEOUT)
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise _http_error("OpenAI-compatible API", exc) from exc
        payload = r.json()
        choice = payload["choices"][0]
        text = choice["message"].get("content") or ""
        if choice.get("finish_reason") == "length":
            raise AIError("The AI response was cut off (output limit reached).")
        usage = payload.get("usage") or {}
        return LLMResponse(
            text=text,
            data=parse_json_text(text) if request.json_schema is not None else None,
            model=payload.get("model", self.model),
            stop_reason=choice.get("finish_reason"),
            usage=LLMUsage(input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0)),
        )

    def health(self) -> ProviderHealth:
        try:
            r = httpx.get(f"{self.base_url}/models", headers=self._headers(), timeout=15)
            r.raise_for_status()
        except AIError as exc:
            return ProviderHealth(ok=False, message=str(exc))
        except httpx.HTTPError as exc:
            return ProviderHealth(ok=False, message=str(_http_error("API", exc)))
        return ProviderHealth(ok=True, message=f"Connected · model {self.model}")


class OllamaProvider(LLMProvider):
    provider_type = "ollama"
    display_name = "Ollama (local)"
    is_paid = False

    def __init__(self, model: str | None, base_url: str | None = None) -> None:
        self.model = model or "llama3.1"
        self.base_url = (base_url or "http://localhost:11434").rstrip("/")

    def complete(self, request: LLMRequest) -> LLMResponse:
        body: dict = {"model": self.model, "messages": _messages(request), "stream": False}
        if request.json_schema is not None:
            body["format"] = request.json_schema
        try:
            r = httpx.post(f"{self.base_url}/api/chat", json=body, timeout=TIMEOUT)
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise _http_error("Ollama", exc) from exc
        payload = r.json()
        text = payload.get("message", {}).get("content", "")
        return LLMResponse(
            text=text,
            data=parse_json_text(text) if request.json_schema is not None else None,
            model=payload.get("model", self.model),
            stop_reason=payload.get("done_reason"),
            usage=LLMUsage(
                input_tokens=payload.get("prompt_eval_count", 0), output_tokens=payload.get("eval_count", 0)
            ),
        )

    def health(self) -> ProviderHealth:
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=10)
            r.raise_for_status()
        except httpx.HTTPError:
            return ProviderHealth(ok=False, message=f"Ollama is not running at {self.base_url}.")
        names = {m.get("name", "").split(":")[0] for m in r.json().get("models", [])}
        if self.model.split(":")[0] not in names:
            return ProviderHealth(
                ok=False, message=f"Ollama is running but model '{self.model}' is not installed (ollama pull)."
            )
        return ProviderHealth(ok=True, message=f"Ollama running · model {self.model}")
