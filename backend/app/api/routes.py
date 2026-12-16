"""REST API: chat, menu, orders, kitchen and inventory. Every route is role-guarded."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents.chat import RateLimited
from app.auth.deps import Principal, current_user, require_roles
from app.config import get_settings
from app.db import get_db
from app.domain import inventory, menu, orders
from app.domain.common import Actor
from app.models import Role

router = APIRouter(prefix="/api")
C, K, F = Role.customer, Role.chef, Role.frontdesk


def _actor(p: Principal) -> Actor:
    return Actor(p.user_id, p.role)


# ----------------------------------------------------------------- chat

class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)


@router.post("/chat", tags=["chat"])
async def chat(body: ChatIn, request: Request, p: Principal = Depends(current_user)) -> dict:
    if not get_settings().llm_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "GOOGLE_API_KEY is not configured")
    try:
        res = await request.app.state.chat.chat(p.user_id, p.role, p.display_name, body.message, body.session_id)
    except RateLimited:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many messages; please wait a moment.") from None
    return {"session_id": res.session_id, "reply": res.reply, "blocked": res.blocked, "trace": res.trace,
            "order": res.order, "guardrail": res.guardrail}


# ----------------------------------------------------------------- menu & inventory

@router.get("/menu", tags=["menu"])
def get_menu(db: Session = Depends(get_db), _: Principal = Depends(current_user)) -> list[dict]:
    return menu.search_menu(db, in_stock_only=False)


@router.get("/inventory", tags=["inventory"])
def get_inventory(db: Session = Depends(get_db), _: Principal = Depends(require_roles(K, F))) -> list[dict]:
    return inventory.stock_table(db)


class RestockIn(BaseModel):
    quantity: int = Field(ge=1, le=500)


@router.post("/inventory/{item_id}/restock", tags=["inventory"])
def restock(item_id: int, body: RestockIn, db: Session = Depends(get_db), p: Principal = Depends(require_roles(K))) -> dict:
    return inventory.restock(db, _actor(p), item_id, body.quantity)


# ----------------------------------------------------------------- orders

@router.get("/orders", tags=["orders"])
def list_orders(active_only: bool = False, db: Session = Depends(get_db), p: Principal = Depends(current_user)) -> list[dict]:
    if p.role == K:
        return orders.kitchen_queue(db)
    return orders.list_orders(db, _actor(p), active_only=active_only, limit=50)


@router.get("/orders/{order_id}", tags=["orders"])
def get_order(order_id: int, db: Session = Depends(get_db), p: Principal = Depends(current_user)) -> dict:
    return orders.order_dict(orders.get_order(db, _actor(p), order_id), events=20)


class CancelIn(BaseModel):
    reason: str = Field(default="", max_length=200)


@router.post("/orders/{order_id}/cancel", tags=["orders"])
def cancel(order_id: int, body: CancelIn, db: Session = Depends(get_db), p: Principal = Depends(require_roles(C, F))) -> dict:
    return orders.cancel_order(db, _actor(p), order_id, body.reason)


@router.post("/orders/{order_id}/complete", tags=["orders"])
def complete(order_id: int, db: Session = Depends(get_db), p: Principal = Depends(require_roles(F))) -> dict:
    return orders.complete_order(db, _actor(p), order_id)


# ----------------------------------------------------------------- kitchen

@router.post("/kitchen/orders/{order_id}/start", tags=["kitchen"])
def start(order_id: int, db: Session = Depends(get_db), p: Principal = Depends(require_roles(K))) -> dict:
    return orders.start_order(db, _actor(p), order_id)


class FulfilIn(BaseModel):
    unavailable_line_ids: list[int] = Field(default_factory=list)
    reason: str = Field(default="unavailable", max_length=200)


@router.post("/kitchen/orders/{order_id}/fulfil", tags=["kitchen"])
def fulfil(order_id: int, body: FulfilIn, db: Session = Depends(get_db), p: Principal = Depends(require_roles(K))) -> dict:
    unavailable = [{"line_id": lid, "reason": body.reason} for lid in body.unavailable_line_ids]
    return orders.report_fulfilment(db, _actor(p), order_id, unavailable)


# ----------------------------------------------------------------- judge (order audit)

@router.post("/orders/{order_id}/audit", tags=["judge"])
async def audit_order(order_id: int, request: Request, db: Session = Depends(get_db),
                      p: Principal = Depends(require_roles(F))) -> dict:
    """Front desk: have the judge LLM check that the order matches what the customer asked for in chat."""
    if not get_settings().llm_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "GOOGLE_API_KEY is not configured")
    order = orders.get_order(db, _actor(p), order_id)
    if not order.chat_session_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This order was not created through chat")
    transcript = await request.app.state.chat.transcript(order.customer_id, order.chat_session_id)
    if not transcript:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat history is no longer available (kept in memory only)")
    from app.judge.judge import OrderJudge

    return await OrderJudge().evaluate(transcript, orders.order_dict(order, events=10))
