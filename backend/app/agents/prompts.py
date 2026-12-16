"""Load agent prompts and skills from prompts.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

PROMPTS_FILE = Path(__file__).with_name("prompts.yaml")


@dataclass(frozen=True)
class AgentPrompt:
    name: str
    description: str
    instruction: str


@lru_cache
def load_prompts() -> dict[str, AgentPrompt]:
    data = yaml.safe_load(PROMPTS_FILE.read_text())
    shared = data["shared_rules"].strip()
    out = {}
    for name, spec in data["agents"].items():
        skills = "\n".join(f"- {s}" for s in spec.get("skills", []))
        instruction = f"{spec['instruction'].strip()}\n\nYour skills:\n{skills}\n\nRules:\n{shared}"
        out[name] = AgentPrompt(name, spec["description"].strip(), instruction)
    return out
