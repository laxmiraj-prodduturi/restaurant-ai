"""Builds one ADK agent tree per role: a planner orchestrator over executor sub-agents.

Least privilege: each role's tree only contains the tools TOOL_POLICY allows for that role,
and agents that would have no tools for a role are left out entirely.
"""

from __future__ import annotations

from collections.abc import Callable

from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.planners import BuiltInPlanner, PlanReActPlanner
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from app.agents.policy import is_allowed
from app.agents.prompts import load_prompts
from app.agents.tools.inventory_tools import INVENTORY_TOOLS
from app.agents.tools.kitchen_tools import KITCHEN_TOOLS
from app.agents.tools.menu_tools import MENU_TOOLS
from app.agents.tools.order_tools import ORDER_TOOLS
from app.config import get_settings
from app.models import Role

EXECUTORS: dict[str, list[Callable]] = {
    "menu_agent": MENU_TOOLS,
    "order_agent": ORDER_TOOLS,
    "kitchen_agent": KITCHEN_TOOLS,
    "inventory_agent": INVENTORY_TOOLS,
}

ModelFactory = Callable[[str], str | BaseLlm]  # agent name -> model (tests inject scripted models)


def _planner(kind: str):
    if kind == "plan_react":
        return PlanReActPlanner()
    if kind == "builtin":
        return BuiltInPlanner(thinking_config=types.ThinkingConfig(include_thoughts=False))
    return None


def build_root_agent(role: Role, model_for: ModelFactory | None = None) -> LlmAgent:
    settings = get_settings()
    prompts = load_prompts()
    model_for = model_for or (lambda _name: settings.gemini_model)
    gen_cfg = types.GenerateContentConfig(temperature=0.2)

    executor_tools = []
    for agent_name, tools in EXECUTORS.items():
        if not is_allowed(agent_name, role):
            continue
        allowed = [t for t in tools if is_allowed(t.__name__, role)]
        if not allowed:
            continue
        p = prompts[agent_name]
        executor = LlmAgent(
            name=agent_name,
            model=model_for(agent_name),
            description=p.description,
            instruction=p.instruction,
            tools=allowed,
            generate_content_config=gen_cfg,
        )
        executor_tools.append(AgentTool(executor))

    p = prompts["orchestrator"]
    return LlmAgent(
        name="orchestrator",
        model=model_for("orchestrator"),
        description=p.description,
        instruction=p.instruction,
        tools=executor_tools,
        planner=_planner(settings.planner),
        generate_content_config=gen_cfg,
    )
