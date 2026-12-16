# Restaurant AI — MVP Plan

AI-powered food ordering: customers order in natural language; chefs and front-desk staff use the same assistant (with different powers) plus simple screens.

## 1. Architecture

```
React chat UI (Vite)  ──HTTP/JSON──▶  FastAPI
                                       │
   auth (username/password) ──────────┤ JWT (role claim) ─▶ RBAC dependency
                                       │
                                  ChatService
                     input guardrail (injection) ──▶ block
                                       │
                         Google ADK Runner (+ GuardrailPlugin)
                                       │
                 Orchestrator (BuiltInPlanner = PLANNER)
                    │ calls sub-agents as tools (AgentTool) = EXECUTORS
     ┌──────────────┼───────────────┬────────────────┐
  menu_agent    order_agent    kitchen_agent    inventory_agent
     │              │               │                 │
     └──────── function tools ──▶ domain services (pure Python, SQLite) ◀── REST screens
```

* **Planner / executor**: the orchestrator uses ADK's `BuiltInPlanner` (Gemini's native thinking). It plans in its thinking step, calls executor agents step by step, re-plans when a result changes the situation (for example an item is out of stock), then gives the final answer. (`PlanReActPlanner` is still selectable with `PLANNER=plan_react`, but on Gemini 3.5 it makes the model write tool calls as text instead of calling them.) Sub-agents are wrapped as `AgentTool`, so the orchestrator stays in control and replies to the user.
* **Agents never touch the database directly.** Their tools call domain services that enforce business rules (order state machine, stock reservations, ownership). The LLM cannot break an invariant even when it misbehaves.
* **Least privilege per role**: one agent tree is built per role (customer, chef, front desk), with only the tools that role may use. A plugin re-checks every tool call against the policy table, and domain services check ownership. That gives three layers.

## 2. Non-functional requirements

| Requirement | MVP implementation |
|---|---|
| Authentication | Username/password (argon2 hashes). The backend issues its own short-lived JWT (HS256). Google Sign-In is deferred (see next steps). |
| Authorization | Roles `customer`, `chef`, `frontdesk`. `require_roles()` FastAPI dependency on REST endpoints; tool policy table enforced per agent tree and in the ADK plugin; ownership checks in domain. Self-registration only creates customers. |
| Prompt sanitization | Every user prompt, every agent-to-agent request, and every tool output is passed through: Unicode normalization, removal of control and zero-width characters, a length cap, and a prompt-injection detector (block for user input; neutralize for tool output). DLP is deferred for the MVP. |
| Structured logging | `structlog` JSON to stdout with `request_id`, `user_id`, `role`, `session_id`, `agent`, `tool`, `latency_ms`. |
| Splunk | Optional HEC log handler (batched, background thread) when `SPLUNK_HEC_URL` and `SPLUNK_HEC_TOKEN` are set. Otherwise the stdout JSON is ready for a Splunk forwarder. |
| AI observability (Arize) | OpenTelemetry + OpenInference ADK instrumentation exported to Arize when `ARIZE_SPACE_ID` and `ARIZE_API_KEY` are set. Traces cover agents, LLM calls and tools. |
| Rate limiting | In-memory per-user limit on `/api/chat` (protects LLM spend). |
| Evals | Golden dataset (JSONL), a runner that exercises the real agent stack, deterministic assertions, and an LLM judge with a written rubric. A certification gate requires a pass rate at or above the threshold and **all critical cases passing**. |

## 3. Functional design

### Order lifecycle (domain state machine)

```
DRAFT ──confirm──▶ PLACED ──kitchen start──▶ PREPARING ──all lines done──▶ READY ──handover──▶ COMPLETED
  │                  │ (customer may still change)     │
  └──cancel──▶ CANCELLED ◀──cancel (front desk)─────────┤
                                                       └─some lines unavailable──▶ PARTIALLY_FULFILLED
                                                             │ substitute ──▶ PREPARING (new line)
                                                             └ accept refund ──▶ READY (refund_due set)
```

