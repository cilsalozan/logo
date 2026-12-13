from documentary_studio.ai.base import LLMProvider, LLMRequest, LLMResponse, ProviderHealth


class FakeProvider(LLMProvider):
    provider_type = "fake"
    model = "fake-model"

    def __init__(self, responder):
        self.responder = responder
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        data = self.responder(request)
        return LLMResponse(text="{}", data=data, model="fake")

    def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, message="ok")
