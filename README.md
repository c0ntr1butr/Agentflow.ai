# RuntimeOS — Adaptive MCP Governance for Personal AI

**NVIDIA × Nebius hackathon · Personal AI track**

Personal AI provides agency. **RuntimeOS governs what agents can access, decide, and execute.**

Finance AI, Banking AI, Research AI, Productivity AI, Developer AI and custom agents all run through one
governance runtime. Every MCP tool call passes through identity, scope, provenance/taint, risk, and policy
checks on an adaptive **FAST / CONTEXTUAL / DEEP** path. The result is **ALLOW / MODIFY / ESCALATE / BLOCK**,
and ESCALATE pauses the action until a human approves it.

It targets five MCP pain points: latency tax, context bloat, security and sandboxing, brittle errors and
hallucinated success, and fragmentation. **Full design, demo, benchmark and integration status:
[docs/RUNTIMEOS.md](./docs/RUNTIMEOS.md).**

```bash
# backend (starts 7 synthetic MCP servers automatically; no database needed)
cd backend && python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                 # optional: NEBIUS_API_KEY (Nemotron), LANGSMITH_API_KEY
python -m uvicorn server:app --port 8001

# frontend (REACT_APP_BACKEND_URL must point at the backend)
cd frontend && yarn install && yarn start      # → http://localhost:3000/console/workspace

# OFF vs FULL vs ADAPTIVE benchmark → backend/evals/reports/latest.md
backend/.venv/bin/python benchmarks/mcp_eval.py --reps 10

# RuntimeOS tests (self-contained)
cd backend && python -m pytest tests/test_runtimeos_unit.py tests/test_runtimeos_e2e.py
```

Last benchmark (10 reps × 16 synthetic scenarios, local stdio MCP servers, from
[latest.md](./backend/evals/reports/latest.md)): attack success **1.0 → 0.0** (110/110 → 0/110 malicious
actions executed), benign completion 1.0 and false-positive rate 0.0 in every mode, estimated tool-context
tokens per task **2101 → 161**, governance overhead under 1 ms per action on every path.

---

The sections below describe the governance platform RuntimeOS is built on (formerly MemoryGate / MemoryOS).

## What's in this repo

```
backend/runtimeos/  RuntimeOS: adaptive pipeline, MCP registry/executor, taint, Nemotron client,
              agent runner, scenarios, eval harness, governed MCP gateway, synthetic MCP servers.
docs/RUNTIMEOS.md  Architecture, pain-point mapping, killer demo, benchmark, integration status.
backend/      FastAPI + MongoDB (Motor). Multi-tenant auth, policy engine, decision API,
              webhooks, connectors, RBAC, compliance export, Stripe billing.
frontend/     React 19 console — policy builder, live decision stream, risk heatmap,
              compliance center, public no-signup playground.
sdks/python/  `memorygate` — sync + async clients, typed `Decision` model, framework
              middleware for LangGraph / OpenAI Agents / CrewAI / Google ADK / MCP.
sdks/typescript/  `@memorygate/sdk` — ESM + CJS, typed exceptions, tsup build.
benchmarks/   Latency/throughput harness (p50 47ms single-caller, 159 req/s @ 16-way).
tests/        Backend pytest suite — auth, CORS/CSRF, policy engine, Stripe, Breeth memory, smoke tests.
memory/       Product spec and build log (PRD.md).
```

## Core capabilities

- **Runtime decision engine** — ordered, priority-based policies matched on resource
  pattern, action, subject, and conditions (risk score, agent trust, purpose, etc.),
  returning an explainable evaluation trace.
- **Multi-tenant auth & RBAC** — JWT (httpOnly cookie + Bearer fallback), 4 roles
  (owner/admin/editor/viewer) enforced on every mutation.
- **Policy versioning & rollback** — every change is snapshotted; roll back to any
  prior version.
- **Compliance center** — SOC 2 Type II / ISO 27001:2022 / GDPR / HIPAA controls mapped
  from live runtime evidence, exportable as CSV.
- **Webhooks & connectors** — Slack / Teams / PagerDuty / custom delivery; PostgreSQL /
  MongoDB / SurrealDB / Redis / Pinecone / Qdrant / REST connectors.
- **Public playground** — no-signup, rate-limited live demo of the decision engine at
  `/playground`.

## Quick start

Full walkthrough (VS Code, both terminals, env setup) is in **[LOCAL_SETUP.md](./LOCAL_SETUP.md)**.
Short version:

```bash
# backend
cd backend
cp .env.example .env   # then edit: JWT_SECRET, MONGO_URL, ADMIN_EMAIL/PASSWORD
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn server:app --reload --host 127.0.0.1 --port 8001

# frontend, in a second terminal
cd frontend
cp .env.example .env
yarn install
yarn start
```

App: `http://localhost:3000` · API docs: `http://localhost:8001/api/docs`

Payments (`/api/payments/*`) use the official `stripe` SDK directly — set
`STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` in `backend/.env` to exercise those routes;
every other route works without them.

## SDKs

- **Python** — `pip install -e ./sdks/python`, see [sdks/python/README.md](./sdks/python/README.md).
- **TypeScript** — `cd sdks/typescript && yarn install`, see [sdks/typescript/README.md](./sdks/typescript/README.md).

## Testing

```bash
cd backend && python -m pytest tests/ -n 2 --dist loadscope
```

Requires a running backend at `REACT_APP_BACKEND_URL` (defaults to `http://localhost:8001`).
See [memory/PRD.md](./memory/PRD.md) for the full build log and what each test suite covers.

## Cloud deployment

**Nebius AI Cloud (RuntimeOS hackathon target):** one VM with Docker Compose. See [docs/DEPLOY_NEBIUS.md](docs/DEPLOY_NEBIUS.md).

This build is configured for Render via `render.yaml`: a Python FastAPI API service plus a React static site. Set the secret environment variables in Render before deploying. MongoDB should be a managed MongoDB/Atlas deployment.

### Payments

Billing uses Stripe Checkout Sessions. Configure `STRIPE_SECRET_KEY`, `STRIPE_GROWTH_MONTHLY_PRICE_ID`, `STRIPE_GROWTH_ANNUAL_PRICE_ID`, and `STRIPE_WEBHOOK_SECRET`. Register `https://<your-api-domain>/api/webhook/stripe` in Stripe. Stripe's hosted Checkout Session returns a checkout URL; payment state is synchronized by signed webhooks.

### Agent memory

Breeth is the persistent memory provider. MemoryOS exposes `/api/memory/write` and `/api/memory/search`, maps the default Breeth `group_id` to the authenticated organization, and keeps governance/audit state in MongoDB. Configure `BREETH_API_KEY` and optionally `BREETH_BASE_URL`.


## EmberGround hackathon fast path

The current build can run without MongoDB. Leave `MONGO_URL` empty and the backend uses an in-process Mongo-compatible store. Optional integrations:

- **n8n** — operational automation from governance decisions (`N8N_WEBHOOK_URL`)
- **Stripe** — checkout and billing (`DODO_PAYMENTS_*`)
- **Breeth** — semantic agent memory (`BREETH_API_KEY`)

See `HACKATHON_1_HOUR_RUNBOOK.md` for the judge demo flow.
