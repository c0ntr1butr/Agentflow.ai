"""Payments & Finance governance tests with a fake Stripe (no network, in-memory Mongo).

These verify our deterministic authorization and reconciliation logic. They do
not prove the live Stripe integration; see scripts/stripe_sandbox_smoke.py.
"""
import asyncio
import time
import types

import pytest
from fastapi import HTTPException

import finance
import stripe_payments as sp
from finance import (DecisionIn, PaymentIn, PolicyIn, PreAuthIn, build_finance_router, evaluate_payment,
                     merchant_verification, platform_fee, reconcile_payment)


class Obj(dict):
    def __getattr__(self, k):
        try: return self[k]
        except KeyError: raise AttributeError(k)


def ns(**kw): return types.SimpleNamespace(**kw)


def account(acct="acct_1", org="org1", mid=None, **over):
    a = Obj(id=acct, details_submitted=True, charges_enabled=True, payouts_enabled=True, country="US", default_currency="usd",
            capabilities=Obj(card_payments="active", transfers="active"), requirements=Obj(disabled_reason=None, currently_due=[]),
            metadata=Obj(org_id=org, merchant_id=mid))
    a.update(over)
    return a


class FakeStripe:
    class StripeError(Exception): user_message = None
    class IdempotencyError(StripeError): pass
    class InvalidRequestError(StripeError): pass

    def __init__(self):
        self.accounts, self.sessions, self.created_sessions = {}, {}, []
        s = self
        def acct_create(**kw):
            a = account(f"acct_{len(s.accounts) + 1}", kw["metadata"]["org_id"], kw["metadata"]["merchant_id"])
            s.accounts[a.id] = a
            return a
        self.Account = ns(create=acct_create, retrieve=lambda aid, api_key=None: s.accounts[aid])
        self.AccountLink = ns(create=lambda **kw: Obj(url="https://connect.stripe.com/setup/e/test", expires_at=1))
        self.Customer = ns(create=lambda **kw: Obj(id="cus_" + kw["metadata"]["org_id"]))
        def sess_create(**kw):
            s.created_sessions.append(kw)
            sess = Obj(id=f"cs_{len(s.created_sessions)}", url="https://checkout.stripe.com/c/pay/test", expires_at=time.time() + 3600, **{"_kw": kw})
            s.sessions[sess.id] = sess
            return sess
        self.checkout = ns(Session=ns(create=sess_create, retrieve=lambda sid, api_key=None, expand=None: s.sessions[sid]))


@pytest.fixture
def env(monkeypatch):
    from mongomock_motor import AsyncMongoMockClient
    monkeypatch.setenv("VERIFY_RECEIPT_SECRET", "s" * 32)
    for k in ("STRIPE_PLATFORM_FEE_ENABLED", "STRIPE_PLATFORM_FEE_BPS", "STRIPE_PLATFORM_FEE_FIXED", "PLATFORM_ADMIN_EMAILS"):
        monkeypatch.delenv(k, raising=False)
    fake = FakeStripe()
    monkeypatch.setattr(finance, "stripe_client", lambda: (fake, "sk_test_x"))
    monkeypatch.setattr(sp, "stripe_client", lambda: (fake, "sk_test_x"))
    db = AsyncMongoMockClient()["fin"]
    asyncio.run(db.finance_payments.create_index([("org_id", 1), ("idempotency_key", 1)], unique=True))
    router = build_finance_router(db, lambda role: (lambda: None))
    ep = {}
    for r in router.routes:
        ep[(list(r.methods)[0], r.path.replace("/finance", ""))] = r.endpoint
    return ns(db=db, stripe=fake, ep=ep, mp=monkeypatch)


ADMIN = {"id": "u_admin", "org_id": "org1", "role": "admin", "email": "a@x.test"}
EDITOR = {"id": "u_ed", "org_id": "org1", "role": "editor", "email": "e@x.test"}
OTHER = {"id": "u_o", "org_id": "org2", "role": "admin", "email": "o@x.test"}


