"""Abstract secret backend interface."""
from __future__ import annotations

from abc import ABC, abstractmethod


class SecretResolutionError(Exception):
    """Raised when a secret cannot be fetched from a backend."""


class SecretBackend(ABC):
    @abstractmethod
    def get(self, ref: str) -> str:
        """Fetch a secret value by reference (e.g. ARN)."""
