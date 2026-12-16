"""Order state machine, kitchen fulfilment, substitutions and refunds.

All business invariants live here, not in prompts:
* customers can only touch their own orders;
* stock is reserved when an order is placed (and for any change made after that);
* customers can change an order only before the kitchen starts it;
* unavailable lines are never charged: they are refunded or substituted.
"""

from __future__ import annotations

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.domain.common import Actor, DomainError, Forbidden, InvalidState, NotFound, OutOfStock
from app.domain.menu import find_item, money
from app.models import LineStatus, MenuItem, Order, OrderEvent, OrderLine, OrderStatus, Role

log = structlog.get_logger("domain.orders")

S = OrderStatus
EDITABLE_BY_CUSTOMER = (S.draft, S.placed)
ACTIVE = (S.placed, S.preparing, S.partially_fulfilled, S.ready)
CHARGED_LINES = (LineStatus.pending, LineStatus.fulfilled)
MAX_LINES = 30


# --------------------------------------------------------------------------- helpers

def _event(order: Order, kind: str, message: str, actor: Actor | None, notify: bool = False) -> None:
    order.events.append(OrderEvent(kind=kind, message=message, actor_id=actor.user_id if actor else None,
                                   notify_customer=notify))
    log.info("order.event", order_id=order.id, kind=kind, status=order.status.value)


def _reserve(item: MenuItem, qty: int) -> None:
    if item.stock < qty:
        raise OutOfStock(
            f"Sorry, only {item.stock} portion(s) of {item.name} left." if item.stock else f"Sorry, {item.name} is sold out.",
            item=item.name, item_id=item.id, available=item.stock,
        )
    item.stock -= qty


def _release(item: MenuItem, qty: int) -> None:
    item.stock += qty


def _reserves_stock(order: Order) -> bool:
    return order.status != S.draft


def _check_qty(qty: int) -> None:
    max_qty = get_settings().max_qty_per_line
    if not 1 <= qty <= max_qty:
        raise DomainError(f"Quantity must be between 1 and {max_qty} per item.")


def get_order(db: Session, actor: Actor, order_id: int) -> Order:
    order = db.get(Order, order_id)
    if order is None or (actor.role == Role.customer and order.customer_id != actor.user_id):
        # Same message whether missing or not yours: don't leak other customers' order ids.
        raise NotFound(f"Order #{order_id} not found.")
    return order


def _customer_target(db: Session, actor: Actor, order_id: int | None, session_id: str | None) -> Order:
    """The order a customer is editing: the given one, else their open draft (created on demand)."""
    if order_id is not None:
        order = get_order(db, actor, order_id)
    else:
        order = db.scalar(select(Order).where(Order.customer_id == actor.user_id, Order.status == S.draft)
                          .order_by(Order.id.desc()))
        if order is None:
            if actor.role != Role.customer:
                raise DomainError("Staff must specify which order to change.")
            order = Order(customer_id=actor.user_id, status=S.draft, chat_session_id=session_id)
            db.add(order)
            db.flush()
            _event(order, "created", "Order started.", actor)
    if actor.role == Role.customer and order.status not in EDITABLE_BY_CUSTOMER:
        raise InvalidState(
            f"Order #{order.id} is {order.status.value.replace('_', ' ')} and can no longer be changed here. "
            "Please ask the front desk for help.", order_id=order.id, status=order.status.value)
    if actor.role == Role.frontdesk and order.status not in (S.draft, S.placed):
        raise InvalidState(f"Order #{order.id} is already with the kitchen; cancel it instead of editing it.")
    if actor.role == Role.chef:
        raise Forbidden("The kitchen cannot edit customer orders.")
    return order


