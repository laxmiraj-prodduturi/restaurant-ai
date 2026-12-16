"""Inventory tools (inventory_agent)."""

from __future__ import annotations

from google.adk.tools import ToolContext
from sqlalchemy.orm import Session

from app.agents.tools.base import actor_from, domain_tool
from app.domain import inventory


@domain_tool
def check_availability(db: Session, items: list[str], quantity: int = 1) -> dict:
    """Check whether items are in stock for a quantity.

    Args:
        items: Menu item names.
        quantity: Portions needed of each item.
    """
    return {"ok": True, "availability": inventory.check_availability(db, items, quantity)}


@domain_tool
def low_stock_report(db: Session) -> dict:
    """Staff: list items at or below the low-stock threshold."""
    return {"ok": True, "items": inventory.low_stock_report(db)}


@domain_tool
def restock_item(db: Session, item: str, quantity: int, tool_context: ToolContext) -> dict:
    """Chef: add portions to an item's stock.

    Args:
        item: Menu item name.
        quantity: Portions to add (1-500).
    """
    return inventory.restock(db, actor_from(tool_context), item, quantity)


INVENTORY_TOOLS = [check_availability, low_stock_report, restock_item]
