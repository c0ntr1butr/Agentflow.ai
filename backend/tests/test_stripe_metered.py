"""Unit tests for Stripe checkout reconciliation (no network)."""
import asyncio
import copy
import types

import pytest

import stripe_payments as sp

PRICE = "price_review_test"
REF = "ref_abc"


def _session(**over):
    s = {
        "id": "cs_test_1", "mode": "subscription", "status": "complete",
        "payment_status": "unpaid", "amount_total": 0, "currency": "usd",
        "customer": "cus_1", "subscription": "sub_1",
        "metadata": {"checkout_ref": REF, "package_id": "verified_reviews"},
    }
    s.update(over)
    return s


def _sub(**over):
    s = {
        "id": "sub_1", "status": "active", "customer": "cus_1",
        "default_payment_method": "pm_1", "metadata": {"checkout_ref": REF},
        "items": {"data": [{"price": {"id": PRICE, "currency": "usd", "unit_amount": 500,
                                       "recurring": {"usage_type": "metered"}}}]},
    }
    s.update(over)
    return s


def _fake_stripe(sub, customer=None):
    return types.SimpleNamespace(
        Subscription=types.SimpleNamespace(retrieve=lambda *a, **k: copy.deepcopy(sub)),
        Customer=types.SimpleNamespace(retrieve=lambda *a, **k: customer or {"invoice_settings": {}}),
    )


RECORD = {"checkout_ref": REF, "package_id": "verified_reviews", "org_id": "org_1", "session_id": "cs_test_1"}


@pytest.fixture(autouse=True)
def _price(monkeypatch):
    monkeypatch.setenv("STRIPE_REVIEW_PRICE_ID", PRICE)


def run(session, sub, record=RECORD, customer=None):
    return asyncio.run(sp.reconcile_session(_fake_stripe(sub, customer), "sk_test_x", session, dict(record)))


def test_metered_zero_upfront_unpaid_is_activated_not_paid():
    u = run(_session(), _sub())
    assert u["payment_status"] == "active"
    assert u["activation"] == "metered_subscription"
    assert u["stripe_payment_status"] == "unpaid"  # raw Stripe value preserved
    assert sp._public_status(u)["message"] == "Subscription activated — $5 per verified outcome"


@pytest.mark.parametrize("sub_over", [
    {"status": "incomplete"},
    {"customer": "cus_other"},
    {"default_payment_method": None},
    {"metadata": {"checkout_ref": "other"}},
    {"items": {"data": [{"price": {"id": PRICE, "currency": "usd", "unit_amount": 500,
                                    "recurring": {"usage_type": "licensed"}}}]}},
    {"items": {"data": [{"price": {"id": "price_other", "currency": "usd", "unit_amount": 500,
                                    "recurring": {"usage_type": "metered"}}}]}},
])
def test_metered_rejects_mismatched_subscription(sub_over):
    assert run(_session(), _sub(**sub_over))["payment_status"] == "initiated"


@pytest.mark.parametrize("sess_over", [
    {"amount_total": 500}, {"status": "open"}, {"mode": "payment"},
    {"metadata": {"checkout_ref": "other", "package_id": "verified_reviews"}},
])
def test_metered_rejects_mismatched_session(sess_over):
    assert run(_session(**sess_over), _sub())["payment_status"] == "initiated"


def test_metered_customer_default_payment_method_fallback():
    u = run(_session(), _sub(default_payment_method=None),
            customer={"invoice_settings": {"default_payment_method": "pm_9"}})
    assert u["payment_status"] == "active"


def test_fixed_price_unpaid_is_not_paid():
    rec = {**RECORD, "package_id": "growth_monthly"}
    sess = _session(amount_total=149900, metadata={"checkout_ref": REF, "package_id": "growth_monthly"})
    assert run(sess, _sub(), rec)["payment_status"] == "initiated"
    assert run({**sess, "payment_status": "paid"}, _sub(), rec)["payment_status"] == "paid"


def test_expired_is_failed():
    assert run(_session(status="expired"), _sub())["payment_status"] == "failed"
