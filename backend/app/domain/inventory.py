"""Inventory: portion-level stock per menu item."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.domain.common import Actor, DomainError, Forbidden
from app.domain.menu import find_item
from app.models import MenuItem, Role


def check_availability(db: Session, item_refs: list[str], quantity: int = 1) -> list[dict]:
    out = []
    for ref in item_refs:
        try:
            item = find_item(db, ref)
        except DomainError as e:
            out.append({"item": ref, **e.to_dict()})
            continue
        out.append({"item_id": item.id, "name": item.name, "available": item.stock >= quantity,
                    "portions_left": item.stock if item.stock <= get_settings().low_stock_threshold else "plenty"})
    return out


def low_stock_report(db: Session, threshold: int | None = None) -> list[dict]:
    t = get_settings().low_stock_threshold if threshold is None else threshold
    items = db.scalars(select(MenuItem).where(MenuItem.stock <= t).order_by(MenuItem.stock))
    return [{"item_id": i.id, "name": i.name, "stock": i.stock} for i in items]


def stock_table(db: Session) -> list[dict]:
    return [{"item_id": i.id, "name": i.name, "category": i.category, "stock": i.stock}
            for i in db.scalars(select(MenuItem).order_by(MenuItem.category, MenuItem.name))]


def restock(db: Session, actor: Actor, item_ref: str | int, quantity: int) -> dict:
    if actor.role != Role.chef:
        raise Forbidden("Only the kitchen can change stock.")
    if not 1 <= quantity <= 500:
        raise DomainError("Restock quantity must be between 1 and 500.")
    item = find_item(db, item_ref)
    item.stock += quantity
    return {"ok": True, "name": item.name, "stock": item.stock}


def set_out_of_stock(db: Session, actor: Actor, item_ref: str | int) -> dict:
    if actor.role != Role.chef:
        raise Forbidden("Only the kitchen can change stock.")
    item = find_item(db, item_ref)
    item.stock = 0
    return {"ok": True, "name": item.name, "stock": 0}