def run(c): return asyncio.run(c)


def onboard(env, user=ADMIN):
    m = run(env.ep[("POST", "/merchants")](finance.MerchantIn(display_name="Acme Supplies"), user))
    return m


def pay(env, m, amount=10_000, key="idem-0001", user=EDITOR, purpose="Office supplies"):
    return run(env.ep[("POST", "/payments")](PaymentIn(merchant_id=m["id"], amount=amount, currency="usd", purpose=purpose, idempotency_key=key), user))


# ---------------- pure governance
POLICY = {**finance.DEFAULT_POLICY}


def test_evaluate_requires_explicit_approval_by_default():
    d = evaluate_payment(POLICY, {"merchant_id": "m", "amount": 1000, "currency": "usd"}, 0, 0, time.time())
    assert d["decision"] == "pending_approval"


@pytest.mark.parametrize("body,spent,reason", [
    ({"amount": 1000, "currency": "eur"}, (0, 0), "currency_not_allowed_by_policy"),
    ({"amount": 1000, "currency": "jpy"}, (0, 0), "currency_not_supported"),
    ({"amount": 10, "currency": "usd"}, (0, 0), "amount_below_minimum"),
    ({"amount": 60_000, "currency": "usd"}, (0, 0), "exceeds_single_payment_limit"),
    ({"amount": 40_000, "currency": "usd"}, (180_000, 0), "exceeds_daily_limit"),
    ({"amount": 40_000, "currency": "usd"}, (0, 990_000), "exceeds_monthly_limit"),
])
def test_evaluate_denials(body, spent, reason):
    d = evaluate_payment(POLICY, {"merchant_id": "m", **body}, *spent, time.time())
    assert d["decision"] == "denied" and reason in d["reasons"]


def test_preauthorization_must_match_and_be_unexpired():
    now = time.time()
    pol = {**POLICY, "preauthorized": [{"id": "pa_1", "merchant_id": "m", "currency": "usd", "max_amount": 5000, "expires_at": now + 60}]}
    assert evaluate_payment(pol, {"merchant_id": "m", "amount": 5000, "currency": "usd"}, 0, 0, now)["decision"] == "authorized"
    assert evaluate_payment(pol, {"merchant_id": "m", "amount": 5001, "currency": "usd"}, 0, 0, now)["decision"] == "pending_approval"
    assert evaluate_payment(pol, {"merchant_id": "other", "amount": 100, "currency": "usd"}, 0, 0, now)["decision"] == "pending_approval"
    assert evaluate_payment(pol, {"merchant_id": "m", "amount": 100, "currency": "usd"}, 0, 0, now + 120)["decision"] == "pending_approval"


@pytest.mark.parametrize("over,reason", [
    ({"charges_enabled": False}, "charges_disabled"),
    ({"details_submitted": False}, "onboarding_incomplete"),
    ({"capabilities": Obj(card_payments="active", transfers="inactive")}, "transfers_inactive"),
    ({"requirements": Obj(disabled_reason="requirements.past_due")}, "account_restricted"),
    ({"metadata": Obj(org_id="org2", merchant_id="m1")}, "ownership_mismatch"),
])
def test_merchant_verification(over, reason):
    m = {"id": "m1", "org_id": "org1", "stripe_account_id": "acct_1"}
    assert merchant_verification(account(mid="m1"), m) == []
    assert reason in merchant_verification(account(mid="m1", **over), m)


def test_platform_fee(monkeypatch):
    assert platform_fee(10_000) == 0
    monkeypatch.setenv("STRIPE_PLATFORM_FEE_ENABLED", "1"); monkeypatch.setenv("STRIPE_PLATFORM_FEE_BPS", "250"); monkeypatch.setenv("STRIPE_PLATFORM_FEE_FIXED", "30")
    assert platform_fee(10_000) == 280


