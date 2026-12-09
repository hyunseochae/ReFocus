from __future__ import annotations


class ApiError(Exception):
    """Maps to an HTTP status and a stable code the UI translates (contract.BridgeError)."""

    def __init__(self, status: int, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.status = status
        self.code = code
        self.message = message