def _find_line(order: Order, item_ref: str | int | None, line_id: int | None,
               statuses: tuple[LineStatus, ...] = (LineStatus.pending,)) -> OrderLine:
    lines = [ln for ln in order.lines if ln.status in statuses]
    if line_id is not None:
        for ln in lines:
            if ln.id == line_id:
                return ln
        raise NotFound(f"Line {line_id} not found on order #{order.id}.")
    if item_ref is None:
        raise DomainError("Say which item.")
    ref = str(item_ref).strip().lower()
    hits = [ln for ln in lines if ln.menu_item.name.lower() == ref or ref in ln.menu_item.name.lower()
            or ref.rstrip("s") in ln.menu_item.name.lower()]
    if not hits:
        raise NotFound(f"{item_ref} is not on order #{order.id}.")
    if len({h.menu_item_id for h in hits}) > 1:
        raise DomainError(f"'{item_ref}' matches several items on the order: "
                          + ", ".join(sorted({h.menu_item.name for h in hits})))
    return hits[0]


# --------------------------------------------------------------------------- views

def line_dict(ln: OrderLine) -> dict:
    d = {"line_id": ln.id, "item": ln.menu_item.name, "item_id": ln.menu_item_id, "quantity": ln.quantity,
         "unit_price": money(ln.unit_price_cents), "status": ln.status.value}
    if ln.notes:
        d["notes"] = ln.notes
    if ln.status_reason:
        d["reason"] = ln.status_reason
    if ln.replaces_line_id:
        d["replaces_line_id"] = ln.replaces_line_id
    return d


def totals(order: Order) -> tuple[int, int]:
    charged = sum(ln.quantity * ln.unit_price_cents for ln in order.lines if ln.status in CHARGED_LINES)
    refund = 0
    if order.status != S.draft:
        refund = sum(ln.quantity * ln.unit_price_cents for ln in order.lines
                     if ln.status in (LineStatus.unavailable, LineStatus.refunded))
    return charged, refund


def order_dict(order: Order, *, events: int = 3) -> dict:
    charged, refund = totals(order)
    d = {
        "order_id": order.id,
        "status": order.status.value,
        "customer": order.customer.display_name,
        "lines": [line_dict(ln) for ln in order.lines],
        "total": money(charged),
        "created_at": order.created_at.isoformat(),
    }
    if refund:
        d["refund_due"] = money(refund)
    if order.notes:
        d["notes"] = order.notes
    if events:
        d["recent_events"] = [e.message for e in order.events[-events:]]
    return d


def list_orders(db: Session, actor: Actor, active_only: bool = False, limit: int = 20) -> list[dict]:
    stmt = select(Order).order_by(Order.id.desc()).limit(limit)
    if actor.role == Role.customer:
        stmt = stmt.where(Order.customer_id == actor.user_id)
    if active_only:
        stmt = stmt.where(Order.status.in_(ACTIVE))
    if actor.role == Role.chef:
        stmt = stmt.where(Order.status != S.draft)
    return [order_dict(o, events=0) for o in db.scalars(stmt)]


def current_order(db: Session, actor: Actor) -> dict | None:
    """The customer's most relevant order: the open draft, else the latest active one."""
    stmt = select(Order).where(Order.customer_id == actor.user_id)
    draft = db.scalar(stmt.where(Order.status == S.draft).order_by(Order.id.desc()))
    if draft:
        return order_dict(draft)
    active = db.scalar(stmt.where(Order.status.in_(ACTIVE)).order_by(Order.id.desc()))
    return order_dict(active) if active else None


def pop_customer_notifications(db: Session, customer_id: int) -> list[str]:
    events = db.scalars(select(OrderEvent).join(Order).where(
        Order.customer_id == customer_id, OrderEvent.notify_customer.is_(True),
        OrderEvent.seen_by_customer.is_(False)).order_by(OrderEvent.id))
    out = []
    for e in events:
        e.seen_by_customer = True
        out.append(f"Order #{e.order_id}: {e.message}")
    return out


# --------------------------------------------------------------------------- customer / front desk edits

