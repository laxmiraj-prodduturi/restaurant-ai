"""Shared domain types: the acting user and domain errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.models import Role


@dataclass(frozen=True)
class Actor:
    user_id: int
    role: Role

    @property
    def is_staff(self) -> bool:
        return self.role in (Role.chef, Role.frontdesk)


class DomainError(Exception):
    """A business-rule violation. Safe to show to the user."""

    code = "domain_error"
    http_status = 400

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = details

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "error": self.code, "message": self.message, **self.details}


class NotFound(DomainError):
    code = "not_found"
    http_status = 404


class Forbidden(DomainError):
    code = "forbidden"
    http_status = 403


class InvalidState(DomainError):
    code = "invalid_state"
    http_status = 409


class OutOfStock(DomainError):
    code = "out_of_stock"
    http_status = 409


class Ambiguous(DomainError):
    code = "ambiguous"


@dataclass
class Page:
    items: list[dict] = field(default_factory=list)
