"""Claude API provider (paid, per token) using the official ``anthropic`` SDK.

This is for users who have a Claude API key from the Claude Console. It is separate from a claude.ai
Pro/Max subscription: to use a subscription, connect Claude Desktop to Documentary Studio through MCP.
"""

from __future__ import annotations

import logging

from documentary_studio.ai.base import (
    AIError,
    AIRefusalError,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    ProviderHealth,
    parse_json_text,
)

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept the server-side ``fallbacks`` parameter (re-run on another model if a request is declined).
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2", "claude-sonnet-5-5"}


class ClaudeProvider(LLMProvider):
    provider_type = "claude_api"
    display_name = "Claude API"
    is_paid = True

    def __init__(self, api_key: str | None, model: str | None = None, base_url: str | None = None) -> None:
        self.model = model or DEFAULT_MODEL
        self._api_key = api_key
        self._base_url = base_url or None
        self._client = None

    @property
    def available(self) -> bool:
        return bool(self._api_key)

    def _get_client(self):
        if not self._api_key:
            raise AIError("No Claude API key is saved for this provider (Settings → AI providers).")
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic(api_key=self._api_key, base_url=self._base_url, max_retries=3)
        return self._client

    def complete(self, request: LLMRequest) -> LLMResponse:
        import anthropic

        client = self._get_client()
        output_config: dict = {"effort": request.effort}
        if request.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.json_schema}
        kwargs: dict = {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "messages": [m.model_dump() for m in request.messages],
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
        }
        if request.system:
            kwargs["system"] = request.system
        if self.model in _FALLBACK_MODELS:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        try:
            # Streaming avoids HTTP timeouts on long generations (scripts); we only need the final message.
            with client.beta.messages.stream(**kwargs) as stream:
                message = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise AIError("The Claude API key was rejected. Check it in Settings → AI providers.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise AIError(f"The Claude API key lacks permission for this request: {exc.message}") from exc
        except anthropic.NotFoundError as exc:
            raise AIError(f"Claude model '{self.model}' was not found: {exc.message}") from exc
        except anthropic.RateLimitError as exc:
            raise AIError("Claude API rate limit reached. Please wait a moment and try again.") from exc
        except anthropic.BadRequestError as exc:
            raise AIError(f"The Claude API rejected the request: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise AIError(f"Claude API error ({exc.status_code}): {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise AIError("Could not reach the Claude API. Check your internet connection.") from exc

        if message.stop_reason == "refusal":
            raise AIRefusalError("Claude declined this request.")
        text = "".join(b.text for b in message.content if b.type == "text")
        if message.stop_reason == "max_tokens":
            raise AIError("The Claude response was cut off (output limit reached). Try a shorter target.")
        log.info(
            "Claude %s (%s): %s in / %s out tokens",
            message.model,
            request.purpose or "request",
            message.usage.input_tokens,
            message.usage.output_tokens,
        )
        data = parse_json_text(text) if request.json_schema is not None else None
        return LLMResponse(
            text=text,
            data=data,
            model=message.model,
            stop_reason=message.stop_reason,
            usage=LLMUsage(input_tokens=message.usage.input_tokens, output_tokens=message.usage.output_tokens),
        )

    def health(self) -> ProviderHealth:
        import anthropic

        try:
            self._get_client().models.retrieve(self.model)
        except AIError as exc:
            return ProviderHealth(ok=False, message=str(exc))
        except anthropic.AuthenticationError:
            return ProviderHealth(ok=False, message="The API key was rejected.")
        except anthropic.NotFoundError:
            return ProviderHealth(ok=False, message=f"Model '{self.model}' is not available for this key.")
        except anthropic.APIConnectionError:
            return ProviderHealth(ok=False, message="Could not reach the Claude API.")
        except anthropic.APIStatusError as exc:
            return ProviderHealth(ok=False, message=f"Claude API error ({exc.status_code}).")
        return ProviderHealth(ok=True, message=f"Connected · model {self.model}")
