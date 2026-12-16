"""Shared plumbing for agent tools: identity from the ADK context, a DB transaction per call,
and domain errors turned into structured results the LLM can explain."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

import structlog
from google.adk.tools import ToolContext

from app.db import session_scope
from app.domain.common import Actor, DomainError
from app.models import Role

log = structlog.get_logger("agents.tools")


def actor_from(tool_context: ToolContext) -> Actor:
    # user_id is set by the server from the verified JWT, and role is set server-side in session state:
    # neither can be influenced by the model.
    return Actor(int(tool_context.user_id), Role(tool_context.state["user:role"]))


def domain_tool(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run the tool in a DB transaction; a DomainError rolls back and becomes {"ok": False, ...}."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict:
        try:
            with session_scope() as db:
                result = fn(db, *args, **kwargs)
        except DomainError as e:
            log.info("tool.domain_error", tool=fn.__name__, error=e.code, message=e.message)
            return e.to_dict()
        return result if isinstance(result, dict) else {"ok": True, "result": result}

    # Hide the injected `db` parameter from the function declaration ADK sends to the model.
    import inspect

    sig = inspect.signature(fn)
    wrapper.__signature__ = sig.replace(parameters=[p for n, p in sig.parameters.items() if n != "db"])  # type: ignore[attr-defined]
    del wrapper.__wrapped__  # type: ignore[attr-defined]
    return wrapper
