"""Menu tools (menu_agent)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.agents.tools.base import domain_tool
from app.domain import menu


@domain_tool
def search_menu(db: Session, query: str = "", category: str = "", dietary_tags: list[str] | None = None,
                exclude_allergens: list[str] | None = None, max_price: float | None = None) -> dict:
    """Search the menu. Only items currently available are returned.

    Args:
        query: Free text to match in names and descriptions, e.g. "paneer". Empty for everything.
        category: One of starter, main, bread, side, drink, dessert. Empty for all.
        dietary_tags: Tags every result must have: vegetarian, vegan, spicy, gluten-free.
        exclude_allergens: Allergens to avoid: nuts, dairy, gluten, fish, egg.
        max_price: Maximum price in dollars.
    """
    items = menu.search_menu(db, query or None, category or None, dietary_tags, exclude_allergens,
                             int(max_price * 100) if max_price else None)
    return {"ok": True, "count": len(items), "items": items}


@domain_tool
def get_item_details(db: Session, item: str) -> dict:
    """Get full details of one menu item (price, description, tags, allergens, availability).

    Args:
        item: The item's name (or id).
    """
    return {"ok": True, "item": menu.item_dict(menu.find_item(db, item))}


@domain_tool
def suggest_alternatives(db: Session, item: str, exclude_allergens: list[str] | None = None) -> dict:
    """Suggest up to 3 in-stock alternatives to an item (same category, compatible diet, similar price).

    Args:
        item: The unavailable or unwanted item's name.
        exclude_allergens: Allergens the alternatives must not contain.
    """
    original = menu.find_item(db, item)
    return {"ok": True, "original": original.name,
            "alternatives": menu.suggest_alternatives(db, original, exclude_allergens)}


MENU_TOOLS = [search_menu, get_item_details, suggest_alternatives]
