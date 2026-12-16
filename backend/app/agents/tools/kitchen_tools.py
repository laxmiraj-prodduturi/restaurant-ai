"""Kitchen tools (kitchen_agent)."""

from __future__ import annotations

from google.adk.tools import ToolContext
from sqlalchemy.orm import Session

from app.agents.tools.base import actor_from, domain_tool
from app.domain import inventory, orders


@domain_tool
def kitchen_queue(db: Session) -> dict:
    """Show orders waiting for or being handled by the kitchen."""
    return {"ok": True, "orders": orders.kitchen_queue(db)}


@domain_tool
def start_order(db: Session, order_id: int, tool_context: ToolContext) -> dict:
    """Start preparing a placed order.

    Args:
        order_id: The order number.
    """
    return orders.start_order(db, actor_from(tool_context), order_id)


@domain_tool
def report_fulfilment(db: Session, order_id: int, unavailable_items: list[str], tool_context: ToolContext,
                      reason: str = "") -> dict:
    """Report the outcome of an order. All pending items are marked fulfilled except unavailable_items,
    which are marked unavailable (and out of stock); the customer is notified and not charged for them.

    Args:
        order_id: The order number.
        unavailable_items: Names of items that could not be made. Empty list if everything is done.
        reason: Why the items are unavailable, e.g. "ran out of salmon".
    """
    unavailable = [{"item": name, "reason": reason or "unavailable"} for name in unavailable_items]
    return orders.report_fulfilment(db, actor_from(tool_context), order_id, unavailable)


@domain_tool
def mark_item_out_of_stock(db: Session, item: str, tool_context: ToolContext) -> dict:
    """Mark a menu item as sold out (stock 0).

    Args:
        item: Menu item name.
    """
    return inventory.set_out_of_stock(db, actor_from(tool_context), item)


KITCHEN_TOOLS = [kitchen_queue, start_order, report_fulfilment, mark_item_out_of_stock]
