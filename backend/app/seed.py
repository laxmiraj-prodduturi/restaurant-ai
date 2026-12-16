"""Seed the menu and (in dev) demo staff accounts. Idempotent."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import hash_password
from app.config import get_settings
from app.models import MenuItem, Role, User

MENU: list[dict] = [
    # starters
    dict(name="Samosa", category="starter", price_cents=650, stock=40, tags=["vegetarian", "vegan"], allergens=["gluten"],
         description="Crisp pastry filled with spiced potato and peas."),
    dict(name="Paneer Tikka", category="starter", price_cents=1150, stock=20, tags=["vegetarian", "gluten-free"], allergens=["dairy"],
         description="Char-grilled cottage cheese marinated in yogurt and spices."),
    dict(name="Chicken 65", category="starter", price_cents=1250, stock=25, tags=["spicy", "gluten-free"], allergens=[],
         description="Fiery fried chicken with curry leaves and red chilli."),
    dict(name="Salmon Tikka", category="starter", price_cents=1650, stock=3, tags=["gluten-free"], allergens=["fish", "dairy"],
         description="Tandoor-roasted salmon with mustard and dill."),
    # mains
    dict(name="Butter Chicken", category="main", price_cents=1750, stock=30, tags=["gluten-free"], allergens=["dairy", "nuts"],
         description="Tandoori chicken in a creamy tomato and cashew sauce."),
    dict(name="Chicken Biryani", category="main", price_cents=1850, stock=25, tags=["spicy"], allergens=["dairy"],
         description="Fragrant basmati rice layered with spiced chicken."),
    dict(name="Lamb Rogan Josh", category="main", price_cents=2150, stock=4, tags=["spicy", "gluten-free"], allergens=["dairy"],
         description="Slow-cooked Kashmiri lamb curry."),
    dict(name="Palak Paneer", category="main", price_cents=1550, stock=20, tags=["vegetarian", "gluten-free"], allergens=["dairy"],
         description="Cottage cheese in a smooth spiced spinach gravy."),
    dict(name="Chana Masala", category="main", price_cents=1350, stock=30, tags=["vegetarian", "vegan", "gluten-free", "spicy"], allergens=[],
         description="Chickpeas simmered with onion, tomato and warm spices."),
    dict(name="Vegetable Korma", category="main", price_cents=1450, stock=20, tags=["vegetarian", "gluten-free"], allergens=["nuts", "dairy"],
         description="Mixed vegetables in a mild almond and coconut sauce."),
    dict(name="Fish Curry", category="main", price_cents=1950, stock=0, tags=["spicy", "gluten-free"], allergens=["fish"],
         description="Goan-style fish curry with coconut and tamarind."),
    # breads & sides
    dict(name="Garlic Naan", category="bread", price_cents=450, stock=60, tags=["vegetarian"], allergens=["gluten", "dairy"],
         description="Leavened flatbread with garlic and butter."),
    dict(name="Plain Naan", category="bread", price_cents=350, stock=60, tags=["vegetarian"], allergens=["gluten", "dairy"],
         description="Classic tandoor-baked flatbread."),
    dict(name="Jeera Rice", category="side", price_cents=500, stock=50, tags=["vegetarian", "vegan", "gluten-free"], allergens=[],
         description="Basmati rice tempered with cumin."),
    # drinks & desserts
    dict(name="Mango Lassi", category="drink", price_cents=550, stock=40, tags=["vegetarian", "gluten-free"], allergens=["dairy"],
         description="Chilled yogurt smoothie with Alphonso mango."),
    dict(name="Masala Chai", category="drink", price_cents=350, stock=60, tags=["vegetarian", "gluten-free"], allergens=["dairy"],
         description="Spiced milk tea."),
    dict(name="Gulab Jamun", category="dessert", price_cents=600, stock=30, tags=["vegetarian"], allergens=["dairy", "gluten"],
         description="Milk dumplings in rose-cardamom syrup."),
    dict(name="Mango Sorbet", category="dessert", price_cents=550, stock=2, tags=["vegetarian", "vegan", "gluten-free"], allergens=[],
         description="Dairy-free mango sorbet."),
]

DEMO_USERS = [
    ("customer", "Casey Customer", Role.customer),
    ("chef", "Charlie Chef", Role.chef),
    ("frontdesk", "Frankie Frontdesk", Role.frontdesk),
]


def seed(db: Session) -> None:
    existing = {m.name for m in db.scalars(select(MenuItem))}
    for item in MENU:
        if item["name"] not in existing:
            db.add(MenuItem(**item))

    settings = get_settings()
    if settings.seed_demo_users and settings.env != "prod":
        users = {u.username for u in db.scalars(select(User))}
        for username, display, role in DEMO_USERS:
            if username not in users:
                db.add(User(username=username, display_name=display, role=role,
                            password_hash=hash_password(settings.demo_password)))
    db.flush()


def reset_inventory(db: Session) -> None:
    """Put every menu item's stock back to its seed level (handy between manual tests)."""
    levels = {m["name"]: m["stock"] for m in MENU}
    for item in db.scalars(select(MenuItem)):
        if item.name in levels:
            item.stock = levels[item.name]
    db.flush()


