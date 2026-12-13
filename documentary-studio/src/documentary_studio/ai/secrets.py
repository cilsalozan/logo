"""Secret storage for API keys. Uses the OS credential vault (Windows Credential Manager via ``keyring``).

Keys are never written to SQLite, settings.json or logs. If no secure backend exists, saving a key fails with
a clear message rather than silently falling back to plain text.
"""

from __future__ import annotations

import logging
from typing import Protocol

from documentary_studio.core.errors import DocumentaryStudioError

log = logging.getLogger(__name__)
SERVICE = "DocumentaryStudio"


class SecretStoreError(DocumentaryStudioError):
    pass


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


class KeyringSecretStore:
    def __init__(self) -> None:
        try:
            import keyring
            from keyring.backends import fail
        except ImportError:  # pragma: no cover - dependency is declared
            self._keyring = None
            return
        self._keyring = keyring
        from keyring.backends.chainer import ChainerBackend

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring) or (isinstance(backend, ChainerBackend) and not backend.backends):
            log.warning("No secure credential storage is available; API keys cannot be saved.")
            self._keyring = None

    @property
    def usable(self) -> bool:
        return self._keyring is not None

    def get(self, name: str) -> str | None:
        if self._keyring is None:
            return None
        try:
            return self._keyring.get_password(SERVICE, name)
        except Exception:
            log.exception("Reading secret %s failed", name)
            return None

    def set(self, name: str, value: str) -> None:
        if self._keyring is None:
            raise SecretStoreError(
                "No secure credential storage is available on this system, so the API key cannot be saved."
            )
        try:
            self._keyring.set_password(SERVICE, name, value)
        except Exception as exc:
            raise SecretStoreError(f"Could not save the API key in the credential store: {exc}") from exc

    def delete(self, name: str) -> None:
        if self._keyring is None:
            return
        try:
            self._keyring.delete_password(SERVICE, name)
        except Exception:
            pass  # already absent


class MemorySecretStore:
    """In-memory store for tests."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)
