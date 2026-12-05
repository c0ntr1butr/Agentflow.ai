# AgentFlow Verify — sandbox integration candidate

Open this folder in VS Code. Use Python 3.12 and Node 22. Create a virtual environment in backend, activate it, and run `pip install -r requirements.txt`. Copy backend/.env.example to backend/.env. Set a strong ADMIN_PASSWORD and JWT_SECRET, a random VERIFY_RECEIPT_SECRET (32+ characters), and the model credentials and repository allowlist. Keep billing and local demo disabled. Start from backend: `python -m uvicorn server:app --reload --port 8001`. In a separate terminal in frontend, copy .env.example to .env, set REACT_APP_BACKEND_URL=http://localhost:8001, run `yarn install --frozen-lockfile` and `yarn start`. Sign in at /console/verify with the configured admin. Use persistent MongoDB before enabling billing. Do not use real customer data or live Stripe keys.

## Stripe sandbox
Follow docs/VERIFY_RUNBOOK.md. The configuration panel shows the organization ID. Set VERIFY_BILLING_ORG_ID to that ID, configure the actual customer, active metered subscription, $5 USD price, sum meter and signing secret. Restart after environment changes. Use Stripe CLI forwarding to /api/webhook/stripe locally. A metered event is not a payment. Wait for aggregation, generate the invoice via the subscription billing cycle/test clock, pay using a test card and verify the actual invoice.paid webhook. Never retry uncertain meter events blindly.

## GitHub webhook
Optional: configure a repository webhook with pull_request events, URL /api/verify/github/webhook, JSON payload and a random VERIFY_GITHUB_WEBHOOK_SECRET. Set the billing org and persistent MongoDB. The endpoint performs reviews synchronously; GitHub may time out, so use manual review for the live demo until a durable queue is implemented. Financial authorization remains an explicit admin action.

## Render
Push this source to a private branch after inspecting git status and excluding .env files. Create a Render Blueprint from render.yaml. Set all required environment variables, especially MongoDB, admin credentials, model and receipt secret. Adjust ALLOWED_ORIGINS, STRIPE_RETURN_ORIGIN and REACT_APP_BACKEND_URL to the actual service URLs. Keep billing disabled until sandbox binding is verified. Do not publicly expose the inherited demo endpoints without further security review.

## Verification
Run from backend: `PYTHONPATH=. python -m pytest -c /dev/null -q tests/test_verify_local.py` (PowerShell: `$env:PYTHONPATH='.'` first). Nine isolated tests passed in the build environment; backend Python compilation passed. Dependency installation was unavailable, so server startup, frontend build, actual MongoDB, GitHub, LLM and Stripe integration are not verified. Full MCP routing, automatic SLA credit notes, automatic tenant/subscription binding, durable webhook processing and reconciliation are still missing. This is not production-ready. Existing dependencies and legacy features are retained and may need compatibility fixes on installation.