def add_item(db: Session, actor: Actor, item_ref: str | int, quantity: int = 1, notes: str = "",
             order_id: int | None = None, session_id: str | None = None) -> dict:
    _check_qty(quantity)
    order = _customer_target(db, actor, order_id, session_id)
    if order.status == S.draft and session_id:
        order.chat_session_id = session_id  # the draft is being reviewed in this conversation
    item = find_item(db, item_ref)
    if item.stock < quantity:  # check even for drafts, so the customer hears about it early
        _reserve(item, quantity)  # raises OutOfStock with details
    notes = notes.strip()[:200]
    existing = next((ln for ln in order.lines if ln.menu_item_id == item.id and ln.status == LineStatus.pending
                     and ln.notes == notes), None)
    if existing:
        _check_qty(existing.quantity + quantity)
    elif len(order.lines) >= MAX_LINES:
        raise DomainError("This order has too many lines.")
    if _reserves_stock(order):
        _reserve(item, quantity)
    if existing:
        existing.quantity += quantity
    else:
        order.lines.append(OrderLine(menu_item=item, quantity=quantity, unit_price_cents=item.price_cents, notes=notes,
                                     status=LineStatus.pending))
    if order.status != S.draft:
        _event(order, "changed", f"Added {quantity} x {item.name}.", actor, notify=actor.role != Role.customer)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


def set_quantity(db: Session, actor: Actor, item_ref: str | int, quantity: int, notes: str = "",
                 order_id: int | None = None, session_id: str | None = None) -> dict:
    """Idempotent upsert: make the order contain exactly `quantity` of the item (0 removes it).
    Safer for LLM callers than relative adds: restating an order never doubles it."""
    order = _customer_target(db, actor, order_id, session_id)
    item = find_item(db, item_ref)
    line = next((ln for ln in order.lines if ln.menu_item_id == item.id and ln.status == LineStatus.pending), None)
    if line is None:
        if quantity <= 0:
            return {"ok": True, "order": order_dict(order, events=0)}
        return add_item(db, actor, item.id, quantity, notes, order.id, session_id)
    if notes:
        line.notes = notes.strip()[:200]
    return update_quantity(db, actor, quantity, line_id=line.id, order_id=order.id)


def update_quantity(db: Session, actor: Actor, quantity: int, item_ref: str | int | None = None,
                    line_id: int | None = None, order_id: int | None = None) -> dict:
    order = _customer_target(db, actor, order_id, None)
    line = _find_line(order, item_ref, line_id)
    if quantity <= 0:
        return remove_item(db, actor, line_id=line.id, order_id=order.id)
    _check_qty(quantity)
    delta = quantity - line.quantity
    if _reserves_stock(order):
        if delta > 0:
            _reserve(line.menu_item, delta)
        elif delta < 0:
            _release(line.menu_item, -delta)
    elif delta > 0 and line.menu_item.stock < quantity:
        _reserve(line.menu_item, quantity)  # raises
    old = line.quantity
    line.quantity = quantity
    if order.status != S.draft:
        _event(order, "changed", f"{line.menu_item.name}: quantity {old} → {quantity}.", actor,
               notify=actor.role != Role.customer)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


def remove_item(db: Session, actor: Actor, item_ref: str | int | None = None, line_id: int | None = None,
                order_id: int | None = None) -> dict:
    order = _customer_target(db, actor, order_id, None)
    line = _find_line(order, item_ref, line_id)
    if _reserves_stock(order):
        _release(line.menu_item, line.quantity)
    name = line.menu_item.name
    order.lines.remove(line)
    if order.status != S.draft:
        _event(order, "changed", f"Removed {name}.", actor, notify=actor.role != Role.customer)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


def draft_signature(db: Session, customer_id: int) -> str | None:
    """A fingerprint of the customer's draft contents (order id + items + quantities + notes)."""
    draft = db.scalar(select(Order).where(Order.customer_id == customer_id, Order.status == S.draft)
                      .order_by(Order.id.desc()))
    if draft is None or not draft.lines:
        return None
    parts = sorted(f"{ln.menu_item_id}x{ln.quantity}:{ln.notes}" for ln in draft.lines)
    return f"{draft.id}|" + ",".join(parts)


