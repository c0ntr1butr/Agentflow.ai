"""Stripe-only sandbox checkout. No agent receives payment credentials."""
import os
import secrets
import asyncio
import logging
from fastapi import HTTPException, Request, Depends
from pydantic import BaseModel
from typing import Literal, Optional

logger = logging.getLogger(__name__)

PRICE_ENV = {
    'growth_monthly': 'STRIPE_GROWTH_MONTHLY_PRICE_ID',
    'growth_annual': 'STRIPE_GROWTH_ANNUAL_PRICE_ID',
    'verified_reviews': 'STRIPE_REVIEW_PRICE_ID',
}
# verified_reviews is a metered subscription: $5.00 USD per verified outcome, billed in arrears.
REVIEW_UNIT_AMOUNT = 500
REVIEW_CURRENCY = 'usd'
# Final states are never re-evaluated by the status endpoint.
FINAL_STATES = {'paid', 'active', 'failed'}


class CheckoutIn(BaseModel):
    package_id: Literal['growth_monthly', 'growth_annual', 'verified_reviews']
    origin_url: Optional[str] = None  # legacy UI compatibility; never trusted


def stripe_client():
    key = os.getenv('STRIPE_SECRET_KEY', '')
    if not key.startswith('sk_test_'):
        raise HTTPException(503, 'Configure a Stripe sandbox secret key.')
    import stripe
    return stripe, key


def _get(obj, name, default=None):
    """Read a field from a StripeObject, dict, or expanded/unexpanded reference."""
    if obj is None:
        return default
    try:
        value = obj.get(name, default) if hasattr(obj, 'get') else getattr(obj, name, default)
    except Exception:
        value = getattr(obj, name, default)
    return default if value is None else value


def _ref_id(value):
    """Stripe fields may be an id string or an expanded object."""
    if value is None or isinstance(value, str):
        return value
    return _get(value, 'id')


async def _verify_metered_activation(stripe, key, session, record) -> Optional[dict]:
    """Verify a zero-upfront metered subscription checkout.

    Returns the subscription facts when every check passes, else None. This never
    treats the checkout as *paid*: payment_status stays 'unpaid' in Stripe and usage
    is invoiced later. It only confirms that the subscription was activated.
    """
    expected_price = os.getenv(PRICE_ENV['verified_reviews'], '')
    metadata = _get(session, 'metadata', {}) or {}
    if not (
        expected_price.startswith('price_')
        and _get(session, 'mode') == 'subscription'
        and _get(session, 'status') == 'complete'
        and _get(session, 'payment_status') in ('unpaid', 'no_payment_required', 'paid')
        and (_get(session, 'amount_total') or 0) == 0
        and _get(metadata, 'package_id') == 'verified_reviews'
        and _get(metadata, 'checkout_ref') == record.get('checkout_ref')
        and record.get('package_id') == 'verified_reviews'
    ):
        return None
    subscription_id = _ref_id(_get(session, 'subscription'))
    customer_id = _ref_id(_get(session, 'customer'))
    if not subscription_id or not customer_id:
        return None

    sub = await asyncio.to_thread(stripe.Subscription.retrieve, subscription_id, api_key=key)
    if _get(sub, 'status') != 'active' or _ref_id(_get(sub, 'customer')) != customer_id:
        return None
    if _get(_get(sub, 'metadata', {}), 'checkout_ref') != record.get('checkout_ref'):
        return None

    items = _get(_get(sub, 'items', {}), 'data', []) or []
    def is_expected_price(item):
        price = _get(item, 'price')
        recurring = _get(price, 'recurring', {})
        return (
            _get(price, 'id') == expected_price
            and _get(price, 'currency') == REVIEW_CURRENCY
            and _get(price, 'unit_amount') == REVIEW_UNIT_AMOUNT
            and _get(recurring, 'usage_type') == 'metered'
        )
    if not any(is_expected_price(i) for i in items):
        return None

    payment_method = _ref_id(_get(sub, 'default_payment_method'))
    if not payment_method:
        customer = await asyncio.to_thread(stripe.Customer.retrieve, customer_id, api_key=key)
        payment_method = _ref_id(_get(_get(customer, 'invoice_settings', {}), 'default_payment_method'))
    if not payment_method:
        return None

    return {
        'stripe_customer_id': customer_id,
        'stripe_subscription_id': subscription_id,
        'subscription_status': 'active',
        'usage_type': 'metered',
        'unit_amount': REVIEW_UNIT_AMOUNT,
    }


async def reconcile_session(stripe, key, session, record) -> dict:
    """Derive our record's state from the live Checkout Session (and subscription)."""
    raw_payment_status = _get(session, 'payment_status')
    update = {
        'amount_total': _get(session, 'amount_total'),
        'currency': _get(session, 'currency'),
        'stripe_customer_id': _ref_id(_get(session, 'customer')),
        'stripe_subscription_id': _ref_id(_get(session, 'subscription')),
        'stripe_checkout_status': _get(session, 'status'),
        'stripe_payment_status': raw_payment_status,
    }
    if _get(session, 'status') == 'expired':
        update['payment_status'] = 'failed'
    elif record.get('package_id') == 'verified_reviews':
        facts = await _verify_metered_activation(stripe, key, session, record)
        if facts:
            # Subscription activated with no upfront charge. 'active' is NOT 'paid'.
            update.update(facts, payment_status='active', activation='metered_subscription')
        else:
            update['payment_status'] = 'initiated'
    else:
        # Fixed-price packages: unchanged validation.
        if raw_payment_status == 'paid':
            update['payment_status'] = 'paid'
        elif _get(session, 'status') == 'complete' and raw_payment_status == 'no_payment_required':
            update['payment_status'] = 'active'
        else:
            update['payment_status'] = 'initiated'
    return update