* Stock is **reserved on confirm**, adjusted on change and released on cancel.
* Order changes are allowed in DRAFT and PLACED. Once the kitchen starts, the customer is told that changes need the front desk.
* **Partial fulfilment**: the chef reports unavailable lines (by chat or with a button). Those lines become `unavailable`, a refund is computed, and the customer is notified. The next chat turn surfaces the update and the menu agent offers in-stock alternatives.
* **Alternatives**: when an item is out of stock when ordering, or after a partial fulfilment, the menu agent ranks substitutes by the same category, overlapping dietary tags, allergen safety and a similar price.
* The order agent always summarizes and asks for explicit confirmation before placing an order.

### Agents (prompts and skills live in `backend/app/agents/prompts.yaml` for review)

| Agent | Role | Tools |
|---|---|---|
| orchestrator | Plans, routes, composes the reply | menu_agent, order_agent, inventory_agent, kitchen_agent (per role) |
| menu_agent | Search, recommend, alternatives, allergens | search_menu, get_item_details, recommend_items, suggest_alternatives |
| order_agent | Cart, changes, confirm, cancel, substitutions | view_current_order, set_item_quantity (idempotent: sets the total), get_order, confirm_order, cancel_order, list_my_orders, substitute_item, accept_partial_order (+ front desk: list_active_orders, complete_order) |
| kitchen_agent | Queue, start, fulfil, partial fulfilment | kitchen_queue, start_order, report_fulfilment, mark_item_out_of_stock |
| inventory_agent | Stock levels | check_availability, low_stock_report, restock_item (chef) |

## 4. Tech choices (minimal)

* Backend: Python 3.12, FastAPI, Google ADK 2.x, SQLAlchemy 2 + SQLite, PyJWT, argon2-cffi, structlog, httpx. Optional: arize-otel, openinference-instrumentation-google-adk.
* ADK sessions (chat context): `InMemorySessionService`. Context is lost on restart, which is fine for the MVP. Orders, users and menu stay in SQLite.
* Frontend: React + TypeScript + Vite, no UI kit, plain CSS.
* Tests: pytest, using a **scripted fake LLM**, so agent wiring, RBAC and guardrails are tested without a Gemini key.

## 5. Task list

1. Scaffold the repo: `backend/` (uv project), `frontend/` (Vite), `.env.example`, `.gitignore`, README.
2. Config (`pydantic-settings`, `.env`), structured logging, request-ID middleware, Splunk HEC handler, Arize tracing bootstrap.
3. Database models: users, menu_items (stock), orders, order_lines, order_events; seed menu and demo staff accounts.
4. Auth: password hashing, JWT, register/login endpoints, `current_user`, `require_roles`.
5. Domain services: menu search and alternatives, inventory, order state machine (changes, confirm, cancel, substitute, partial), kitchen fulfilment and refunds.
6. Guardrails: sanitizer (normalize, length cap), injection detector.
7. ADK layer: `prompts.yaml` (skills and instructions), tool modules, RBAC tool policy, per-role agent factory with ADK planner, `GuardrailPlugin`, ChatService (input guard → run → trace → order snapshot), notification of pending order updates.
8. REST API: auth, chat, menu, orders (mine/all), kitchen actions, inventory, order audit (judge), health.
9. Judge LLM: rubric.yaml, two-step judge (fact extraction, then rubric grading with evidence), deterministic fact-vs-order check.
10. Golden dataset (~18 cases: ordering, changes, partial fulfilment, alternatives, RBAC, injection, allergens) and eval runner with a certification report.
11. Frontend: a simple chat UI: login/register (username/password), chat with an agent-trace line under each reply, and a side panel of orders (customer: own orders; chef: start / ready / partial buttons; front desk: complete / cancel / audit). Launch it with the backend.
12. Tests (auth, RBAC, domain, guardrails, agent wiring with the scripted LLM, API), then run them, build the frontend, and smoke-test the server.

## 6. Out of scope for the MVP (next steps)

Google Sign-In; DLP (Google Sensitive Data Protection); payments; Postgres and Alembic migrations; Redis-backed rate limiting; httpOnly-cookie refresh tokens; streaming responses (SSE); an ML-based injection classifier (for example Model Armor) in place of heuristics; multi-restaurant tenancy.