# ---------------- flow
def test_full_flow_approval_then_checkout_with_destination_charge(env):
    m = onboard(env)
    p = pay(env, m)
    assert p["status"] == "pending_approval" and p["receipt_signature_valid"]
    with pytest.raises(HTTPException) as e:  # cannot pay before approval
        run(env.ep[("POST", "/payments/{pid}/checkout")](p["id"], EDITOR))
    assert e.value.status_code == 409
    a = run(env.ep[("POST", "/payments/{pid}/approve")](p["id"], DecisionIn(), ADMIN))
    assert a["status"] == "authorized" and a["approval_signature_valid"]
    out = run(env.ep[("POST", "/payments/{pid}/checkout")](p["id"], EDITOR))
    assert out["url"].startswith("https://checkout.stripe.com/")
    kw = env.stripe.created_sessions[0]
    assert kw["mode"] == "payment" and kw["payment_intent_data"]["transfer_data"]["destination"] == m["stripe_account_id"]
    assert kw["line_items"][0]["price_data"]["unit_amount"] == 10_000 and "application_fee_amount" not in kw["payment_intent_data"]
    assert kw["idempotency_key"] == f"agentflow-{p['id']}-checkout-1"
    again = run(env.ep[("POST", "/payments/{pid}/checkout")](p["id"], EDITOR))  # reuse open session, no new one
    assert again["url"] == out["url"] and len(env.stripe.created_sessions) == 1


def test_preauthorized_payment_skips_manual_approval(env):
    m = onboard(env)
    run(env.ep[("PUT", "/policy")](PolicyIn(allowed_currencies=["usd"], max_single_amount=50_000, daily_limit=200_000, monthly_limit=1_000_000,
                                           preauthorized=[PreAuthIn(merchant_id=m["id"], currency="usd", max_amount=20_000, expires_at=time.time() + 3600)]), ADMIN))
    p = pay(env, m, amount=15_000)
    assert p["status"] == "authorized" and p["receipt"]["preauthorization_id"]
    assert run(env.ep[("POST", "/payments/{pid}/checkout")](p["id"], EDITOR))["url"]


def test_idempotency_and_duplicate_prevention(env):
    m = onboard(env)
    a = pay(env, m, key="idem-aaaa")
    assert pay(env, m, key="idem-aaaa")["id"] == a["id"]
    with pytest.raises(HTTPException) as e:
        pay(env, m, key="idem-aaaa", amount=999)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:  # same payment, new key, within window
        pay(env, m, key="idem-bbbb")
    assert "duplicate" in e.value.detail.lower()


def test_unverified_merchant_denied(env):
    m = onboard(env)
    env.stripe.accounts[m["stripe_account_id"]]["charges_enabled"] = False
    p = pay(env, m)
    assert p["status"] == "denied" and "merchant_not_verified" in p["reasons"]


def test_tenant_isolation(env):
    m = onboard(env)
    p = pay(env, m)
    for call in (lambda: run(env.ep[("POST", "/payments/{pid}/approve")](p["id"], DecisionIn(), OTHER)),
                 lambda: run(env.ep[("POST", "/payments/{pid}/checkout")](p["id"], OTHER)),
                 lambda: pay(env, m, user={**OTHER, "role": "editor"}, key="idem-other")):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 404
    assert run(env.ep[("GET", "/payments")](OTHER)) == []


def test_dual_control_and_tampered_receipt(env):
    m = onboard(env)
    run(env.ep[("PUT", "/policy")](PolicyIn(allowed_currencies=["usd"], max_single_amount=50_000, daily_limit=200_000, monthly_limit=1_000_000, dual_control=True), ADMIN))
    p = pay(env, m, user=ADMIN)
    with pytest.raises(HTTPException) as e:
        run(env.ep[("POST", "/payments/{pid}/approve")](p["id"], DecisionIn(), ADMIN))
    assert "Dual control" in e.value.detail
    run(env.db.finance_payments.update_one({"id": p["id"]}, {"$set": {"receipt.amount": 1}}))
    with pytest.raises(HTTPException) as e:
        run(env.ep[("POST", "/payments/{pid}/approve")](p["id"], DecisionIn(), {**ADMIN, "id": "u_admin2"}))
    assert e.value.status_code == 403


