"""AI Provider Manager: stores provider configurations (app.db) and builds provider instances."""

from __future__ import annotations

import json
import logging

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from documentary_studio.ai.base import LLMProvider, ProviderHealth
from documentary_studio.ai.claude_provider import DEFAULT_MODEL as CLAUDE_DEFAULT_MODEL
from documentary_studio.ai.claude_provider import ClaudeProvider
from documentary_studio.ai.http_providers import OllamaProvider, OpenAIProvider
from documentary_studio.ai.null_provider import NullProvider
from documentary_studio.ai.secrets import SecretStore
from documentary_studio.core.errors import ValidationError
from documentary_studio.db.app_models import AIProviderConfiguration
from documentary_studio.db.engine import session_scope

log = logging.getLogger(__name__)

PROVIDER_TYPES: dict[str, dict] = {
    "claude_api": {
        "label": "Claude API (Anthropic)",
        "needs_key": True,
        "default_model": CLAUDE_DEFAULT_MODEL,
        "default_url": "",
        "cost": "Paid per token, billed by Anthropic to your Claude Console account. "
        "A claude.ai Pro/Max subscription does NOT include API access — use Claude Desktop via MCP for that.",
    },
    "openai": {
        "label": "OpenAI / compatible API",
        "needs_key": True,
        "default_model": "gpt-5",
        "default_url": "https://api.openai.com/v1",
        "cost": "Paid per token, billed by the API provider.",
    },
    "ollama": {
        "label": "Ollama (local model)",
        "needs_key": False,
        "default_model": "llama3.1",
        "default_url": "http://localhost:11434",
        "cost": "Free. Runs on your own computer; requires Ollama to be installed. Quality depends on the model.",
    },
}


class ProviderConfigDTO(BaseModel):
    id: str | None = None
    provider_type: str
    display_name: str = Field(min_length=1, max_length=120)
    model: str | None = None
    base_url: str | None = None
    enabled: bool = True
    is_default: bool = False
    has_key: bool = False


def _secret_name(config_id: str) -> str:
    return f"ai-provider-{config_id}"


class AIProviderManager:
    def __init__(self, app_sessions: sessionmaker[Session], secrets: SecretStore) -> None:
        self._sessions = app_sessions
        self.secrets = secrets

    # ---------------------------------------------------------------- configs

    def list_configs(self) -> list[ProviderConfigDTO]:
        with session_scope(self._sessions) as s:
            rows = s.scalars(select(AIProviderConfiguration).order_by(AIProviderConfiguration.created_at)).all()
            return [self._dto(r) for r in rows]

    def save_config(self, dto: ProviderConfigDTO, api_key: str | None = None) -> ProviderConfigDTO:
        """Create or update a config. ``api_key``: None = keep the existing key, "" = remove it."""
        if dto.provider_type not in PROVIDER_TYPES:
            raise ValidationError(f"Unknown AI provider type: {dto.provider_type}")
        with session_scope(self._sessions) as s:
            row = s.get(AIProviderConfiguration, dto.id) if dto.id else None
            if row is None:
                row = AIProviderConfiguration(provider_type=dto.provider_type, display_name=dto.display_name)
                s.add(row)
                s.flush()
            row.provider_type = dto.provider_type
            row.display_name = dto.display_name.strip()
            row.model = (dto.model or "").strip() or None
            row.base_url = (dto.base_url or "").strip() or None
            row.enabled = dto.enabled
            row.options_json = row.options_json or json.dumps({})
            if api_key is not None:
                name = _secret_name(row.id)
                if api_key.strip():
                    self.secrets.set(name, api_key.strip())
                    row.secret_ref = name
                else:
                    self.secrets.delete(name)
                    row.secret_ref = None
            has_default = s.scalar(
                select(AIProviderConfiguration.id).where(
                    AIProviderConfiguration.is_default.is_(True), AIProviderConfiguration.id != row.id
                )
            )
            if dto.is_default or not has_default:
                self._set_default(s, row.id)
            s.flush()
            log.info("Saved AI provider config %s (%s)", row.id, row.provider_type)
            return self._dto(row)

    def delete_config(self, config_id: str) -> None:
        with session_scope(self._sessions) as s:
            row = s.get(AIProviderConfiguration, config_id)
            if row is None:
                return
            was_default = row.is_default
            self.secrets.delete(_secret_name(config_id))
            s.delete(row)
            s.flush()
            if was_default:
                nxt = s.scalar(select(AIProviderConfiguration).where(AIProviderConfiguration.enabled.is_(True)))
                if nxt is not None:
                    nxt.is_default = True

    def set_default(self, config_id: str) -> None:
        with session_scope(self._sessions) as s:
            self._set_default(s, config_id)

    @staticmethod
    def _set_default(s: Session, config_id: str) -> None:
        for r in s.scalars(select(AIProviderConfiguration)).all():
            r.is_default = r.id == config_id

    def _dto(self, r: AIProviderConfiguration) -> ProviderConfigDTO:
        return ProviderConfigDTO(
            id=r.id,
            provider_type=r.provider_type,
            display_name=r.display_name,
            model=r.model,
            base_url=r.base_url,
            enabled=r.enabled,
            is_default=r.is_default,
            has_key=bool(r.secret_ref and self.secrets.get(r.secret_ref)),
        )

    # ---------------------------------------------------------------- providers

    def build(self, dto: ProviderConfigDTO) -> LLMProvider:
        key = self.secrets.get(_secret_name(dto.id)) if dto.id else None
        if dto.provider_type == "claude_api":
            return ClaudeProvider(key, dto.model, dto.base_url)
        if dto.provider_type == "openai":
            return OpenAIProvider(key, dto.model, dto.base_url)
        if dto.provider_type == "ollama":
            return OllamaProvider(dto.model, dto.base_url)
        raise ValidationError(f"Unknown AI provider type: {dto.provider_type}")

    def default(self) -> LLMProvider:
        """The default enabled provider, or the NullProvider (manual mode) when none is usable."""
        configs = [c for c in self.list_configs() if c.enabled]
        configs.sort(key=lambda c: not c.is_default)
        for c in configs:
            provider = self.build(c)
            if provider.available:
                return provider
        return NullProvider()

    def test(self, config_id: str) -> ProviderHealth:
        dto = next((c for c in self.list_configs() if c.id == config_id), None)
        if dto is None:
            return ProviderHealth(ok=False, message="Provider not found.")
        return self.build(dto).health()
