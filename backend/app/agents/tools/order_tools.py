"""Order tools (order_agent)."""

from __future__ import annotations

from google.adk.tools import ToolContext
from sqlalchemy.orm import Session

from app.agents.tools.base import actor_from, domain_tool
from app.domain import menu, orders


@domain_tool
def view_current_order(db: Session, tool_context: ToolContext) -> dict:
    """Show the customer's current order: the open draft, or else the latest active order."""
    current = orders.current_order(db, actor_from(tool_context))
    return {"ok": True, "order": current} if current else {"ok": True, "order": None, "message": "No open order."}


@domain_tool
def list_my_orders(db: Session, tool_context: ToolContext) -> dict:
    """List the customer's recent orders with their status."""
    return {"ok": True, "orders": orders.list_orders(db, actor_from(tool_context))}


@domain_tool
def get_order(db: Session, order_id: int, tool_context: ToolContext) -> dict:
    """Get one order with its lines, status, total, refund and recent updates.

    Args:
        order_id: The order number.
    """
    return {"ok": True, "order": orders.order_dict(orders.get_order(db, actor_from(tool_context), order_id), events=5)}


@domain_tool
def set_item_quantity(db: Session, item: str, quantity: int, tool_context: ToolContext, notes: str = "",
                      order_id: int | None = None) -> dict:
    """Set the TOTAL quantity of an item on the order: adds it if missing, changes it if present, 0 removes it.
    Idempotent: calling it twice with the same values changes nothing. Without order_id, uses the customer's
    draft order (created if needed). If the order is already placed, stock is reserved immediately.

    Args:
        item: Menu item name.
        quantity: The total number of portions wanted on the order (0-20).
        notes: Optional preparation notes, e.g. "extra spicy".
        order_id: Optional order number to change instead of the draft (front desk must give it).
    """
    return orders.set_quantity(db, actor_from(tool_context), item, quantity, notes, order_id,
                               tool_context.state.get("chat_session_id"))


@domain_tool
def confirm_order(db: Session, tool_context: ToolContext, notes: str = "") -> dict:
    """Place the customer's draft order. Call ONLY after the customer explicitly confirmed the summary.

    Args:
        notes: Optional notes for the whole order.
    """
    return orders.confirm_order(db, actor_from(tool_context), None, notes,
                                shown_signature=tool_context.state.get("draft_shown") or None, require_shown=True)


@domain_tool
def cancel_order(db: Session, tool_context: ToolContext, order_id: int | None = None, reason: str = "") -> dict:
    """Cancel an order. Customers can cancel only before the kitchen starts it.

    Args:
        order_id: Order number; defaults to the customer's open order.
        reason: Optional reason.
    """
    return orders.cancel_order(db, actor_from(tool_context), order_id, reason)


@domain_tool
def substitute_item(db: Session, order_id: int, unavailable_item: str, new_item: str, tool_context: ToolContext,
                    quantity: int | None = None) -> dict:
    """After a partial fulfilment, replace an unavailable item with another menu item.

    Args:
        order_id: The order number.
        unavailable_item: Name of the item the kitchen could not make.
        new_item: Name of the replacement menu item.
        quantity: Optional quantity; defaults to the original quantity.
    """
    return orders.substitute_item(db, actor_from(tool_context), order_id, new_item, unavailable_item=unavailable_item,
                                  quantity=quantity)


@domain_tool
def accept_refund(db: Session, order_id: int, tool_context: ToolContext) -> dict:
    """After a partial fulfilment, accept a refund for all unavailable items instead of substitutes.

    Args:
        order_id: The order number.
    """
    return orders.accept_refund(db, actor_from(tool_context), order_id)


@domain_tool
def list_active_orders(db: Session, tool_context: ToolContext) -> dict:
    """Front desk: list all active orders (placed, preparing, partially fulfilled, ready)."""
    return {"ok": True, "orders": orders.list_orders(db, actor_from(tool_context), active_only=True)}


@domain_tool
def complete_order(db: Session, order_id: int, tool_context: ToolContext) -> dict:
    """Front desk: hand a ready order over to the customer.

    Args:
        order_id: The order number.
    """
    return orders.complete_order(db, actor_from(tool_context), order_id)


ORDER_TOOLS = [view_current_order, list_my_orders, get_order, set_item_quantity,
               confirm_order, cancel_order, substitute_item, accept_refund, list_active_orders, complete_order]
