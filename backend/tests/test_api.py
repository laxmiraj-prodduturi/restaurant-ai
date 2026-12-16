from fastapi.testclient import TestClient

from app.main import app

PW = "Demo@12345"


def login(c, user):
    r = c.post("/api/auth/login", json={"username": user, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_auth_and_rbac():
    with TestClient(app) as c:
        assert c.get("/api/orders").status_code == 401
        assert c.post("/api/auth/login", json={"username": "chef", "password": "nope"}).status_code == 401
        r = c.post("/api/auth/register", json={"username": "newbie", "password": "longpassword1", "display_name": "N"})
        assert r.status_code == 201 and r.json()["user"]["role"] == "customer"  # self-registration is always customer
        cust, chef, desk = login(c, "customer"), login(c, "chef"), login(c, "frontdesk")
        assert c.get("/api/inventory", headers=cust).status_code == 403
        assert c.get("/api/inventory", headers=chef).status_code == 200
        assert c.post("/api/kitchen/orders/1/start", headers=cust).status_code == 403
        assert c.post("/api/kitchen/orders/1/start", headers=desk).status_code == 403
        assert c.post("/api/inventory/1/restock", headers=desk, json={"quantity": 5}).status_code == 403
        assert c.get("/api/menu", headers=cust).status_code == 200
        assert c.get("/api/auth/me", headers={"Authorization": "Bearer forged"}).status_code == 401


def test_kitchen_flow_over_rest(users):
    from app.db import session_scope
    from app.domain import orders
    from app.domain.common import Actor
    from app.models import Role

    with session_scope() as db:
        cust = Actor(users["customer"].id, Role.customer)
        orders.add_item(db, cust, "Samosa", 2, session_id="s")
        oid = orders.confirm_order(db, cust)["order"]["order_id"]
    with TestClient(app) as c:
        chef = login(c, "chef")
        assert c.post(f"/api/kitchen/orders/{oid}/start", headers=chef).json()["order"]["status"] == "preparing"
        line = c.get(f"/api/orders/{oid}", headers=chef).json()["lines"][0]["line_id"]
        r = c.post(f"/api/kitchen/orders/{oid}/fulfil", headers=chef, json={"unavailable_line_ids": [line], "reason": "dropped"})
        assert r.json()["order"]["status"] == "partially_fulfilled"
        assert c.post(f"/api/kitchen/orders/{oid}/start", headers=chef).status_code == 409
