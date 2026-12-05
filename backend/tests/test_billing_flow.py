"""End-to-end billing flow with fake Stripe/GitHub/model (no network, in-memory Mongo)."""
import asyncio
import types

import pytest
from fastapi import APIRouter, HTTPException

import stripe_payments as sp
import verify
from verify import build_verify_router, ReviewIn, BillIn

PRICE = "price_review_test"
LINES = ["diff --git a/app.py b/app.py", "+eval(user_input)"]


class FakeStripe:
    """Records meter events; returns objects shaped like Stripe's."""
    class StripeError(Exception): pass
    class IdempotencyError(StripeError): pass
    class InvalidRequestError(StripeError): pass

    def __init__(self, customer="cus_org1", sub_status="active"):
        self.meter_events, self.customers = [], []
        self.customer, self.sub_status = customer, sub_status
        outer = self
        price = {"id": PRICE, "currency": "usd", "unit_amount": 500, "recurring": {"usage_type": "metered", "meter": "mtr_1"}}
        def sub_retrieve(sid, api_key=None):
            return Obj(id=sid, customer=outer.customer, status=outer.sub_status, items={"data": [Obj(price=Obj({**price, "recurring": Obj(price["recurring"])}))]})
        self.Subscription = types.SimpleNamespace(retrieve=sub_retrieve)
        self.Price = types.SimpleNamespace(retrieve=lambda pid, api_key=None: Obj(recurring=Obj(meter="mtr_1")))
        meter = Obj(event_name="verified_review", status="active", default_aggregation=Obj(formula="sum"),
                    customer_mapping=Obj(event_payload_key="stripe_customer_id"), value_settings=Obj(event_payload_key="value"))
        def meter_create(**kw):
            outer.meter_events.append(kw)
            return Obj(identifier=kw["identifier"])
        self.billing = types.SimpleNamespace(Meter=types.SimpleNamespace(retrieve=lambda *a, **k: meter),
                                             MeterEvent=types.SimpleNamespace(create=meter_create))
        def cust_create(**kw):
            outer.customers.append(kw)
            return Obj(id=f"cus_new{len(outer.customers)}")
        self.Customer = types.SimpleNamespace(create=cust_create)


class Obj(dict):
    def __getattr__(self, k):
        try: return self[k]
        except KeyError: raise AttributeError(k)


class _Resp:
    def __init__(self, status, j=None, text=""): self.status_code, self._j, self.text = status, j, text
    def json(self): return self._j


def github(private=False, status=200):
    class GH:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, headers=None):
            GH.auth.append("Authorization" in (headers or {}))
            if status != 200: return _Resp(status)
            if headers and headers.get("Accept", "").endswith("diff"): return _Resp(200, text="\n".join(LINES))
            return _Resp(200, {"head": {"sha": "h" * 40}, "base": {"sha": "b" * 40, "repo": {"private": private}}})
    GH.auth = []
    return GH


class LLM:
    enabled = True
    def __init__(self, result): self.result = result
    async def json(self, *a, **k): return self.result, {"model": "nemotron-test", "finish_reason": "stop"}


class RT:
    def __init__(self, result): self.llm = LLM(result)
    async def _policies(self, org): return []


@pytest.fixture
def env(monkeypatch):
    from mongomock_motor import AsyncMongoMockClient
    for k, v in {"VERIFY_RECEIPT_SECRET": "x" * 32, "VERIFY_ALLOWED_REPOSITORIES": "acme/private", "VERIFY_ENABLE_BILLING": "1",
                 "MONGO_URL": "mongodb://test", "STRIPE_REVIEW_PRICE_ID": PRICE, "VERIFY_STRIPE_METER_EVENT": "verified_review",
                 "STRIPE_SECRET_KEY": "sk_test_x", "GITHUB_TOKEN": "ghp_servertoken"}.items():
        monkeypatch.setenv(k, v)
    for k in ("VERIFY_ALLOW_LOCAL_DEMO", "VERIFY_BILLING_ORG_ID", "VERIFY_STRIPE_CUSTOMER_ID", "VERIFY_STRIPE_SUBSCRIPTION_ID"):
        monkeypatch.delenv(k, raising=False)
    fake = FakeStripe()
    monkeypatch.setattr(verify, "stripe_client", lambda: (fake, "sk_test_x"))
    monkeypatch.setattr(sp, "stripe_client", lambda: (fake, "sk_test_x"))
    db = AsyncMongoMockClient()["t"]
    return types.SimpleNamespace(db=db, stripe=fake, mp=monkeypatch)


