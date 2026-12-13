"""AI provider abstraction (spec §4). No provider is mandatory; the NullProvider is always available.

Providers are synchronous and are called from background workers. Each returns plain text, or validated JSON
when ``json_schema`` is given. Provider-specific details (SDKs, endpoints, headers) stay inside the provider.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, Field

from documentary_studio.core.errors import DocumentaryStudioError

Effort = Literal["low", "medium", "high"]


class AIError(DocumentaryStudioError):
    """Provider failure with a user-readable message."""


class AIUnavailableError(AIError):
    """No usable AI provider (none configured, disabled, or the Null provider)."""


class AIRefusalError(AIError):
    pass


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class LLMRequest(BaseModel):
    system: str = ""
    messages: list[ChatMessage]
    json_schema: dict[str, Any] | None = None  # when set, the response must be JSON matching this schema
    max_tokens: int = 16000
    effort: Effort = "high"
    purpose: str = ""  # for logs only, e.g. "script", "facts"


class LLMUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0


class LLMResponse(BaseModel):
    text: str
    data: Any = None  # parsed JSON when a schema was requested
    model: str = ""
    stop_reason: str | None = None
    usage: LLMUsage = Field(default_factory=LLMUsage)


class ProviderHealth(BaseModel):
    ok: bool
    message: str


class LLMProvider(ABC):
    """Base class for AI providers."""

    provider_type: str = "abstract"
    display_name: str = "AI provider"
    is_paid: bool = False

    @property
    def available(self) -> bool:
        return True

    @abstractmethod
    def complete(self, request: LLMRequest) -> LLMResponse: ...

    @abstractmethod
    def health(self) -> ProviderHealth: ...


def parse_json_text(text: str) -> Any:
    """Parse JSON from model text, tolerating a surrounding ```json fence (some local models add one)."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    try:
        return json.loads(t)
    except json.JSONDecodeError as exc:
        start, end = t.find("{"), t.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(t[start : end + 1])
            except json.JSONDecodeError:
                pass
        raise AIError(f"The AI response was not valid JSON ({exc.msg}).") from exc
