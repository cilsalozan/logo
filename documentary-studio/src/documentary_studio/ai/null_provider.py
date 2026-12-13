from documentary_studio.ai.base import AIUnavailableError, LLMProvider, LLMRequest, LLMResponse, ProviderHealth


class NullProvider(LLMProvider):
    """'No AI' mode: every feature that needs AI offers a manual or rule-based alternative instead."""

    provider_type = "null"
    display_name = "No AI (manual mode)"

    @property
    def available(self) -> bool:
        return False

    def complete(self, request: LLMRequest) -> LLMResponse:
        raise AIUnavailableError(
            "No AI provider is configured. Add one in Settings → AI providers, use Claude Desktop through MCP, "
            "or continue manually."
        )

    def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, message="Manual mode — no AI is used.")