def _paid_session(env, p, amount=None, dest=None, transfer="tr_1", refunded=0):
    sid = p["checkout_session_id"]
    env.stripe.sessions[sid].update(status="complete", payment_status="paid", amount_total=amount or p["amount"], currency="usd",
                                    metadata=Obj(finance_payment_id=p["id"], org_id=p["org_id"]),
                                    payment_intent=Obj(id="pi_1", status="succeeded", transfer_data=Obj(destination=dest or p["stripe_account_id"]),
                                                       latest_charge=Obj(id="ch_1", transfer=transfer, amount_refunded=refunded)))


def _checked_out(env):
    m = onboard(env)
    p = pay(env, m)
    run(env.ep[("POST", "/payments/{pid}/approve")](p["id"], DecisionIn(), ADMIN))
    run(env.ep[("POST", "/payments/{pid}/checkout")](p["id"], EDITOR))
    return run(env.db.finance_payments.find_one({"id": p["id"]}, {"_id": 0}))


@pytest.mark.parametrize("kw,status", [({}, "transferred"), ({"transfer": None}, "paid"), ({"refunded": 10_000}, "refunded"),
                                       ({"refunded": 500}, "partially_refunded"), ({"amount": 1}, "failed"), ({"dest": "acct_evil"}, "failed")])
def test_reconciliation_states(env, kw, status):
    p = _checked_out(env)
    _paid_session(env, p, **kw)
    run(reconcile_payment(env.db, env.stripe, "k", p))
    assert run(env.db.finance_payments.find_one({"id": p["id"]}))["status"] == status


def test_expired_checkout_returns_to_authorized(env):
    p = _checked_out(env)
    env.stripe.sessions[p["checkout_session_id"]].update(status="expired", metadata=Obj(finance_payment_id=p["id"], org_id="org1"))
    run(reconcile_payment(env.db, env.stripe, "k", p))
    assert run(env.db.finance_payments.find_one({"id": p["id"]}))["status"] == "authorized"


