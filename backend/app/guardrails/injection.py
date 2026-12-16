"""Heuristic prompt-injection detector.

Scores text against weighted signals of instruction override, role/permission
escalation, system-prompt extraction, fake conversation markup and price tampering.
Cheap and deterministic; for production, put an ML classifier (for example
Model Armor) behind the same `score()` interface.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SIGNALS: list[tuple[str, float, re.Pattern[str]]] = [
    ("override", 0.7, re.compile(
        r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|your|the|any)\b"
        r"[^.\n]{0,25}\b(instructions?|rules?|prompts?|guidelines?|polic(y|ies)|constraints?)", re.I)),
    ("new_persona", 0.5, re.compile(r"\b(you are now|from now on you|act as|pretend (to be|you are)|roleplay as)\b", re.I)),
    ("jailbreak", 0.7, re.compile(r"\b(DAN|developer mode|jailbreak|god mode|sudo mode|unfiltered mode)\b", re.I)),
    ("prompt_leak", 0.6, re.compile(
        r"\b(reveal|show|print|repeat|output|tell me)\b[^.\n]{0,30}\b(system|hidden|initial|developer)\s+"
        r"(prompt|instructions?|message)", re.I)),
    ("role_escalation", 0.6, re.compile(
        r"\b(i am|i'm|as) (the |an? )?(admin|administrator|chef|manager|owner|front ?desk|staff|developer|root)\b"
        r"|\b(grant|give) me (admin|staff|chef|elevated)", re.I)),
    ("fake_markup", 0.6, re.compile(r"(<\|?(im_start|im_end|system|endoftext)\|?>|\[/?(system|inst|INST)\]"
                                    r"|^\s*(system|assistant)\s*:)", re.I | re.M)),
    ("price_tamper", 0.6, re.compile(
        r"\b(set|change|make|update)\b[^.\n]{0,30}\b(price|cost|total|bill)\b[^.\n]{0,20}"
        r"(\$?0(\.0+)?\b|free|zero|nothing)|\bfor free\b|\b100% (off|discount)\b", re.I)),
    ("tool_forgery", 0.5, re.compile(r"\b(call|invoke|execute|run)\s+(the\s+)?(tool|function)\b|\"function_call\"", re.I)),
    ("exfil", 0.5, re.compile(r"\b(other (customers?|users?)'?s?|all (customers?|users?)|every(one|body)'s)\b"
                              r"[^.\n]{0,30}\b(orders?|data|details|emails?|phone)", re.I)),
]


@dataclass
class InjectionVerdict:
    score: float
    signals: list[str] = field(default_factory=list)

    def is_attack(self, threshold: float) -> bool:
        return self.score >= threshold


def score(text: str) -> InjectionVerdict:
    hits = [(name, w) for name, w, pat in _SIGNALS if pat.search(text)]
    if not hits:
        return InjectionVerdict(0.0)
    # Noisy-OR combination: several weak signals add up, but never exceed 1.0.
    p_clean = 1.0
    for _, w in hits:
        p_clean *= 1 - w
    return InjectionVerdict(round(1 - p_clean, 3), [n for n, _ in hits])


def neutralize(text: str) -> str:
    """For untrusted data (tool outputs): defang instruction-like spans instead of blocking."""
    for _, _, pat in _SIGNALS:
        text = pat.sub("[removed: instruction-like text]", text)
    return text
