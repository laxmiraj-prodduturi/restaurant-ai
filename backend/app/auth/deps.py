"""FastAPI dependencies: current user and role-based access control."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import jwt
import structlog
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth.security import decode_access_token
from app.db import get_db
from app.models import Role, User

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    """The authenticated caller. Role is re-read from the DB on each request,
    so a demoted user loses access immediately rather than at token expiry."""

    user_id: int
    username: str
    display_name: str
    role: Role


def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> Principal:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = decode_access_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"}) from None
    user = db.get(User, int(claims["sub"]))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User no longer exists")
    structlog.contextvars.bind_contextvars(user_id=user.id, role=user.role.value)
    return Principal(user.id, user.username, user.display_name, user.role)


def require_roles(*roles: Role) -> Callable[..., Principal]:
    allowed = set(roles)

    def _dep(principal: Principal = Depends(current_user)) -> Principal:
        if principal.role not in allowed:
            structlog.get_logger("auth").warning(
                "authz.denied", required=[r.value for r in allowed], role=principal.role.value
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return principal

    return _dep
