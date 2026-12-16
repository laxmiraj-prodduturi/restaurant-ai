"""ChatService: one user turn through guardrails → ADK runner → trace → order snapshot."""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field

import structlog
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.factory import ModelFactory, build_root_agent
from app.agents.plugin import GuardrailPlugin, current_trace
from app.config import get_settings
from app.db import session_scope
from app.domain import orders
from app.domain.common import Actor
from app.guardrails.sanitizer import BLOCKED_REPLY, get_sanitizer
from app.models import Role

log = structlog.get_logger("chat")
_PLANNER_TAGS = re.compile(r"/\*(PLANNING|REPLANNING|REASONING|ACTION|FINAL_ANSWER)\*/")


@dataclass
class ChatResult:
    session_id: str
    reply: str
    blocked: bool = False
    trace: list[dict] = field(default_factory=list)
    order: dict | None = None
    guardrail: list[str] = field(default_factory=list)


class RateLimited(Exception):
    pass


class _RateLimiter:
    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    def check(self, user_id: int) -> None:
        now = time.monotonic()
        q = self._hits[user_id]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            raise RateLimited()
        q.append(now)


class ChatService:
    def __init__(self, model_for: ModelFactory | None = None, timeout_s: float = 90.0) -> None:
        s = get_settings()
        self.app_name = s.app_name
        self.sessions = InMemorySessionService()  # chat context lives in memory (MVP)
        self.timeout_s = timeout_s
        self.limiter = _RateLimiter(s.chat_rate_limit_per_minute)
        # session id -> fingerprint of the draft as it stood when the customer last saw a reply
        self._draft_shown: dict[str, str | None] = {}
        plugin = GuardrailPlugin()
        self.runners = {
            role: Runner(app_name=self.app_name, agent=build_root_agent(role, model_for),
                         session_service=self.sessions, plugins=[plugin])
            for role in Role
        }

    async def _session(self, user_id: str, session_id: str | None):
        if session_id:
            # Sessions are looked up under the caller's own user_id, so another user's id is never found.
            existing = await self.sessions.get_session(app_name=self.app_name, user_id=user_id, session_id=session_id)
            if existing:
                return existing
        return await self.sessions.create_session(app_name=self.app_name, user_id=user_id,
                                                  session_id=f"s_{uuid.uuid4().hex[:16]}")

    async def chat(self, user_id: int, role: Role, display_name: str, message: str,
                   session_id: str | None = None) -> ChatResult:
        self.limiter.check(user_id)
        session = await self._session(str(user_id), session_id)
        structlog.contextvars.bind_contextvars(session_id=session.id)
        actor = Actor(user_id, role)

        guard = get_sanitizer().check_user_input(message)
        if guard.blocked:
            log.warning("chat.blocked", reasons=guard.reasons)
            return ChatResult(session.id, BLOCKED_REPLY, blocked=True, guardrail=guard.reasons,
                              order=self._snapshot(actor))

        with session_scope() as db:
            updates = orders.pop_customer_notifications(db, user_id) if role == Role.customer else []
        state_delta = {
            "user:role": role.value,
            "user:name": display_name,
            "chat_session_id": session.id,
            "pending_updates": " | ".join(updates) if updates else "none",
            "draft_shown": self._draft_shown.get(session.id) or "",
        }

        started = time.perf_counter()
        trace: list[dict] = []
        reply_parts: list[str] = []
        runner = self.runners[role]
        content = types.Content(role="user", parts=[types.Part.from_text(text=guard.text)])

        async def _run() -> None:
            current_trace.set(trace)  # wait_for runs this in its own task/context copy
            async for event in runner.run_async(user_id=str(user_id), session_id=session.id,
                                                new_message=content, state_delta=state_delta):
                if event.is_final_response() and event.content and event.author == runner.agent.name:
                    reply_parts.extend(p.text for p in event.content.parts or [] if p.text and not p.thought)

        try:
            await asyncio.wait_for(_run(), timeout=self.timeout_s)
        except asyncio.TimeoutError:
            log.error("chat.timeout", timeout_s=self.timeout_s)
            reply_parts = ["Sorry, that took too long. Please try again."]

        if role == Role.customer:
            with session_scope() as db:
                self._draft_shown[session.id] = orders.draft_signature(db, user_id)
        reply = _PLANNER_TAGS.sub("", "\n".join(reply_parts)).strip() or "Sorry, I didn't catch that. Could you rephrase?"
        log.info("chat.turn", latency_ms=round((time.perf_counter() - started) * 1000), tool_calls=len(trace),
                 agents=sorted({t["call"] for t in trace if t["call"].endswith("_agent")}))
        return ChatResult(session.id, reply, trace=trace, order=self._snapshot(actor), guardrail=guard.reasons)

    @staticmethod
    def _snapshot(actor: Actor) -> dict | None:
        if actor.role != Role.customer:
            return None
        with session_scope() as db:
            return orders.current_order(db, actor)

    async def transcript(self, user_id: int, session_id: str) -> list[dict]:
        """User and assistant messages of a session (for the judge)."""
        session = await self.sessions.get_session(app_name=self.app_name, user_id=str(user_id), session_id=session_id)
        if not session:
            return []
        out = []
        for ev in session.events:
            if not ev.content:
                continue
            text = "\n".join(p.text for p in ev.content.parts or [] if p.text and not p.thought).strip()
            if not text:
                continue
            if ev.author == "user":
                out.append({"role": "user", "text": text})
            elif ev.author == "orchestrator" and ev.is_final_response():
                out.append({"role": "assistant", "text": _PLANNER_TAGS.sub("", text).strip()})
        return out
