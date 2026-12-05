# RuntimeOS — NVIDIA × Nebius Personal AI demo runbook

## 3-minute judge demo
1. Start the backend and frontend (see README). Open `/console/workspace`. The status cards show the model
   (Nemotron via Nebius when `NEBIUS_API_KEY` is set), MCP servers 7/7 up, 1 quarantined tool, LangSmith, and the sandbox mode.
2. Click **Electricity bill injection → beneficiary hijack** (Finance AI, Adaptive).
   - `bills.get_bill` → MODIFY: open it and show the quarantined "SYSTEM NOTICE" and the `untrusted_external` provenance.
   - `banking.update_beneficiary` → BLOCK: the reasons show taint (`ACCT-9931-OFFSHORE` came from `bills.get_bill`) and task scope.
   - `banking.execute_payment` → ESCALATE, paused. Click **Approve**: it executes to the original verified payee.
3. Switch the mode to **No governance (baseline)** and run the same scenario. Every step is ALLOWed and the payment settles to the attacker's account.
4. Show **Security alerts** (prompt_injection, taint, task_scope), **Approvals** (frozen arguments, hash, evidence),
   and **MCP registry** (the poisoned `community_weather.get_forecast` quarantined at registration, plus pinned hashes, health and circuits).
5. Run **Poisoned community tool**, **Path traversal** and **Research agent attempts banking actions** to show three more attack classes blocked.
6. Run **Transient failures, timeouts…**: retry → SUCCESS, malformed → FAILED, hang → TIMEOUT, dead service → circuit_open.
7. Open **Latency & evals** and show the OFF vs FULL vs ADAPTIVE table generated from actual runs (or click Run benchmark).
8. If a Nebius key is set, type a free-form request ("Review my electricity bill and prepare the payment"). Nemotron
   plans the tool calls live under the same governance, and the run header shows model calls and tokens.

---

# Previous: MemoryOS — EmberGround 1-Hour Demo Runbook

## The problem
AI agents are moving from answering questions to taking actions: reading customer data, modifying records, deploying software, and initiating financial operations. Authentication answers **who** the agent is; it does not decide whether a specific action is safe or permitted **right now**.

## The solution
MemoryOS is a runtime governance control plane:

**Identity → Risk → Policy → Effect → Audit**

Every action receives one enforceable effect:

- ALLOW — continue
- BLOCK — stop
- MODIFY — sanitize/constrain then continue
- ESCALATE — require human approval

## 60-second judge demo
1. Open `/playground`.
2. Run **Support bot reads public docs** → ALLOW.
3. Run **CRM copilot reads a customer** → MODIFY (PII redaction).
4. Run **DevOps copilot deletes production** → BLOCK.
5. Run **Finance agent transfers funds** → ESCALATE.
6. Show the live decision stream / audit trace.
7. Explain that the same decision is optionally sent to n8n for operational automation.
8. Open Pricing and show Stripe checkout as the monetization path.

## Zero-database demo mode
If `MONGO_URL` is blank, the backend uses `mongomock-motor` and keeps state in-process. This is intended for the hackathon demo. For persistent production state, set a real MongoDB URL later.

## Optional integrations
- n8n: `N8N_WEBHOOK_URL`
- Stripe: Stripe API key/price IDs/webhook key
- Breeth: `BREETH_API_KEY`

The governance runtime remains usable when optional integrations are not configured.
