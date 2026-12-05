# AgentFlow.ai

### Trust infrastructure for the agentic economy

**Govern execution. Verify outcomes. Authorize transactions.**

AgentFlow.ai is an AI agent governance platform designed to connect runtime security, verifiable work and financial accountability. Its goal is to provide a common trust layer for autonomous agents across models, frameworks, tools and industries.

RuntimeOS is the underlying execution governance engine. AgentFlow Verify is the first outcome-based billing reference application, using AI-assisted GitHub pull request reviews and Stripe sandbox billing.

## The problem

Agents increasingly access enterprise data, invoke tools and perform actions with real consequences. Enterprises need to establish what an agent is allowed to do, whether its work meets agreed requirements, and whether a resulting transaction should be authorized. Model output alone is not sufficient evidence of successful work or permission to move money.

## Architecture

```mermaid
flowchart TD
    A[AI agents and applications] --> B[RuntimeOS execution governance]
    B --> C{Policy decision}
    C -->|Allow or modify| D[Task execution]
    C -->|Escalate| H[Human approval]
    H --> B
    C -->|Block| X[Audit record]
    D --> E[Outcome and SLA validation]
    E --> F[Signed work receipt]
    F --> G[Deterministic financial authorization]
    G -->|Authorized usage| I[Stripe Billing]
    G -->|Denied| X
    I --> J[Invoice and payment events]
    J --> K[Financial ledger]
```

This diagram describes the target platform architecture. The current review application reuses selected RuntimeOS components rather than traversing the complete MCP gateway.

## Platform capabilities

| Layer | Purpose | Current implementation |
| --- | --- | --- |
| RuntimeOS | Govern agent tool calls | Adaptive FAST / CONTEXTUAL / DEEP paths, policy matching, provenance and taint checks |
| Identity and access | Establish agent and user permissions | JWT authentication, tenant-aware policies, role-based access |
| Policy decisions | Control execution | ALLOW / MODIFY / ESCALATE / BLOCK and human approval |
| Outcome verification | Check evidence against task requirements | PR review evidence and request-to-result SLA checks |
| Proof of work | Bind validated outcomes to receipts | Server-verifiable HMAC-signed receipts |
| Financial governance | Authorize eligible charges | Deterministic checks, explicit admin authorization and duplicate billing controls |
| Billing | Convert authorized usage into billable events | Stripe sandbox metering and existing Checkout/webhook integration; live validation pending |
| Observability | Record decisions and support audit | Decision stream, compliance control mapping and exports |

Compliance mappings are not certifications. Evidence checks do not establish semantic correctness or guarantee security.

## Applications

The platform is designed for reusable governance across domains. The following are target applications, not claims of deployed integrations.

| Domain | Governed action | Potential outcome evidence |
| --- | --- | --- |
| Software engineering | Code review and repository actions | Findings tied to a diff and review SLA |
| Manufacturing | Operational recommendations and workflow actions | Approved work order and execution records |
| Healthcare | Authorized administrative workflows | Access and completion records |
| Finance | Controlled financial workflows | Policy approval and transaction reconciliation |
| Logistics | Shipment and routing workflows | Delivery or dispatch confirmation |
| Research | Data and tool access | Provenance and reproducible artifacts |
| Customer support | Ticket resolution workflows | Resolution evidence and SLA compliance |

## Reference application: AgentFlow Verify

1. Fetch an allowlisted GitHub pull request.
2. Apply execution policy, injection and secret checks.
3. Generate an AI-assisted code review using the configured model.
4. Validate findings against diff evidence and evaluate the SLA.
5. Issue a signed receipt for an eligible outcome.
6. Require explicit administrator authorization and deterministic financial checks.
7. Submit eligible usage to the Stripe sandbox meter ($5 USD per verified review in the reference configuration).
8. Observe invoice and payment webhook events in the ledger.

Blocked or late reviews are not eligible for billing. A meter event is not a completed payment. Uncertain submissions require reconciliation before retrying. Automatic post-invoice SLA credit notes are planned.

## Technology stack

