import pytest
from sqlalchemy import select

from app.db import session_scope
from app.domain import orders
from app.domain.common import Actor, Forbidden, InvalidState, NotFound, OutOfStock
from app.models import MenuItem, Role


def stock(name):
    with session_scope() as db:
        return db.scalar(select(MenuItem).where(MenuItem.name == name)).stock


@pytest.fixture
def actors(users):
    return (Actor(users["customer"].id, Role.customer), Actor(users["chef"].id, Role.chef),
            Actor(users["frontdesk"].id, Role.frontdesk))


def place(cust, items, session="s1"):
    with session_scope() as db:
        for name, qty in items:
            orders.add_item(db, cust, name, qty, session_id=session)
        return orders.confirm_order(db, cust)["order"]["order_id"]


def test_stock_reserved_on_confirm_and_released_on_cancel(actors):
    cust, _, _ = actors
    before = stock("Butter Chicken")
    with session_scope() as db:
        orders.add_item(db, cust, "butter chicken", 2, session_id="s1")
    assert stock("Butter Chicken") == before  # drafts don't reserve
    with session_scope() as db:
        oid = orders.confirm_order(db, cust)["order"]["order_id"]
    assert stock("Butter Chicken") == before - 2
    with session_scope() as db:
        orders.cancel_order(db, cust, oid)
    assert stock("Butter Chicken") == before


def test_confirm_requires_customer_saw_exact_draft(actors):
    cust, _, _ = actors
    with session_scope() as db:
        orders.add_item(db, cust, "Samosa", 1)
        shown = orders.draft_signature(db, cust.user_id)
    with pytest.raises(InvalidState), session_scope() as db:  # fresh chat: nothing shown
        orders.confirm_order(db, cust, shown_signature=None, require_shown=True)
    with session_scope() as db:  # changed after it was shown
        orders.add_item(db, cust, "Samosa", 1)
    with pytest.raises(InvalidState), session_scope() as db:
        orders.confirm_order(db, cust, shown_signature=shown, require_shown=True)
    with session_scope() as db:
        shown = orders.draft_signature(db, cust.user_id)
        assert orders.confirm_order(db, cust, shown_signature=shown, require_shown=True)["order"]["status"] == "placed"


def test_sold_out_item_rejected(actors):
    cust, _, _ = actors
    with pytest.raises(OutOfStock), session_scope() as db:
        orders.add_item(db, cust, "Fish Curry", 1)


def test_change_allowed_when_placed_not_when_preparing(actors):
    cust, chef, _ = actors
    oid = place(cust, [("Garlic Naan", 2)])
    with session_scope() as db:
        out = orders.update_quantity(db, cust, 3, item_ref="naan", order_id=oid)
    assert out["order"]["lines"][0]["quantity"] == 3
    with session_scope() as db:
        orders.start_order(db, chef, oid)
    with pytest.raises(InvalidState), session_scope() as db:
        orders.add_item(db, cust, "Samosa", 1, order_id=oid)


def test_partial_fulfilment_then_substitute(actors):
    cust, chef, _ = actors
    oid = place(cust, [("Salmon Tikka", 1), ("Plain Naan", 2)])
    with session_scope() as db:
        out = orders.report_fulfilment(db, chef, oid, [{"item": "salmon", "reason": "ran out"}])
    assert out["order"]["status"] == "partially_fulfilled"
    assert out["order"]["refund_due"] == "$16.50"
    with session_scope() as db:
        assert any("Partially fulfilled" in n for n in orders.pop_customer_notifications(db, cust.user_id))
    with session_scope() as db:
        out = orders.substitute_item(db, cust, oid, "Paneer Tikka", unavailable_item="Salmon Tikka")
    assert out["order"]["status"] == "preparing"
    assert "refund_due" not in out["order"]
    with session_scope() as db:
        assert orders.report_fulfilment(db, chef, oid)["order"]["status"] == "ready"


def test_partial_fulfilment_accept_refund_and_handover(actors):
    cust, chef, desk = actors
    oid = place(cust, [("Salmon Tikka", 1), ("Palak Paneer", 1)])
    with session_scope() as db:
        orders.report_fulfilment(db, chef, oid, [{"item": "Salmon Tikka", "reason": "ran out"}])
    with session_scope() as db:
        out = orders.accept_refund(db, cust, oid)
    assert out["order"]["status"] == "ready" and out["order"]["total"] == "$15.50"
    with session_scope() as db:
        assert orders.complete_order(db, desk, oid)["order"]["status"] == "completed"


def test_ownership_and_roles(actors, users):
    cust, chef, _ = actors
    oid = place(cust, [("Samosa", 1)])
    other = Actor(9999, Role.customer)
    with pytest.raises(NotFound), session_scope() as db:
        orders.get_order(db, other, oid)
    with pytest.raises(Forbidden), session_scope() as db:
        orders.start_order(db, cust, oid)
    with pytest.raises(Forbidden), session_scope() as db:
        orders.cancel_order(db, chef, oid)


def test_quantity_limits(actors):
    cust, _, _ = actors
    with pytest.raises(Exception), session_scope() as db:
        orders.add_item(db, cust, "Garlic Naan", 500)


def test_set_quantity_is_idempotent(actors):
    cust, _, _ = actors
    for _ in range(2):  # restating the order must not double it
        with session_scope() as db:
            orders.set_quantity(db, cust, "Butter Chicken", 2)
            out = orders.set_quantity(db, cust, "garlic naan", 1)
    assert {l["item"]: l["quantity"] for l in out["order"]["lines"]} == {"Butter Chicken": 2, "Garlic Naan": 1}
    with session_scope() as db:
        out = orders.set_quantity(db, cust, "garlic naan", 0)
    assert [l["item"] for l in out["order"]["lines"]] == ["Butter Chicken"]
