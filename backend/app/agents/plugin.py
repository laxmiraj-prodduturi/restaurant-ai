"""GuardrailPlugin: runtime checks applied to every agent, model call and tool call in the run.

* sanitizes agent-to-agent requests (an AgentTool's request arrives as a "user message" of the nested run);
* enforces the RBAC tool policy before any tool runs (defence in depth over the per-role agent trees);
* sanitizes every tool result before the model sees it (stored data can carry injected instructions);
* emits structured logs for tools and model calls (latency, token usage).
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from typing import Any

import structlog
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from app.agents.policy import is_allowed
from app.guardrails.sanitizer import get_sanitizer

log = structlog.get_logger("agents")

# Tool-call trace of the current chat turn, including calls made inside sub-agents (AgentTool runs
# nested invocations in the same asyncio task, so they share this context).
current_trace: ContextVar[list[dict] | None] = ContextVar("current_trace", default=None)


def _record(entry: dict) -> None:
    trace = current_trace.get()
    if trace is not None:
        trace.append(entry)


class GuardrailPlugin(BasePlugin):
    def __init__(self) -> None:
        super().__init__(name="guardrails")
        self._started: dict[str, float] = {}

    async def on_user_message_callback(self, *, invocation_context, user_message: types.Content):
        sanitizer = get_sanitizer()
        parts = []
        changed = False
        for part in user_message.parts or []:
            if part.text:
                cleaned = sanitizer.clean_untrusted(part.text, source=f"message:{invocation_context.agent.name}")
                changed |= cleaned != part.text
                parts.append(types.Part.from_text(text=cleaned))
            else:
                parts.append(part)
        return types.Content(role=user_message.role, parts=parts) if changed else None

    async def before_tool_callback(self, *, tool, tool_args: dict[str, Any], tool_context) -> dict | None:
        role = tool_context.state.get("user:role")
        if not is_allowed(tool.name, role):
            _record({"agent": tool_context.agent_name, "call": tool.name, "denied": True})
            log.warning("authz.tool_denied", tool=tool.name, role=role, agent=tool_context.agent_name)
            return {"ok": False, "error": "forbidden",
                    "message": f"Your role ({role}) is not allowed to use {tool.name}."}
        _record({"agent": tool_context.agent_name, "call": tool.name})
        self._started[tool_context.function_call_id or tool.name] = time.perf_counter()
        log.info("tool.start", tool=tool.name, agent=tool_context.agent_name, args=_brief(tool_args))
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result) -> dict | None:
        started = self._started.pop(tool_context.function_call_id or tool.name, None)
        ok = result.get("ok", True) if isinstance(result, dict) else True
        log.info("tool.end", tool=tool.name, agent=tool_context.agent_name, ok=ok,
                 latency_ms=round((time.perf_counter() - started) * 1000, 1) if started else None)
        if tool.name.endswith("_agent"):
            return None  # the sub-agent's own tool results were already sanitized inside its run
        return get_sanitizer().clean_value(result, source=f"tool:{tool.name}")

    async def after_model_callback(self, *, callback_context, llm_response):
        usage = llm_response.usage_metadata
        if usage:
            log.info("llm.call", agent=callback_context.agent_name,
                     prompt_tokens=usage.prompt_token_count, output_tokens=usage.candidates_token_count)
        return None

    async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error: Exception):
        log.error("tool.error", tool=tool.name, error=type(error).__name__, detail=str(error)[:300])
        return {"ok": False, "error": "tool_failed", "message": "That action failed unexpectedly. Please try again."}


def _brief(args: dict[str, Any]) -> dict[str, Any]:
    return {k: (v[:80] if isinstance(v, str) else v) for k, v in args.items()}