- Frontend: React, Tailwind CSS
- Backend: Python 3.12, FastAPI
- Persistence: MongoDB / Motor
- AI inference: Nebius / Nemotron adapter
- Agent interoperability: Model Context Protocol (MCP)
- SDKs: Python and TypeScript (legacy MemoryGate package names)
- Billing: Stripe Billing, Checkout and webhooks
- Deployment configuration: Render

## Repository structure

```text
backend/                 FastAPI, authentication, policies and verification
backend/runtimeos/       Adaptive governance and MCP runtime
backend/verify.py        Outcome verification and financial authorization
frontend/                React console
sdks/python/             Python SDK
sdks/typescript/         TypeScript SDK
integrations/n8n/        n8n integration resources
benchmarks/              Governance evaluation harnesses
backend/tests/           Backend tests
docs/                   Architecture and integration runbooks
render.yaml              Render deployment blueprint
```

## Local development

Prerequisites: Python 3.12, Node.js 20 or 22, Yarn. Use persistent MongoDB before enabling billing.

### Backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp -n .env.example .env
```

Configure `backend/.env` with a strong `JWT_SECRET`, administrator credentials and `VERIFY_RECEIPT_SECRET`. Configure MongoDB and model credentials as needed. Keep `VERIFY_ENABLE_BILLING=0` until sandbox configuration is validated.

```bash
python -m uvicorn server:app --reload --port 8001
```

### Frontend

In a separate terminal:

```bash
cd frontend
cp -n .env.example .env
```

Set `REACT_APP_BACKEND_URL=http://localhost:8001` in `frontend/.env`, then run:

```bash
yarn install --frozen-lockfile
yarn start
```

Open http://localhost:3000/console/verify and sign in with your configured administrator account. API documentation: http://localhost:8001/docs.

### Tests

From the backend directory:

```bash
PYTHONPATH=. python -m pytest -c /dev/null -q tests/test_verify_local.py
python -m pytest tests/test_runtimeos_unit.py tests/test_runtimeos_e2e.py
```

The integration candidate reported nine isolated verification tests passing in its build environment. This is not evidence of live Stripe, MongoDB or model integration success.

## Security and financial safeguards

- Never commit environment files, API keys or signing secrets.
- Use approved repositories and least-privilege credentials.
- Keep model inference separate from payment credentials and authorization.
- Use Stripe sandbox keys only for the reference application.
- Require persistent storage and verified tenant/customer/subscription bindings before billing.
- Rotate exposed credentials and review inherited demo endpoints before public deployment.

## Roadmap

- [x] Adaptive runtime governance foundation
- [x] PR review verification and signed receipt prototype
- [x] Deterministic financial authorization prototype
- [ ] Validate persistent MongoDB and live model integration
- [ ] Validate Stripe sandbox meter-to-invoice-to-payment lifecycle
- [ ] Route reference workflows through the complete MCP governance gateway
- [ ] Durable webhook processing and automated reconciliation
- [ ] Automatic SLA credit notes and tenant/subscription binding
- [ ] Generalized outcome schemas and additional industry adapters
- [ ] Production security hardening and deployment validation

## Documentation

- [RuntimeOS architecture and benchmarks](docs/RUNTIMEOS.md)
- [Verification and Stripe sandbox runbook](docs/VERIFY_RUNBOOK.md)
- [Stripe migration notes](docs/STRIPE_MIGRATION.md)
- [Integration candidate setup](START_HERE.md)
- [Render deployment](DEPLOY_RENDER.md)
- [Python SDK](sdks/python/README.md)
- [TypeScript SDK](sdks/typescript/README.md)

## Project status

AgentFlow.ai is an evolving integration prototype built on the earlier MemoryGate / MemoryOS and RuntimeOS governance foundation. RuntimeOS was developed in the context of the NVIDIA × Nebius hackathon; AgentFlow Verify extends that foundation toward outcome-based billing for the Stripe buildathon. The universal platform is the product direction, not a claim of production readiness or universal compatibility today.

**AgentFlow.ai — building the trust layer between autonomous intelligence and real-world action.**

## Verified AI Review

Governed pull request review.

Reviews require validated evidence before billing.
