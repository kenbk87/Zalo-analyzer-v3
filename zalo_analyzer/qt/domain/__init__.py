"""Domain layer: thực thể + giao thức thuần Python, không phụ thuộc Qt hay core."""
from __future__ import annotations

from .auth_entities import UserAccount, empty_account

__all__ = ["UserAccount", "empty_account"]