def seed_sample_orders(db: Session) -> list[int]:
    """Create demo orders in different states for the demo customer, using the real domain rules."""
    from app.domain import orders as svc
    from app.domain.common import Actor

    customer = db.scalar(select(User).where(User.username == "customer"))
    chef = db.scalar(select(User).where(User.username == "chef"))
    if customer is None or chef is None:
        raise SystemExit("Demo users are missing; run with SEED_DEMO_USERS=true in dev.")
    cust, kitchen = Actor(customer.id, Role.customer), Actor(chef.id, Role.chef)
    ids = []

    # 1) placed: waiting for the kitchen (customer can still change it)
    svc.add_item(db, cust, "Butter Chicken", 2)
    svc.add_item(db, cust, "Garlic Naan", 2)
    ids.append(svc.confirm_order(db, cust)["order"]["order_id"])

    # 2) preparing: kitchen has started (customer can no longer change it)
    svc.add_item(db, cust, "Chicken Biryani", 1)
    svc.add_item(db, cust, "Mango Lassi", 1)
    oid = svc.confirm_order(db, cust)["order"]["order_id"]
    svc.start_order(db, kitchen, oid)
    ids.append(oid)

    # 3) partially fulfilled: salmon ran out, customer must pick a substitute or accept a refund
    svc.add_item(db, cust, "Salmon Tikka", 1)
    svc.add_item(db, cust, "Palak Paneer", 1)
    svc.add_item(db, cust, "Plain Naan", 2)
    oid = svc.confirm_order(db, cust)["order"]["order_id"]
    svc.report_fulfilment(db, kitchen, oid, unavailable=[{"item": "Salmon Tikka", "reason": "ran out of salmon"}])
    ids.append(oid)
    return ids


def main() -> None:
    import argparse

    from app.db import create_all, session_scope

    ap = argparse.ArgumentParser(description="Seed the restaurant database.")
    ap.add_argument("--reset-inventory", action="store_true", help="restore seed stock levels")
    ap.add_argument("--with-orders", action="store_true", help="add sample orders in several states")
    args = ap.parse_args()

    create_all()
    with session_scope() as db:
        seed(db)
        if args.reset_inventory:
            reset_inventory(db)
        if args.with_orders:
            print("sample orders:", seed_sample_orders(db))
        for item in db.scalars(select(MenuItem).order_by(MenuItem.stock)):
            flag = "SOLD OUT" if item.stock == 0 else ("low" if item.stock <= 5 else "")
            print(f"{item.name:<18} stock={item.stock:<3} {flag}")


if __name__ == "__main__":
    main()