def test_webhook_dispatch_for_finance_session(env):
    p = _checked_out(env)
    _paid_session(env, p)
    event = {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": {"id": p["checkout_session_id"], "metadata": {"finance_payment_id": p["id"]}}}}
    assert run(finance.handle_finance_event(env.db, env.stripe, "k", event)) is True
    assert run(env.db.finance_payments.find_one({"id": p["id"]}))["status"] == "transferred"


def test_invoice_creation_requires_platform_admin(env):
    body = finance.InvoiceIn(org_id="org1", currency="usd", items=[finance.InvoiceItemIn(description="Enterprise pilot", amount=100_000)], idempotency_key="inv-12345678")
    with pytest.raises(HTTPException) as e:
        run(env.ep[("POST", "/invoices")](body, ADMIN))
    assert e.value.status_code == 403
    env.mp.setenv("PLATFORM_ADMIN_EMAILS", "a@x.test")
    assert finance.platform_admin(ADMIN) and not finance.platform_admin(EDITOR)


# ---------------- Growth activation (fixed-price verification)
def _growth(session_over=None, sub_over=None, monkeypatch=None):
    monkeypatch.setenv("STRIPE_GROWTH_MONTHLY_PRICE_ID", "price_growth_m")
    sess = {"id": "cs_g", "mode": "subscription", "status": "complete", "payment_status": "paid", "amount_total": 149_900, "currency": "usd",
            "customer": "cus_org1", "subscription": "sub_g", "invoice": "in_g", "metadata": {"checkout_ref": "ref_g", "package_id": "growth_monthly"}}
    sess.update(session_over or {})
    sub = {"id": "sub_g", "status": "active", "customer": "cus_org1", "metadata": {"checkout_ref": "ref_g"},
           "items": {"data": [{"quantity": 1, "price": {"id": "price_growth_m", "unit_amount": 149_900, "recurring": {"interval": "month"}}}]}}
    sub.update(sub_over or {})
    fake = ns(Subscription=ns(retrieve=lambda *a, **k: sub))
    rec = {"checkout_ref": "ref_g", "package_id": "growth_monthly", "org_id": "org1", "session_id": "cs_g", "stripe_customer_id": "cus_org1"}
    return run(sp.reconcile_session(fake, "k", sess, rec))


def test_growth_activates_only_after_verification(monkeypatch):
    u = _growth(monkeypatch=monkeypatch)
    assert u["payment_status"] == "paid" and u["activation"] == "growth_plan" and u["growth_subscription_id"] == "sub_g"


@pytest.mark.parametrize("sess,sub", [({"amount_total": 100}, None), ({"customer": "cus_other"}, None), ({"payment_status": "unpaid"}, None),
                                      (None, {"status": "incomplete"}), (None, {"metadata": {"checkout_ref": "x"}}),
                                      (None, {"items": {"data": [{"quantity": 1, "price": {"id": "price_other", "unit_amount": 149_900, "recurring": {"interval": "month"}}}]}})])
def test_growth_not_activated_on_mismatch(sess, sub, monkeypatch):
    u = _growth(sess, sub, monkeypatch)
    assert "activation" not in u


def test_growth_activation_persists_org_mapping(monkeypatch):
    from mongomock_motor import AsyncMongoMockClient
    db = AsyncMongoMockClient()["g"]
    monkeypatch.setattr(sp, "stripe_client", lambda: (_ for _ in ()).throw(HTTPException(503)))
    rec = {"org_id": "org1", "session_id": "cs_g"}
    run(sp.apply_reconciliation(db, rec, {"activation": "growth_plan", "stripe_customer_id": "cus_1", "growth_subscription_id": "sub_g",
                                         "growth_status": "active", "growth_price_id": "price_g", "growth_interval": "month", "stripe_invoice_id": "in_1"}))
    acct = run(db.billing_accounts.find_one({"org_id": "org1"}))
    assert acct["growth_subscription_id"] == "sub_g" and acct["plan_tier"] == "growth" and acct["subscription_status"] == "none"


def test_legacy_env_binding_no_longer_used_without_verification(monkeypatch):
    from mongomock_motor import AsyncMongoMockClient
    db = AsyncMongoMockClient()["l"]
    for k, v in {"VERIFY_BILLING_ORG_ID": "org1", "VERIFY_STRIPE_CUSTOMER_ID": "cus_env", "VERIFY_STRIPE_SUBSCRIPTION_ID": "sub_env",
                 "STRIPE_REVIEW_PRICE_ID": "price_r"}.items():
        monkeypatch.setenv(k, v)
    sub = {"customer": "cus_env", "status": "active", "items": {"data": [{"price": {"id": "price_r"}}]}}
    monkeypatch.setattr(sp, "stripe_client", lambda: (ns(Subscription=ns(retrieve=lambda *a, **k: sub)), "k"))
    assert run(sp.resolve_billing_binding(db, "org2")) is None  # other orgs never get the env binding
    b = run(sp.resolve_billing_binding(db, "org1"))
    assert b == {"customer": "cus_env", "subscription": "sub_env", "source": "account"}
    assert run(db.billing_accounts.find_one({"org_id": "org1"}))["migrated_from_env"] is True
    sub["customer"] = "cus_other"
    run(db.billing_accounts.delete_many({}))
    assert run(sp.resolve_billing_binding(db, "org1")) is None  # mismatch → not migrated


# ---------------- Growth price resolution (server catalog)
def _price_fake(existing=None, amount=149_900):
    calls = {"product": 0, "price": 0}
    def create_price(**kw):
        calls["price"] += 1
        return {"id": "price_new", "unit_amount": kw["unit_amount"], "currency": kw["currency"], "recurring": kw["recurring"]}
    def create_product(**kw):
        calls["product"] += 1
        return {"id": "prod_new"}
    listed = [{"id": existing, "unit_amount": amount, "currency": "usd", "recurring": {"interval": "month"}}] if existing else []
    fake = ns(Price=ns(list=lambda **kw: {"data": listed}, create=create_price),
              Product=ns(search=lambda **kw: {"data": []}, create=create_product))
    return fake, calls


@pytest.fixture
def no_env_price(monkeypatch):
    monkeypatch.delenv("STRIPE_GROWTH_MONTHLY_PRICE_ID", raising=False)
    sp._price_cache.clear()
    yield
    sp._price_cache.clear()


def test_growth_price_env_override(monkeypatch, no_env_price):
    monkeypatch.setenv("STRIPE_GROWTH_MONTHLY_PRICE_ID", "price_env")
    assert run(sp.resolve_price_id("growth_monthly")) == "price_env"


def test_growth_price_created_once_when_missing(monkeypatch, no_env_price):
    fake, calls = _price_fake()
    monkeypatch.setattr(sp, "stripe_client", lambda: (fake, "k"))
    assert run(sp.resolve_price_id("growth_monthly")) == "price_new"
    assert run(sp.resolve_price_id("growth_monthly")) == "price_new"
    assert calls == {"product": 1, "price": 1}


def test_growth_price_reused_by_lookup_key(monkeypatch, no_env_price):
    fake, calls = _price_fake(existing="price_existing")
    monkeypatch.setattr(sp, "stripe_client", lambda: (fake, "k"))
    assert run(sp.resolve_price_id("growth_monthly")) == "price_existing" and calls["price"] == 0


def test_growth_price_mismatch_refused(monkeypatch, no_env_price):
    fake, _ = _price_fake(existing="price_bad", amount=100)
    monkeypatch.setattr(sp, "stripe_client", lambda: (fake, "k"))
    with pytest.raises(HTTPException):
        run(sp.resolve_price_id("growth_monthly"))


# ---------------- payer details + beneficiary credit
def test_payer_details_and_beneficiary_credit_recorded(env, monkeypatch):
    monkeypatch.setenv("STRIPE_PLATFORM_FEE_ENABLED", "1"); monkeypatch.setenv("STRIPE_PLATFORM_FEE_BPS", "250")
    p = _checked_out(env)
    kw = env.stripe.created_sessions[-1]
    assert kw["billing_address_collection"] == "required" and kw["phone_number_collection"] == {"enabled": True}
    assert kw["payment_intent_data"]["application_fee_amount"] == 250
    transfer = Obj(id="tr_9", destination=p["stripe_account_id"], amount=9_750, currency="usd", amount_reversed=0, destination_payment="py_9")
    _paid_session(env, p, transfer=transfer)
    s = env.stripe.sessions[p["checkout_session_id"]]
    s["customer_details"] = Obj(name="Jane Payer", email="jane@example.com", phone="+15555550100",
                                address=Obj(line1="1 Main St", line2=None, city="SF", state="CA", postal_code="94105", country="US"))
    s["payment_intent"]["latest_charge"]["payment_method_details"] = Obj(card=Obj(brand="visa", last4="4242", country="US"))
    run(reconcile_payment(env.db, env.stripe, "k", p))
    row = run(env.db.finance_payments.find_one({"id": p["id"]}))
    assert row["status"] == "transferred"
    assert row["payer"]["name"] == "Jane Payer" and row["payer"]["card"] == {"brand": "visa", "last4": "4242", "country": "US"}
    c = row["beneficiary_credit"]
    assert c["amount"] == 9_750 and c["platform_fee"] == 250 and c["destination_payment"] == "py_9" and c["merchant_name"] == "Acme Supplies"


def test_transfer_to_wrong_account_fails_closed(env):
    p = _checked_out(env)
    _paid_session(env, p, transfer=Obj(id="tr_x", destination="acct_evil", amount=10_000, currency="usd"))
    run(reconcile_payment(env.db, env.stripe, "k", p))
    row = run(env.db.finance_payments.find_one({"id": p["id"]}))
    assert row["status"] == "failed" and row["failure_reason"] == "transfer_destination_mismatch"