def endpoints(env, result=None, gh=None):
    env.mp.setattr(verify.httpx, "AsyncClient", gh or github())
    router = build_verify_router(env.db, RT(result if result is not None else {"completed": True, "findings": []}), lambda role: (lambda: None))
    return {r.path.split("/")[-1]: r.endpoint for r in router.routes}


async def subscribe(db, org="org1", customer="cus_org1", sub="sub_org1"):
    await db.billing_accounts.insert_one({"org_id": org, "stripe_customer_id": customer, "stripe_subscription_id": sub, "subscription_status": "active"})


def run(coro): return asyncio.run(coro)


def test_allow_receipt_is_auto_metered_once(env):
    ep = endpoints(env)
    async def go():
        await subscribe(env.db)
        first = await ep["review"](ReviewIn(repository="acme/app", number=1), {"org_id": "org1"})
        again = await ep["review"](ReviewIn(repository="acme/app", number=1), {"org_id": "org1"})
        return first, again
    first, again = run(go())
    assert first["decision"] == "ALLOW" and first["billing"]["status"] == "metered"
    assert first["authorized_amount"] == 500 and first["signature_valid"] is True and first["billing_status"] == "metered"
    assert again["billing"]["status"] == "metered"
    assert len(env.stripe.meter_events) == 1  # duplicate protection
    ev = env.stripe.meter_events[0]
    assert ev["payload"] == {"stripe_customer_id": "cus_org1", "value": "1"} and ev["identifier"] == first["id"] == ev["idempotency_key"]


def test_block_never_billed(env):
    ep = endpoints(env, result={"completed": True, "findings": [{"line": 2, "evidence": "invented", "message": "m"}]})
    async def go():
        await subscribe(env.db)
        return await ep["review"](ReviewIn(repository="acme/app", number=2), {"org_id": "org1"})
    rec = run(go())
    assert rec["decision"] == "BLOCK" and rec["billing"]["status"] == "not_billable" and rec["authorized_amount"] == 0
    assert env.stripe.meter_events == []
    with pytest.raises(HTTPException) as e:
        run(ep["bill"](BillIn(receipt_id=rec["id"]), {"org_id": "org1"}))
    assert e.value.status_code == 403


def test_unsubscribed_org_cannot_review_when_legacy_binding_exists(env):
    env.mp.setenv("VERIFY_BILLING_ORG_ID", "legacy_org")
    ep = endpoints(env)
    with pytest.raises(HTTPException) as e:
        run(ep["review"](ReviewIn(repository="acme/app", number=1), {"org_id": "org2"}))
    assert e.value.status_code == 402


def test_unsubscribed_org_review_is_authorized_but_not_billed(env):
    ep = endpoints(env)
    rec = run(ep["review"](ReviewIn(repository="acme/app", number=3), {"org_id": "org2"}))
    assert rec["decision"] == "ALLOW" and rec["billing"]["status"] == "authorized" and env.stripe.meter_events == []


def test_tenant_isolation_and_signature(env):
    ep = endpoints(env)
    rec = run(ep["review"](ReviewIn(repository="acme/app", number=4), {"org_id": "org1"}))  # not subscribed yet: authorized only
    assert rec["billing"]["status"] == "authorized"
    run(subscribe(env.db, "org1"))
    run(subscribe(env.db, "org2", "cus_org2", "sub_org2"))
    with pytest.raises(HTTPException) as e:  # another org cannot bill org1's receipt
        run(ep["bill"](BillIn(receipt_id=rec["id"]), {"org_id": "org2"}))
    assert e.value.status_code == 403
    run(env.db.verify_receipts.update_one({"_id": rec["id"]}, {"$set": {"findings": [{"tampered": True}]}}))
    with pytest.raises(HTTPException) as e:  # tampered receipt
        run(ep["bill"](BillIn(receipt_id=rec["id"]), {"org_id": "org1"}))
    assert e.value.detail == "Receipt integrity failed."
    assert env.stripe.meter_events == []


