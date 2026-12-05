# AgentFlow Verify — Stripe migration (phase 1)

Original React/Tailwind UI and RuntimeOS are preserved. The active Dodo integration is removed. Historical PRD references are retained as history. Old Dodo-specific tests were removed; existing integration assertions were updated, not executed.

## Setup
Copy backend/.env.example to backend/.env and configure the existing database and runtime settings. Set STRIPE_SECRET_KEY to an organizer-provided sandbox sk_test_ key (live keys are refused). Set STRIPE_RETURN_ORIGIN to your actual frontend origin. In Stripe create a USD $5 recurring metered price with a sum meter for verified reviews and set STRIPE_REVIEW_PRICE_ID. Optional legacy Growth plans need their own recurring Stripe price IDs matching the existing UI. Install backend requirements and frontend dependencies following LOCAL_SETUP.md.

Forward Stripe events to /api/webhook/stripe using Stripe CLI or dashboard. Configure STRIPE_WEBHOOK_SECRET with the endpoint signing secret. Subscribe to checkout.session.completed, checkout.session.expired, invoice.paid and invoice.payment_failed. Visit /pricing and select Connect Stripe billing. Use a Stripe test card. The return page polls the locally recorded signed-webhook status. A zero-upfront metered subscription is active, not a paid invoice. Invoice events are stored separately.

## Remaining work / limitations
This phase implements subscription onboarding and webhook ingestion, not review execution, meter emission, credit notes, invoice reconciliation UI, tenant entitlements or signed outcome receipts. The $5 price is proposed; configure it correctly in Stripe. Existing public checkout is retained and must be hardened before production. No real Stripe request, frontend build or full backend test suite was run in this environment. Existing demo authentication is not production-ready. Never use real card data. Confirm event rules allow reuse of RuntimeOS.
