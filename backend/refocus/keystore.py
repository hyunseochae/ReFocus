"""Secret storage (FR-32). Raw keys live in the Windows Credential Manager, never in SQLite,
logs or the UI. The UI only ever receives a masked form."""

from __future__ import annotations

from typing import Protocol

SECRET_NAMES = ("pushover_user_key", "pushover_app_token", "openai_api_key")


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...

    def clear(self, name: str) -> None: ...


class MemoryStore:
    """Tests and isolated dev runs: nothing touches the OS credential store."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self._values.get(name)

    def set(self, name: str, value: str) -> None:
        self._values[name] = value

    def clear(self, name: str) -> None:
        self._values.pop(name, None)


class KeyringStore:
    def __init__(self, service: str = "ReFocus") -> None:
        import keyring  # imported lazily: not needed for tests

        self._keyring = keyring
        self._service = service

    def get(self, name: str) -> str | None:
        try:
            return self._keyring.get_password(self._service, name)
        except Exception:  # backend unavailable -> behave as "not set"
            return None

    def set(self, name: str, value: str) -> None:
        self._keyring.set_password(self._service, name, value)

    def clear(self, name: str) -> None:
        try:
            self._keyring.delete_password(self._service, name)
        except Exception:
            pass


def mask(value: str | None) -> str | None:
    if not value:
        return None
    tail = value[-4:] if len(value) >= 12 else ""
    return "•" * 8 + tail


def masked_view(store: SecretStore) -> dict[str, str | None]:
    return {name: mask(store.get(name)) for name in SECRET_NAMES}
