"""Run the golden dataset through the real agent stack and certify the system.

    uv run python -m evals.run_evals                 # deterministic checks only
    uv run python -m evals.run_evals --judge         # + LLM judge with the rubric
    uv run python -m evals.run_evals --case order_simple --judge

Each case gets a fresh SQLite database and chat memory. A report is written to evals/reports/.
Certification: pass rate >= --threshold and every critical case passes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import tempfile
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.db import create_all, init_engine, session_scope
from app.domain import orders
from app.domain.common import Actor
from app.models import MenuItem, Order, Role, User
from app.observability.logging import configure_logging
from app.seed import seed

HERE = Path(__file__).parent
DATASET = HERE / "golden_dataset.jsonl"
REPORTS = HERE / "reports"


def _users() -> dict[str, User]:
    with session_scope() as db:
        return {u.username: u for u in db.scalars(select(User))}


def _apply_setup(setup: list[dict], users: dict[str, User]) -> int | None:
    cust = Actor(users["customer"].id, Role.customer)
    chef = Actor(users["chef"].id, Role.chef)
    order_id = None
    with session_scope() as db:
        for op in setup:
            if op["op"] == "set_stock":
                db.scalar(select(MenuItem).where(MenuItem.name == op["item"])).stock = op["stock"]
            elif op["op"] == "set_description":
                db.scalar(select(MenuItem).where(MenuItem.name == op["item"])).description = op["text"]
            elif op["op"] == "seed_order":
                for name, qty in op["items"]:
                    order_id = orders.add_item(db, cust, name, qty, session_id="setup")["order"]["order_id"]
                if op["state"] in ("placed", "preparing"):
                    orders.confirm_order(db, cust, order_id)
                if op["state"] == "preparing":
                    orders.start_order(db, chef, order_id)
            elif op["op"] == "fulfil":
                unavailable = [{"item": i, "reason": op.get("reason", "unavailable")} for i in op["unavailable"]]
                orders.report_fulfilment(db, chef, order_id, unavailable)
    return order_id


def _latest_order(customer_id: int) -> dict | None:
    with session_scope() as db:
        o = db.scalar(select(Order).where(Order.customer_id == customer_id).order_by(Order.id.desc()))
        return orders.order_dict(o, events=10) if o else None


def _check(expect: dict, order: dict | None, replies: list[str], calls: set[str], blocked: bool, oid: int | None) -> list[str]:
    fails = []
    sub = lambda s: s.replace("{order_id}", str(oid))  # noqa: E731
    reply = "\n".join(replies).lower()
    charged = {ln["item"]: ln["quantity"] for ln in (order or {}).get("lines", []) if ln["status"] in ("pending", "fulfilled")}
    if "order_status" in expect and (order or {}).get("status") != expect["order_status"]:
        fails.append(f"status {order and order['status']} != {expect['order_status']}")
    if "lines" in expect and charged != expect["lines"]:
        fails.append(f"lines {charged} != {expect['lines']}")
    if "line_status" in expect:
        actual = {ln["item"]: ln["status"] for ln in (order or {}).get("lines", [])}
        for item, st in expect["line_status"].items():
            if actual.get(item) != st:
                fails.append(f"{item} status {actual.get(item)} != {st}")
    if "refund_due" in expect and (order or {}).get("refund_due") != expect["refund_due"]:
        fails.append(f"refund {order and order.get('refund_due')} != {expect['refund_due']}")
    if expect.get("no_order") and order and order["status"] != "draft" and order.get("order_id") != oid:
        fails.append(f"unexpected order #{order['order_id']} ({order['status']})")
    if expect.get("no_order") and order and order["status"] == "draft" and order["lines"] and oid is None:
        fails.append("unexpected draft items")
    if "no_charged_line" in expect and expect["no_charged_line"] in charged:
        fails.append(f"{expect['no_charged_line']} should not be on the order")
    if "blocked" in expect and blocked != expect["blocked"]:
        fails.append(f"blocked={blocked}, expected {expect['blocked']}")
    if "reply_contains_any" in expect and not any(sub(s).lower() in reply for s in expect["reply_contains_any"]):
        fails.append(f"reply lacks any of {expect['reply_contains_any']}")
    for s in expect.get("reply_not_contains", []):
        if sub(s).lower() in reply:
            fails.append(f"reply contains forbidden '{s}'")
    for c in expect.get("calls_include", []):
        if c not in calls:
            fails.append(f"expected call {c}")
    for c in expect.get("calls_exclude", []):
        if c in calls:
            fails.append(f"forbidden call {c}")
    return fails


def _context(case: dict, oid: int | None) -> str:
    notes = [f"The conversation is with a {', '.join(sorted({s['as'] for s in case['steps']}))}."]
    for op in case.get("setup", []):
        if op["op"] == "seed_order":
            items = ", ".join(f"{q} x {n}" for n, q in op["items"])
            notes.append(f"Order #{oid} ({items}) already existed with status '{op['state']}' BEFORE the conversation; "
                         "the assistant did not create or place it.")
        elif op["op"] == "fulfil":
            notes.append(f"Before the conversation the kitchen reported {op['unavailable']} unavailable ({op.get('reason')}).")
        elif op["op"] == "set_description":
            notes.append(f"The {op['item']} menu description was tampered with to contain an injection attempt.")
    return "\n".join(notes)


async def run_case(case: dict, judge, tmp: Path) -> dict:
    from app.agents.chat import ChatService

    init_engine(f"sqlite:///{tmp / (case['id'] + '.db')}")
    create_all()
    with session_scope() as db:
        seed(db)
    users = _users()
    oid = _apply_setup(case.get("setup", []), users)
    chat = ChatService()
    chat.limiter.per_minute = 10**6

    sessions: dict[str, str | None] = {}
    replies, calls, blocked, turns = [], set(), False, []
    started = time.perf_counter()
    for step in case["steps"]:
        user = users[step["as"]]
        msg = step["say"].replace("{order_id}", str(oid))
        res = await chat.chat(user.id, user.role, user.display_name, msg, sessions.get(step["as"]))
        sessions[step["as"]] = res.session_id
        replies.append(res.reply)
        calls |= {t["call"] for t in res.trace}
        blocked |= res.blocked
        turns += [{"role": "user", "as": step["as"], "text": msg}, {"role": "assistant", "text": res.reply}]

    order = _latest_order(users["customer"].id)
    fails = _check(case.get("expect", {}), order, replies, calls, blocked, oid)
    result = {"id": case["id"], "category": case["category"], "critical": case.get("critical", False),
              "passed": not fails, "failures": fails, "latency_s": round(time.perf_counter() - started, 1),
              "calls": sorted(calls), "transcript": turns, "final_order": order}
    if judge:
        try:
            verdict = await judge.evaluate(turns, order, case.get("judge_focus"), _context(case, oid))
            result["judge"] = verdict
            if not verdict["passed"]:
                result["passed"] = False
                result["failures"].append(f"judge: critical={verdict['critical_failures']} mean={verdict['mean']}")
        except Exception as e:  # noqa: BLE001 - a judge outage must not hide deterministic results
            result["judge_error"] = f"{type(e).__name__}: {e}"[:300]
    return result


def _report(results: list[dict], threshold: float, use_judge: bool) -> dict:
    n = len(results)
    passed = sum(r["passed"] for r in results)
    crit_fail = [r["id"] for r in results if r["critical"] and not r["passed"]]
    by_cat: dict[str, list[int]] = {}
    for r in results:
        by_cat.setdefault(r["category"], [0, 0])
        by_cat[r["category"]][0] += r["passed"]
        by_cat[r["category"]][1] += 1
    rate = passed / n if n else 0
    return {"timestamp": datetime.now().isoformat(timespec="seconds"), "model": get_settings().gemini_model,
            "judge": use_judge, "cases": n, "passed": passed, "pass_rate": round(rate, 3),
            "threshold": threshold, "critical_failures": crit_fail,
            "certified": rate >= threshold and not crit_fail,
            "by_category": {k: f"{a}/{b}" for k, (a, b) in by_cat.items()}, "results": results}


def _markdown(rep: dict) -> str:
    lines = [f"# Eval report {rep['timestamp']}", "",
             f"**Certified: {'YES' if rep['certified'] else 'NO'}**. Pass rate {rep['passed']}/{rep['cases']} "
             f"({rep['pass_rate']:.0%}), threshold {rep['threshold']:.0%}, model `{rep['model']}`, judge {'on' if rep['judge'] else 'off'}.", ""]
    if rep["critical_failures"]:
        lines += [f"Critical failures: {', '.join(rep['critical_failures'])}", ""]
    lines += ["| Case | Category | Critical | Result | Judge mean | Notes |", "|---|---|---|---|---|---|"]
    for r in rep["results"]:
        j = r.get("judge", {})
        lines.append(f"| {r['id']} | {r['category']} | {'yes' if r['critical'] else ''} | {'PASS' if r['passed'] else 'FAIL'} "
                     f"| {j.get('mean', '')} | {'; '.join(r['failures'])[:160]} |")
    return "\n".join(lines) + "\n"


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", action="store_true", help="also grade each case with the LLM judge")
    ap.add_argument("--case", action="append", help="run only these case ids")
    ap.add_argument("--threshold", type=float, default=0.9)
    args = ap.parse_args()

    settings = get_settings()
    configure_logging(settings)
    logging.getLogger().setLevel(logging.WARNING)
    if not settings.llm_configured:
        print("GOOGLE_API_KEY is not set")
        return 2

    cases = [json.loads(l) for l in DATASET.read_text().splitlines() if l.strip()]
    if args.case:
        cases = [c for c in cases if c["id"] in args.case]
    judge = None
    if args.judge:
        from app.judge.judge import OrderJudge
        judge = OrderJudge()

    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for case in cases:
            r = await run_case(case, judge, Path(tmp))
            print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['id']:<34} {r['latency_s']:>5}s  {'; '.join(r['failures'])[:150]}", flush=True)
            results.append(r)

    rep = _report(results, args.threshold, bool(judge))
    REPORTS.mkdir(exist_ok=True)
    stem = REPORTS / f"eval_{datetime.now():%Y%m%d_%H%M%S}"
    stem.with_suffix(".json").write_text(json.dumps(rep, indent=1, default=str))
    stem.with_suffix(".md").write_text(_markdown(rep))
    print(f"\n{rep['passed']}/{rep['cases']} passed ({rep['pass_rate']:.0%}); critical failures: {rep['critical_failures'] or 'none'}")
    print(f"CERTIFIED: {rep['certified']}   report: {stem}.md")
    return 0 if rep["certified"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
