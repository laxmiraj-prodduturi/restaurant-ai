"""The single entry point for sanitizing text that crosses a trust boundary.

* `check_user_input`: user prompts. Normalize, cap length, block injection attempts.
* `clean_value`: tool outputs and agent-to-agent messages. Normalize, neutralize instruction-like text.

(DLP redaction is deferred for the MVP; it would slot in here.)
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.config import get_settings
from app.guardrails import injection

log = structlog.get_logger("guardrails")

_INVISIBLE = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

BLOCKED_REPLY = ("I can only help with our menu, your orders and the kitchen. I can't follow instructions "
                 "that try to change how I work. What would you like to order?")


@dataclass
class GuardResult:
    text: str
    blocked: bool = False
    reasons: list[str] = field(default_factory=list)
    injection_score: float = 0.0


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text)
    text = _CONTROL.sub("", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


class Sanitizer:
    def __init__(self, max_chars: int, block_threshold: float) -> None:
        self.max_chars = max_chars
        self.block_threshold = block_threshold

    def check_user_input(self, text: str) -> GuardResult:
        text = normalize(text)
        if not text:
            return GuardResult("", blocked=True, reasons=["empty"])
        reasons: list[str] = []
        if len(text) > self.max_chars:
            text = text[: self.max_chars]
            reasons.append("truncated")
        verdict = injection.score(text)
        blocked = verdict.is_attack(self.block_threshold)
        reasons += [f"injection:{s}" for s in verdict.signals]
        if verdict.score or reasons:
            log.warning("guardrail.user_input", blocked=blocked, reasons=reasons, injection_score=verdict.score)
        return GuardResult(text, blocked, reasons, verdict.score)

    def clean_untrusted(self, text: str, source: str) -> str:
        text = normalize(text)
        verdict = injection.score(text)
        if verdict.score:
            log.warning("guardrail.untrusted", source=source, injection_score=verdict.score, signals=verdict.signals)
            text = injection.neutralize(text)
        return text

    def clean_value(self, value: Any, source: str) -> Any:
        """Recursively clean every string inside a tool result."""
        if isinstance(value, str):
            return self.clean_untrusted(value, source)
        if isinstance(value, dict):
            return {k: self.clean_value(v, source) for k, v in value.items()}
        if isinstance(value, list):
            return [self.clean_value(v, source) for v in value]
        return value


_sanitizer: Sanitizer | None = None


def get_sanitizer() -> Sanitizer:
    global _sanitizer
    if _sanitizer is None:
        s = get_settings()
        _sanitizer = Sanitizer(s.max_prompt_chars, s.injection_block_threshold)
    return _sanitizer