def confirm_order(db: Session, actor: Actor, order_id: int | None = None, notes: str = "",
                  shown_signature: str | None = None, require_shown: bool = False) -> dict:
    """Place a draft. With require_shown (the chat path), the exact draft contents must have been shown
    to the customer at the end of a previous turn: a model cannot add items and confirm in one breath,
    or confirm a draft the customer never saw in this conversation."""
    order = _customer_target(db, actor, order_id, None)
    if order.status != S.draft:
        raise InvalidState(f"Order #{order.id} is already {order.status.value}.")
    if require_shown and shown_signature != draft_signature(db, order.customer_id):
        raise InvalidState("The customer has not seen this exact order yet. Show them the order summary with "
                           "the total and ask them to confirm; then confirm on their next message.",
                           order=order_dict(order, events=0))
    if not order.lines:
        raise DomainError("The order is empty; add something first.")
    # All-or-nothing reservation: check everything first, so a failure leaves stock untouched.
    for ln in order.lines:
        if ln.menu_item.stock < ln.quantity:
            _reserve(ln.menu_item, ln.quantity)  # raises OutOfStock naming the item
    for ln in order.lines:
        _reserve(ln.menu_item, ln.quantity)
    order.status = S.placed
    if notes:
        order.notes = notes.strip()[:500]
    _event(order, "placed", f"Order placed, total {order_dict(order, events=0)['total']}.", actor)
    db.flush()
    return {"ok": True, "order": order_dict(order)}


def cancel_order(db: Session, actor: Actor, order_id: int | None = None, reason: str = "") -> dict:
    if actor.role == Role.chef:
        raise Forbidden("The kitchen cannot cancel orders; use partial fulfilment instead.")
    if order_id is None:
        draft = db.scalar(select(Order).where(Order.customer_id == actor.user_id,
                                              Order.status.in_(EDITABLE_BY_CUSTOMER)).order_by(Order.id.desc()))
        if draft is None:
            raise NotFound("You have no open order to cancel.")
        order = draft
    else:
        order = get_order(db, actor, order_id)
    allowed = EDITABLE_BY_CUSTOMER if actor.role == Role.customer else (*EDITABLE_BY_CUSTOMER, S.preparing,
                                                                          S.partially_fulfilled, S.ready)
    if order.status not in allowed:
        raise InvalidState(f"Order #{order.id} is {order.status.value.replace('_', ' ')} and cannot be cancelled"
                           + (" by you; please ask the front desk." if actor.role == Role.customer else "."))
    if order.status == S.placed:  # food not started yet: give the stock back
        for ln in order.lines:
            if ln.status == LineStatus.pending:
                _release(ln.menu_item, ln.quantity)
    order.status = S.cancelled
    _event(order, "cancelled", "Order cancelled." + (f" Reason: {reason[:200]}" if reason else ""), actor,
           notify=actor.role != Role.customer)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


# --------------------------------------------------------------------------- kitchen

def kitchen_queue(db: Session) -> list[dict]:
    stmt = select(Order).where(Order.status.in_((S.placed, S.preparing, S.partially_fulfilled))).order_by(Order.id)
    return [order_dict(o, events=0) for o in db.scalars(stmt)]


def start_order(db: Session, actor: Actor, order_id: int) -> dict:
    if actor.role != Role.chef:
        raise Forbidden("Only the kitchen can start orders.")
    order = get_order(db, actor, order_id)
    if order.status != S.placed:
        raise InvalidState(f"Order #{order.id} is {order.status.value}, not waiting to be started.")
    order.status = S.preparing
    _event(order, "preparing", "The kitchen has started your order.", actor, notify=True)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


def _derive_status(order: Order) -> OrderStatus:
    statuses = {ln.status for ln in order.lines}
    if LineStatus.pending in statuses:
        return S.preparing
    if LineStatus.unavailable in statuses:
        return S.partially_fulfilled
    return S.ready


