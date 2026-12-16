# Restaurant AI — natural-language food ordering (MVP)

Customers order in plain English. Chefs and front-desk staff use the same assistant with different permissions, plus simple screens.
Architecture, design decisions and the task list are in [PLAN.md](PLAN.md).

## Run it

```bash
cp .env.example .env            # then set GOOGLE_API_KEY
# backend (http://localhost:8000, API docs at /docs)
cd backend && uv sync && uv run uvicorn app.main:app --reload --reload-dir app
# frontend (http://localhost:5173)
cd frontend && npm install && npm run dev
```

Demo accounts (dev only): `customer`, `chef`, `frontdesk`, password `Demo@12345`. New sign-ups are always customers.

### Test data

```bash
cd backend
uv run python -m app.seed --with-orders      # sample orders: placed, preparing, partially fulfilled
uv run python -m app.seed --reset-inventory  # put stock back to seed levels
rm data/restaurant.db                        # start from scratch (re-seeded on next start)
```

The seed stock is deliberately mixed: Fish Curry is sold out; Salmon Tikka, Lamb Rogan Josh and Mango Sorbet are low. That way alternatives and partial fulfilment can be tried straight away.

## Try these

| As | Say |
|---|---|
| customer | "Something vegetarian and spicy?" · "I'm allergic to nuts, which mains are safe?" |
| customer | "2 butter chicken and a garlic naan" → "yes, place it" → "make it 3 naan" |
| customer | "One fish curry please" (sold out → alternatives) |
| chef | "Show the queue" · "Start order 5" · "Order 5: out of lamb, rest is done" (or tick items and press **Partial**) |
| customer | "Any update on my order?" → "swap it for paneer tikka" or "I'll take the refund" |
| frontdesk | "Show active orders" · **Hand over** · **Audit** (the judge checks the order against the chat) |

## Where things are

| Path | What |
|---|---|
| `backend/app/agents/prompts.yaml` | **All agent prompts and skills, in one file for review** |
| `backend/app/agents/factory.py` | Orchestrator (ADK BuiltInPlanner) + executor agents as `AgentTool`s, one tree per role |
| `backend/app/agents/policy.py` | RBAC: which role may call which tool |
| `backend/app/agents/plugin.py` | ADK plugin: sanitizes agent-to-agent messages and tool outputs, enforces RBAC, logs tools/LLM calls |
| `backend/app/agents/chat.py` | Chat turn: rate limit → input guardrail → runner → trace → order snapshot. Chat context is in memory |
| `backend/app/domain/` | Business rules: order state machine, stock reservation, partial fulfilment, substitutions, refunds |
| `backend/app/guardrails/` | Normalization, length cap, prompt-injection detection |
| `backend/app/observability/` | structlog JSON logs, Splunk HEC handler, Arize/OpenInference tracing |
| `backend/app/judge/` | `rubric.yaml` + judge: extract facts from the user's words → deterministic check against the order → rubric grading |
| `backend/evals/` | `golden_dataset.jsonl` (20 cases) + `run_evals.py` (certification report in `evals/reports/`) |
| `frontend/src/App.tsx` | Chat UI, orders panel, kitchen and front-desk buttons, stock table |

## Tests and evals

```bash
cd backend
uv run pytest -q                              # offline: domain, guardrails, RBAC, API, agent wiring (scripted fake LLM)
uv run python -m evals.run_evals              # golden dataset on real Gemini, deterministic checks
uv run python -m evals.run_evals --judge      # + judge LLM with the rubric
uv run python -m evals.run_evals --case order_simple --judge
```

Certification passes when the pass rate is ≥ 90% (`--threshold`) **and** every critical case passes.

## Security model, briefly

* Identity comes from the JWT and is set server-side in agent state. The model can't choose who it acts for.
* Three authorization layers: per-role agent trees (tools a role can't use don't exist for it); the plugin re-checks each tool call; domain services check ownership.
* An order is placed only if the customer saw that exact order at the end of a previous turn, so a model can't add items and confirm in one step.
* User input that looks like injection is blocked before any LLM call. Tool outputs (e.g. menu text from the DB) are defanged before the model reads them.

## Not in the MVP

Google sign-in, DLP, payments, Postgres/migrations, persistent chat memory, streaming replies. See PLAN.md §6.