def test_inactive_subscription_blocks_metering_and_syncs_status(env):
    env.stripe.sub_status = "past_due"
    ep = endpoints(env)
    async def go():
        await subscribe(env.db)
        rec = await ep["review"](ReviewIn(repository="acme/app", number=5), {"org_id": "org1"})
        return rec, await env.db.billing_accounts.find_one({"org_id": "org1"})
    rec, acct = run(go())
    assert rec["billing"]["status"] == "ready" and rec["billing"]["http_status"] == 403
    assert acct["subscription_status"] == "past_due" and env.stripe.meter_events == []


def test_private_repo_requires_allowlist(env):
    gh = github(private=True)
    ep = endpoints(env, gh=gh)
    with pytest.raises(HTTPException) as e:
        run(ep["review"](ReviewIn(repository="someone/private", number=1), {"org_id": "org1"}))
    assert e.value.status_code == 403 and gh.auth and not any(gh.auth)  # server token never sent
    gh2 = github(private=True)
    ep = endpoints(env, gh=gh2)
    rec = run(ep["review"](ReviewIn(repository="acme/private", number=1), {"org_id": "org1"}))
    assert rec["decision"] == "ALLOW" and all(gh2.auth)


def test_ensure_customer_is_per_org_and_reused(env):
    async def go():
        a = await sp.ensure_customer(env.db, env.stripe, "sk_test_x", "org1")
        b = await sp.ensure_customer(env.db, env.stripe, "sk_test_x", "org1")
        c = await sp.ensure_customer(env.db, env.stripe, "sk_test_x", "org2")
        return a, b, c
    a, b, c = run(go())
    assert a == b != c and len(env.stripe.customers) == 2
    assert env.stripe.customers[0]["metadata"]["org_id"] == "org1"


def test_activation_persists_billing_account(env):
    rec = {"org_id": "org1", "session_id": "cs_1", "checkout_ref": "r"}
    async def go():
        await env.db.payment_transactions.insert_one({**rec, "provider": "stripe"})
        await sp.apply_reconciliation(env.db, rec, {"payment_status": "active", "activation": "metered_subscription",
                                                    "stripe_customer_id": "cus_9", "stripe_subscription_id": "sub_9"})
        return await sp.resolve_billing_binding(env.db, "org1"), await sp.resolve_billing_binding(env.db, "org2")
    mine, other = run(go())
    assert mine == {"customer": "cus_9", "subscription": "sub_9", "source": "account"} and other is None


def test_checkout_customer_mismatch_rejected(env):
    from test_stripe_metered import _session, _sub, _fake_stripe
    record = {"checkout_ref": "ref_abc", "package_id": "verified_reviews", "org_id": "org_1", "session_id": "cs_test_1", "stripe_customer_id": "cus_other"}
    u = run(sp.reconcile_session(_fake_stripe(_sub()), "k", _session(), record))
    assert u["payment_status"] == "initiated"


def test_outcome_status_lifecycle():
    inv = [{"status": "paid", "usage_period_start": 100, "usage_period_end": 200},
           {"status": "open", "usage_period_start": 200, "usage_period_end": 300}]
    allow = {"decision": "ALLOW", "units": 1}
    assert sp.outcome_status({"decision": "BLOCK", "billing_status": "not_billable"}, inv) == "not_billable"
    assert sp.outcome_status({**allow, "billing_status": "ready"}, inv) == "authorized"
    assert sp.outcome_status({**allow, "billing_status": "pending"}, inv) == "pending"
    assert sp.outcome_status({**allow, "billing_status": "metered", "metered_at": 150}, inv) == "paid"
    assert sp.outcome_status({**allow, "billing_status": "metered", "metered_at": 250}, inv) == "invoiced"
    assert sp.outcome_status({**allow, "billing_status": "metered", "metered_at": 350}, inv) == "metered"


def test_invoice_doc_handles_new_api_shape():
    inv = {"id": "in_1", "number": "A-1", "status": "open", "created": 1, "currency": "usd", "total": 1000,
           "hosted_invoice_url": "https://invoice.stripe.com/i/x", "invoice_pdf": "https://pay.stripe.com/pdf",
           "customer": "cus_1", "parent": {"subscription_details": {"subscription": "sub_1"}},
           "lines": {"data": [{"period": {"start": 10, "end": 20}}]}}
    d = sp.invoice_doc(inv, "org1")
    assert d["subscription"] == "sub_1" and (d["usage_period_start"], d["usage_period_end"]) == (10, 20) and d["org_id"] == "org1"