def report_fulfilment(db: Session, actor: Actor, order_id: int, unavailable: list[dict] | None = None,
                      mark_out_of_stock: bool = True) -> dict:
    """Kitchen reports the outcome of all pending lines.

    `unavailable` is a list of {"item": name-or-id | "line_id": id, "reason": str}. Every other pending
    line is marked fulfilled. If anything is unavailable, the order becomes partially fulfilled and the
    customer is notified with the refund amount.
    """
    if actor.role != Role.chef:
        raise Forbidden("Only the kitchen can report fulfilment.")
    order = get_order(db, actor, order_id)
    if order.status == S.placed:
        order.status = S.preparing
    if order.status != S.preparing:
        raise InvalidState(f"Order #{order.id} is {order.status.value}; nothing to fulfil.")

    missing: list[OrderLine] = []
    for u in unavailable or []:
        line = _find_line(order, u.get("item"), u.get("line_id"))
        line.status = LineStatus.unavailable
        line.status_reason = str(u.get("reason") or "unavailable")[:200]
        missing.append(line)
        if mark_out_of_stock:
            line.menu_item.stock = 0
    for ln in order.lines:
        if ln.status == LineStatus.pending:
            ln.status = LineStatus.fulfilled

    order.status = _derive_status(order)
    if missing:
        refund = sum(ln.quantity * ln.unit_price_cents for ln in missing)
        names = ", ".join(f"{ln.quantity} x {ln.menu_item.name} ({ln.status_reason})" for ln in missing)
        _event(order, "partial", f"Partially fulfilled. Unavailable: {names}. You won't be charged "
               f"{money(refund)} for these; you can choose a substitute or accept the refund.", actor, notify=True)
    else:
        _event(order, "ready", "Your order is ready!", actor, notify=True)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


# --------------------------------------------------------------------------- partial fulfilment resolution

def substitute_item(db: Session, actor: Actor, order_id: int, new_item_ref: str | int,
                    unavailable_item: str | int | None = None, line_id: int | None = None,
                    quantity: int | None = None) -> dict:
    if actor.role == Role.chef:
        raise Forbidden("The kitchen cannot choose substitutes for customers.")
    order = get_order(db, actor, order_id)
    if order.status not in (S.partially_fulfilled, S.preparing):
        raise InvalidState(f"Order #{order.id} has no unavailable items to substitute.")
    old = _find_line(order, unavailable_item, line_id, statuses=(LineStatus.unavailable,))
    new_item = find_item(db, new_item_ref)
    qty = quantity or old.quantity
    _check_qty(qty)
    _reserve(new_item, qty)
    old.status = LineStatus.substituted
    order.lines.append(OrderLine(menu_item=new_item, quantity=qty, unit_price_cents=new_item.price_cents, status=LineStatus.pending,
                                 replaces_line_id=old.id))
    order.status = _derive_status(order)
    _event(order, "substituted", f"{old.menu_item.name} replaced with {qty} x {new_item.name}.", actor,
           notify=actor.role != Role.customer)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


def accept_refund(db: Session, actor: Actor, order_id: int) -> dict:
    if actor.role == Role.chef:
        raise Forbidden("The kitchen cannot accept refunds for customers.")
    order = get_order(db, actor, order_id)
    lines = [ln for ln in order.lines if ln.status == LineStatus.unavailable]
    if not lines:
        raise InvalidState(f"Order #{order.id} has no unavailable items awaiting a decision.")
    for ln in lines:
        ln.status = LineStatus.refunded
    order.status = _derive_status(order)
    _, refund = totals(order)
    _event(order, "refund_accepted", f"Refund of {money(refund)} accepted for unavailable items.", actor,
           notify=actor.role != Role.customer)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}


def complete_order(db: Session, actor: Actor, order_id: int) -> dict:
    if actor.role != Role.frontdesk:
        raise Forbidden("Only the front desk can hand over orders.")
    order = get_order(db, actor, order_id)
    if order.status == S.partially_fulfilled:
        accept_refund(db, actor, order_id)
    if order.status != S.ready:
        raise InvalidState(f"Order #{order.id} is {order.status.value}, not ready for handover.")
    order.status = S.completed
    _event(order, "completed", "Order handed over. Enjoy your meal!", actor, notify=True)
    db.flush()
    return {"ok": True, "order": order_dict(order, events=0)}
