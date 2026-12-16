"""RBAC policy: which roles may use which tool (function tools and agent tools).

Enforced twice: the agent factory only gives a role's agents the tools listed for that role,
and GuardrailPlugin re-checks every tool call at run time. Domain services then check ownership.
"""

from __future__ import annotations

from app.models import Role

C, K, F = Role.customer, Role.chef, Role.frontdesk
ALL = frozenset({C, K, F})
STAFF = frozenset({K, F})

TOOL_POLICY: dict[str, frozenset[Role]] = {
    # agents (as tools of the orchestrator)
    "menu_agent": ALL,
    "order_agent": frozenset({C, F}),
    "kitchen_agent": frozenset({K}),
    "inventory_agent": ALL,
    # menu
    "search_menu": ALL,
    "get_item_details": ALL,
    "suggest_alternatives": ALL,
    # orders
    "view_current_order": frozenset({C}),
    "list_my_orders": frozenset({C}),
    "set_item_quantity": frozenset({C, F}),
    "confirm_order": frozenset({C}),
    "cancel_order": frozenset({C, F}),
    "substitute_item": frozenset({C, F}),
    "accept_refund": frozenset({C, F}),
    "get_order": frozenset({C, F}),
    "list_active_orders": frozenset({F}),
    "complete_order": frozenset({F}),
    # kitchen
    "kitchen_queue": frozenset({K}),
    "start_order": frozenset({K}),
    "report_fulfilment": frozenset({K}),
    "mark_item_out_of_stock": frozenset({K}),
    # inventory
    "check_availability": ALL,
    "low_stock_report": STAFF,
    "restock_item": frozenset({K}),
}


def is_allowed(tool_name: str, role: Role | str | None) -> bool:
    if role is None:
        return False
    try:
        role = Role(role)
    except ValueError:
        return False
    return role in TOOL_POLICY.get(tool_name, frozenset())  # default deny
