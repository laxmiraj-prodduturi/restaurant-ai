"""Auth endpoints: register (customers only), username/password login, me."""

from __future__ import annotations

import re

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import Principal, current_user
from app.auth.security import create_access_token, hash_password, verify_password
from app.db import get_db
from app.models import Role, User

router = APIRouter(prefix="/api/auth", tags=["auth"])
log = structlog.get_logger("auth")
_USERNAME = re.compile(r"^[a-zA-Z0-9_.-]{3,40}$")


class RegisterIn(BaseModel):
    username: str
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=80)

    @field_validator("username")
    @classmethod
    def _username(cls, v: str) -> str:
        if not _USERNAME.match(v):
            raise ValueError("3-40 characters: letters, digits, _ . -")
        return v.lower()


class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict


def _token_for(user: User) -> TokenOut:
    token, ttl = create_access_token(user.id, user.role.value, user.display_name)
    return TokenOut(access_token=token, expires_in=ttl, user=_user_out(user))


def _user_out(user: User) -> dict:
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "role": user.role.value}


@router.post("/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)) -> TokenOut:
    if db.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already taken")
    # Self-registration can only ever create customers. Staff roles are assigned by an admin.
    user = User(username=body.username, display_name=body.display_name,
                password_hash=hash_password(body.password), role=Role.customer)
    db.add(user)
    db.flush()
    log.info("auth.registered", user_id=user.id)
    return _token_for(user)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)) -> TokenOut:
    user = db.scalar(select(User).where(User.username == body.username.lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        log.warning("auth.login_failed")  # never log the username/password attempted
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    log.info("auth.login", user_id=user.id, method="password")
    return _token_for(user)


@router.get("/me")
def me(principal: Principal = Depends(current_user)) -> dict:
    return {"id": principal.user_id, "username": principal.username,
            "display_name": principal.display_name, "role": principal.role.value}