def _public_status(record: dict) -> dict:
    out = {k: record.get(k) for k in ('payment_status', 'amount_total', 'currency', 'package_id', 'provider', 'subscription_status', 'activation')}
    if record.get('activation') == 'metered_subscription':
        out['message'] = 'Subscription activated — $5 per verified outcome'
    return out


def register_stripe_routes(api, db, require_role):
    @api.post('/payments/checkout')
    async def checkout(body: CheckoutIn, user=Depends(require_role("admin"))):
        stripe, key = stripe_client()
        price = os.getenv(PRICE_ENV[body.package_id], '')
        if not price.startswith('price_'):
            raise HTTPException(503, 'Stripe price not configured.')
        origin = os.getenv('STRIPE_RETURN_ORIGIN', 'http://localhost:3000').rstrip('/')
        ref = secrets.token_urlsafe(24)
        item = {'price': price}
        if body.package_id != 'verified_reviews':
            item['quantity'] = 1
        try:
            session = await asyncio.to_thread(stripe.checkout.Session.create, api_key=key, mode='subscription', payment_method_types=['card'], line_items=[item], success_url=f'{origin}/pricing/success?checkout_ref={ref}', cancel_url=f'{origin}/pricing', metadata={'checkout_ref':ref, 'package_id':body.package_id}, subscription_data={'metadata':{'checkout_ref':ref}}, idempotency_key=ref)
        except stripe.StripeError:
            raise HTTPException(502, 'Stripe checkout unavailable.')
        await db.payment_transactions.insert_one({'org_id':user['org_id'],'provider':'stripe','session_id':session.id,'checkout_ref':ref,'package_id':body.package_id,'payment_status':'initiated','currency':'usd'})
        return {'url':session.url,'session_id':session.id,'checkout_ref':ref,'provider':'stripe'}

    @api.get('/payments/status/{ref}')
    async def status(ref: str, user=Depends(require_role("viewer"))):
        # Tenant check: the record must belong to the caller's organization.
        record = await db.payment_transactions.find_one({'checkout_ref':ref,'provider':'stripe','org_id':user['org_id']}, {'_id':0})
        if not record:
            raise HTTPException(404, 'Checkout not found.')
        if record.get('payment_status') not in FINAL_STATES and record.get('session_id'):
            # Webhooks can lag or be unconfigured: reconcile against Stripe directly.
            try:
                stripe, key = stripe_client()
                session = await asyncio.to_thread(stripe.checkout.Session.retrieve, record['session_id'], api_key=key)
                if _get(session, 'id') == record['session_id']:
                    update = await reconcile_session(stripe, key, session, record)
                    await db.payment_transactions.update_one({'provider':'stripe','session_id':record['session_id'],'org_id':user['org_id']}, {'$set':update})
                    record.update(update)
            except HTTPException:
                pass
            except Exception:
                logger.exception('Stripe status reconciliation failed')
        return _public_status(record)

    @api.post('/webhook/stripe')
    async def webhook(request: Request):
        stripe, key = stripe_client()
        secret = os.getenv('STRIPE_WEBHOOK_SECRET','')
        if not secret:
            raise HTTPException(503, 'Stripe webhook not configured.')
        try:
            event = stripe.Webhook.construct_event(await request.body(), request.headers.get('stripe-signature',''), secret)
        except (ValueError, stripe.SignatureVerificationError):
            raise HTTPException(400, 'Invalid Stripe signature.')
        if event.get('livemode'):
            raise HTTPException(400, 'Live events not accepted.')
        obj = event['data']['object']
        if event['type'] in ('checkout.session.completed','checkout.session.expired'):
            # Retrieve current state to avoid stale checkout events overwriting newer state.
            session = await asyncio.to_thread(stripe.checkout.Session.retrieve, obj['id'], api_key=key)
            record = await db.payment_transactions.find_one({'provider':'stripe','session_id':session.id}, {'_id':0})
            # Only update checkouts we created; ownership is the org_id stored at creation.
            if record and record.get('payment_status') not in ('paid',):
                update = await reconcile_session(stripe, key, session, record)
                await db.payment_transactions.update_one({'provider':'stripe','session_id':session.id,'org_id':record['org_id']},{'$set':update})
        if event['type'] in ('invoice.paid','invoice.payment_failed'):
            # Store invoice events separately: replaying the same event is harmless.
            await db.stripe_invoice_events.update_one({'_id':event['id']},{'$set':{'invoice_id':obj['id'],'customer_id':obj.get('customer'),'event_type':event['type'],'amount_paid':obj.get('amount_paid',0),'currency':obj.get('currency')}},upsert=True)
        return {'ok':True}
