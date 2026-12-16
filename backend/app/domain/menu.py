"""Menu lookup, search, recommendations and alternatives (deterministic)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.common import Ambiguous, NotFound
from app.models import MenuItem

CATEGORIES = ("starter", "main", "bread", "side", "drink", "dessert")


def money(cents: int) -> str:
    return f"${cents / 100:.2f}"


def item_dict(item: MenuItem, *, with_stock: bool = False) -> dict:
    d = {
        "item_id": item.id,
        "name": item.name,
        "category": item.category,
        "price": money(item.price_cents),
        "tags": item.tags,
        "allergens": item.allergens,
        "description": item.description,
        "available": item.stock > 0,
    }
    if with_stock:
        d["stock"] = item.stock
    return d


def find_item(db: Session, ref: str | int) -> MenuItem:
    """Resolve a menu item from an id or a (case-insensitive, partial) name."""
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        item = db.get(MenuItem, int(ref))
        if item is None:
            raise NotFound(f"No menu item with id {ref}.")
        return item
    name = str(ref).strip().lower()
    if not name:
        raise NotFound("Please name a menu item.")
    exact = db.scalar(select(MenuItem).where(func.lower(MenuItem.name) == name))
    if exact:
        return exact
    matches = list(db.scalars(select(MenuItem).where(func.lower(MenuItem.name).contains(name))))
    if not matches:
        # tolerate simple plurals ("samosas", "naans")
        singular = name.rstrip("s")
        matches = list(db.scalars(select(MenuItem).where(func.lower(MenuItem.name).contains(singular))))
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise NotFound(f"'{ref}' is not on our menu.")
    raise Ambiguous(f"'{ref}' matches several items; which one?", candidates=[m.name for m in matches])


def search_menu(
    db: Session,
    query: str | None = None,
    category: str | None = None,
    tags: list[str] | None = None,
    exclude_allergens: list[str] | None = None,
    max_price_cents: int | None = None,
    in_stock_only: bool = True,
) -> list[dict]:
    stmt = select(MenuItem).order_by(MenuItem.category, MenuItem.price_cents)
    if category:
        stmt = stmt.where(MenuItem.category == category.lower())
    if max_price_cents is not None:
        stmt = stmt.where(MenuItem.price_cents <= max_price_cents)
    if in_stock_only:
        stmt = stmt.where(MenuItem.stock > 0)
    items = list(db.scalars(stmt))
    want_tags = {t.lower() for t in tags or []}
    avoid = {a.lower() for a in exclude_allergens or []}
    q = (query or "").lower().strip()
    out = []
    for it in items:
        if want_tags and not want_tags.issubset({t.lower() for t in it.tags}):
            continue
        if avoid & {a.lower() for a in it.allergens}:
            continue
        if q and q not in f"{it.name} {it.description} {it.category}".lower():
            continue
        out.append(item_dict(it))
    return out


def suggest_alternatives(
    db: Session, item: MenuItem, exclude_allergens: list[str] | None = None, limit: int = 3
) -> list[dict]:
    """Rank in-stock substitutes: same category, shared tags, safe allergens, similar price."""
    avoid = {a.lower() for a in exclude_allergens or []}
    candidates = db.scalars(select(MenuItem).where(MenuItem.id != item.id, MenuItem.stock > 0))
    scored: list[tuple[float, MenuItem]] = []
    for c in candidates:
        if avoid & {a.lower() for a in c.allergens}:
            continue
        score = 0.0
        if c.category == item.category:
            score += 3
        score += len(set(c.tags) & set(item.tags))
        # dietary tags must not regress (a vegetarian dish should be replaced by a vegetarian dish)
        for diet in ("vegetarian", "vegan", "gluten-free"):
            if diet in item.tags and diet not in c.tags:
                score -= 4
        score -= abs(c.price_cents - item.price_cents) / 1000
        scored.append((score, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item_dict(c) | {"match_score": round(s, 2)} for s, c in scored[:limit] if s > 0]
