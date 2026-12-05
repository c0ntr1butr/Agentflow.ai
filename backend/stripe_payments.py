"""Stripe sandbox billing: Checkout, per-organization billing accounts, invoices,
Customer Portal and webhooks. No agent receives payment credentials.

Price and meter are server-controlled (env). Each organization gets its own
Stripe customer and subscription, persisted in `billing_accounts` and resolved
from the authenticated user's org_id, never from client input.
"""
import os
import secrets
import asyncio
import logging
import time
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
PLAN_LABEL = '$5 per verified PR review'
GROWTH_PACKAGES = {'growth_monthly': 'month', 'growth_annual': 'year'}
# Server-controlled Growth catalog. Used when no price ID is configured: the price is
# found by lookup_key in Stripe, or created once with exactly these amounts.
PLAN_CATALOG = {
    'growth_monthly': {'lookup_key': 'agentflow_growth_monthly', 'unit_amount': 149_900, 'interval': 'month'},
    'growth_annual': {'lookup_key': 'agentflow_growth_annual', 'unit_amount': 1_499_000, 'interval': 'year'},
}
GROWTH_PRODUCT_NAME = 'AgentFlow.ai Growth'
_price_cache = {}
FINALIZED_INVOICE_STATES = {'open', 'paid', 'uncollectible', 'void'}
SUBSCRIPTION_EVENTS = {'customer.subscription.created', 'customer.subscription.updated', 'customer.subscription.deleted',
                       'customer.subscription.paused', 'customer.subscription.resumed'}
INVOICE_EVENTS = {'invoice.created', 'invoice.finalized', 'invoice.updated', 'invoice.paid', 'invoice.payment_failed',
                  'invoice.payment_succeeded', 'invoice.voided', 'invoice.marked_uncollectible'}


class CheckoutIn(BaseModel):
    package_id: Literal['growth_monthly', 'growth_annual', 'verified_reviews']
    origin_url: Optional[str] = None  # legacy UI compatibility; never trusted


def stripe_client():
    key = os.getenv('STRIPE_SECRET_KEY', '')
    if not key.startswith('sk_test_'):
        raise HTTPException(503, 'Configure a Stripe sandbox secret key.')
    import stripe
    return stripe, key


async def resolve_price_id(package: str) -> str:
    """Price for a package: env override, else the server catalog in Stripe (found or created)."""
    configured = os.getenv(PRICE_ENV.get(package, ''), '')
    if configured.startswith('price_') or package not in PLAN_CATALOG:
        return configured
    if package in _price_cache:
        return _price_cache[package]
    spec = PLAN_CATALOG[package]
    stripe, key = stripe_client()
    found = await asyncio.to_thread(stripe.Price.list, api_key=key, lookup_keys=[spec['lookup_key']], active=True, limit=1)
    data = _get(found, 'data', []) or []
    if data:
        price = data[0]
    else:
        products = await asyncio.to_thread(stripe.Product.search, api_key=key, query="metadata['agentflow_plan']:'growth'", limit=1)
        product = (_get(products, 'data', []) or [None])[0]
        if not product:
            product = await asyncio.to_thread(stripe.Product.create, api_key=key, name=GROWTH_PRODUCT_NAME,
                                              metadata={'agentflow_plan': 'growth'}, idempotency_key='agentflow-product-growth')
        price = await asyncio.to_thread(stripe.Price.create, api_key=key, product=_get(product, 'id'), currency='usd',
                                        unit_amount=spec['unit_amount'], recurring={'interval': spec['interval']},
                                        lookup_key=spec['lookup_key'], metadata={'agentflow_plan': package},
                                        idempotency_key=f"agentflow-price-{spec['lookup_key']}")
        logger.info('Created Stripe price for %s', package)
    if _get(price, 'unit_amount') != spec['unit_amount'] or _get(price, 'currency') != 'usd' \
            or _get(_get(price, 'recurring', {}), 'interval') != spec['interval']:
        raise HTTPException(503, f"Stripe price '{spec['lookup_key']}' does not match the server catalog.")
    _price_cache[package] = _get(price, 'id')
    return _price_cache[package]


def return_origin():
    return os.getenv('STRIPE_RETURN_ORIGIN', 'http://localhost:3000').rstrip('/')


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


# ---------------------------------------------------------------- billing accounts
async def get_billing_account(db, org_id: str) -> Optional[dict]:
    return await db.billing_accounts.find_one({'org_id': org_id}, {'_id': 0})


def is_subscribed(account: Optional[dict]) -> bool:
    return bool(account and account.get('subscription_status') == 'active'
                and account.get('stripe_customer_id') and account.get('stripe_subscription_id'))


async def resolve_billing_binding(db, org_id: str) -> Optional[dict]:
    """Return {customer, subscription, source} for metering this org, or None.

    Bindings are always organization-scoped (billing_accounts). The old global
    VERIFY_STRIPE_CUSTOMER_ID / VERIFY_STRIPE_SUBSCRIPTION_ID variables are no
    longer used for billing; they are only read once to migrate the configured
    org, after the subscription is verified in Stripe.
    """
    account = await get_billing_account(db, org_id)
    if is_subscribed(account):
        return {'customer': account['stripe_customer_id'], 'subscription': account['stripe_subscription_id'], 'source': 'account'}
    if await migrate_legacy_binding(db, org_id):
        account = await get_billing_account(db, org_id)
        return {'customer': account['stripe_customer_id'], 'subscription': account['stripe_subscription_id'], 'source': 'account'}
    return None


async def migrate_legacy_binding(db, org_id: str) -> bool:
    """One-time, verified import of the legacy env binding into billing_accounts."""
    legacy_org = os.getenv('VERIFY_BILLING_ORG_ID', '')
    customer = os.getenv('VERIFY_STRIPE_CUSTOMER_ID', '')
    subscription = os.getenv('VERIFY_STRIPE_SUBSCRIPTION_ID', '')
    if not (legacy_org and org_id == legacy_org and customer and subscription):
        return False
    account = await get_billing_account(db, org_id)
    if account and account.get('stripe_customer_id') not in (None, '', customer):
        return False  # org already has its own customer: never overwrite
    try:
        stripe, key = stripe_client()
        sub = await asyncio.to_thread(stripe.Subscription.retrieve, subscription, api_key=key)
    except Exception as e:
        logger.warning('Legacy billing migration skipped: %s', type(e).__name__)
        return False
    price = os.getenv(PRICE_ENV['verified_reviews'], '')
    items = _get(_get(sub, 'items', {}), 'data', []) or []
    if _ref_id(_get(sub, 'customer')) != customer or _get(sub, 'status') != 'active' or \
            not any(_get(_get(i, 'price'), 'id') == price for i in items):
        return False
    await db.billing_accounts.update_one(
        {'org_id': org_id},
        {'$set': {'stripe_customer_id': customer, 'stripe_subscription_id': subscription, 'subscription_status': 'active',
                  'plan': 'verified_reviews', 'price_id': price, 'migrated_from_env': True, 'updated_at': time.time()},
         '$setOnInsert': {'org_id': org_id, 'created_at': time.time(), 'activated_at': time.time()}}, upsert=True)
    logger.info('Migrated legacy Stripe binding into billing_accounts for configured org')
    return True


async def ensure_customer(db, stripe, key, org_id: str) -> str:
    """One Stripe customer per organization, created server-side and persisted."""
    account = await get_billing_account(db, org_id)
    if account and account.get('stripe_customer_id'):
        return account['stripe_customer_id']
    org = await db.orgs.find_one({'id': org_id}, {'_id': 0, 'name': 1}) or {}
    params = dict(api_key=key, name=(org.get('name') or 'AgentFlow organization')[:200], metadata={'org_id': org_id, 'app': 'agentflow'})
    try:
        customer = await asyncio.to_thread(stripe.Customer.create, idempotency_key=f'agentflow-org-customer-{org_id}', **params)
    except stripe.IdempotencyError:
        customer = await asyncio.to_thread(stripe.Customer.create, **params)
    # Only set if still empty, so concurrent requests converge on one customer.
    await db.billing_accounts.update_one(
        {'org_id': org_id, 'stripe_customer_id': {'$in': [None, '']}},
        {'$set': {'stripe_customer_id': customer.id, 'updated_at': time.time()}})
    await db.billing_accounts.update_one(
        {'org_id': org_id},
        {'$setOnInsert': {'org_id': org_id, 'stripe_customer_id': customer.id, 'subscription_status': 'none', 'created_at': time.time()}},
        upsert=True)
    return (await get_billing_account(db, org_id))['stripe_customer_id']


# ---------------------------------------------------------------- checkout reconciliation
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
    # Ownership: the checkout must use the customer we created for this org.
    if record.get('stripe_customer_id') and customer_id != record['stripe_customer_id']:
        return None

    sub = await asyncio.to_thread(stripe.Subscription.retrieve, subscription_id, api_key=key)
    if _get(sub, 'status') != 'active' or _ref_id(_get(sub, 'customer')) != customer_id:
        return None
    sub_meta = _get(sub, 'metadata', {})
    if _get(sub_meta, 'checkout_ref') != record.get('checkout_ref'):
        return None
    if _get(sub_meta, 'org_id') and record.get('org_id') and _get(sub_meta, 'org_id') != record['org_id']:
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


async def _verify_growth_activation(stripe, key, session, record) -> Optional[dict]:
    """Verify a paid fixed-price Growth subscription checkout before activating the plan."""
    package = record.get('package_id')
    try:
        expected_price = await resolve_price_id(package) if package in GROWTH_PACKAGES else ''
    except Exception as e:  # fail closed: no verified price, no activation
        logger.warning('Growth price unavailable during verification: %s', type(e).__name__)
        return None

    metadata = _get(session, 'metadata', {}) or {}
    if not (
        package in GROWTH_PACKAGES and expected_price.startswith('price_')
        and _get(session, 'mode') == 'subscription' and _get(session, 'status') == 'complete'
        and _get(session, 'payment_status') == 'paid'
        and _get(metadata, 'checkout_ref') == record.get('checkout_ref') and _get(metadata, 'package_id') == package
    ):
        return None
    subscription_id = _ref_id(_get(session, 'subscription'))
    customer_id = _ref_id(_get(session, 'customer'))
    if not subscription_id or not customer_id:
        return None
    if record.get('stripe_customer_id') and customer_id != record['stripe_customer_id']:
        return None
    sub = await asyncio.to_thread(stripe.Subscription.retrieve, subscription_id, api_key=key)
    if _get(sub, 'status') not in ('active', 'trialing') or _ref_id(_get(sub, 'customer')) != customer_id:
        return None
    sub_meta = _get(sub, 'metadata', {})
    if _get(sub_meta, 'checkout_ref') != record.get('checkout_ref'):
        return None
    items = _get(_get(sub, 'items', {}), 'data', []) or []
    match = next((i for i in items if _get(_get(i, 'price'), 'id') == expected_price), None)
    if not match:
        return None
    price = _get(match, 'price')
    interval = _get(_get(price, 'recurring', {}), 'interval')
    if interval != GROWTH_PACKAGES[package]:
        return None
    # Charged amount must equal the configured price for one seat (fixed-price validation).
    if _get(session, 'amount_total') != (_get(price, 'unit_amount') or 0) * (_get(match, 'quantity') or 1):
        return None
    return {
        'stripe_customer_id': customer_id, 'growth_subscription_id': subscription_id, 'growth_status': _get(sub, 'status'),
        'growth_price_id': expected_price, 'growth_interval': interval,
        'stripe_invoice_id': _ref_id(_get(session, 'invoice')) or _ref_id(_get(sub, 'latest_invoice')),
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
        # Fixed-price packages: payment status mirrors Stripe; the plan activates only
        # after the subscription, price, interval, amount and customer are verified.
        if raw_payment_status == 'paid':
            update['payment_status'] = 'paid'
            facts = await _verify_growth_activation(stripe, key, session, record)
            if facts:
                update.update(facts, activation='growth_plan')
        elif _get(session, 'status') == 'complete' and raw_payment_status == 'no_payment_required':
            update['payment_status'] = 'active'
        else:
            update['payment_status'] = 'initiated'
    return update


def checkout_is_final(record: dict) -> bool:
    return record.get('payment_status') == 'failed' or bool(record.get('activation')) or \
        (record.get('payment_status') == 'active' and record.get('package_id') not in GROWTH_PACKAGES and record.get('package_id') != 'verified_reviews')


async def apply_reconciliation(db, record: dict, update: dict):
    """Persist a reconciliation result and, on activation, the org's billing account."""
    await db.payment_transactions.update_one(
        {'provider': 'stripe', 'session_id': record['session_id'], 'org_id': record['org_id']}, {'$set': update})
    if update.get('activation') == 'metered_subscription':
        await db.billing_accounts.update_one(
            {'org_id': record['org_id']},
            {'$set': {'stripe_customer_id': update['stripe_customer_id'],
                      'stripe_subscription_id': update['stripe_subscription_id'],
                      'subscription_status': 'active', 'plan': 'verified_reviews',
                      'price_id': os.getenv(PRICE_ENV['verified_reviews'], ''),
                      'activated_at': record.get('activated_at') or time.time(), 'updated_at': time.time()},
             '$setOnInsert': {'org_id': record['org_id'], 'created_at': time.time()}},
            upsert=True)
    elif update.get('activation') == 'growth_plan':
        await db.billing_accounts.update_one(
            {'org_id': record['org_id']},
            {'$set': {'stripe_customer_id': update['stripe_customer_id'],
                      'growth_subscription_id': update['growth_subscription_id'], 'growth_status': update['growth_status'],
                      'growth_price_id': update['growth_price_id'], 'growth_interval': update['growth_interval'],
                      'plan_tier': 'growth', 'growth_activated_at': time.time(), 'updated_at': time.time()},
             '$setOnInsert': {'org_id': record['org_id'], 'subscription_status': 'none', 'created_at': time.time()}},
            upsert=True)
        if update.get('stripe_invoice_id'):
            try:
                stripe, key = stripe_client()
                inv = await asyncio.to_thread(stripe.Invoice.retrieve, update['stripe_invoice_id'], api_key=key)
                if _ref_id(_get(inv, 'customer')) == update['stripe_customer_id']:
                    await store_invoice(db, inv, record['org_id'])
            except Exception as e:
                logger.warning('Could not store Growth invoice: %s', type(e).__name__)


def _public_status(record: dict) -> dict:
    out = {k: record.get(k) for k in ('payment_status', 'amount_total', 'currency', 'package_id', 'provider', 'subscription_status', 'activation')}
    if record.get('activation') == 'metered_subscription':
        out['message'] = 'Subscription activated — $5 per verified outcome'
    elif record.get('activation') == 'growth_plan':
        out['message'] = 'Growth plan activated'
    return out


# ---------------------------------------------------------------- invoices
def _invoice_subscription(inv):
    sub = _ref_id(_get(inv, 'subscription'))
    if sub:
        return sub
    details = _get(_get(inv, 'parent', {}), 'subscription_details', {})
    return _ref_id(_get(details, 'subscription'))


def _invoice_usage_period(inv):
    """Usage period covered by the invoice's line items (metered usage is billed in arrears)."""
    starts, ends = [], []
    for line in _get(_get(inv, 'lines', {}), 'data', []) or []:
        period = _get(line, 'period', {})
        if _get(period, 'start') and _get(period, 'end'):
            starts.append(_get(period, 'start')); ends.append(_get(period, 'end'))
    if starts:
        return min(starts), max(ends)
    return _get(inv, 'period_start'), _get(inv, 'period_end')


def invoice_doc(inv, org_id: str) -> dict:
    usage_start, usage_end = _invoice_usage_period(inv)
    return {
        'id': _get(inv, 'id'), 'org_id': org_id, 'number': _get(inv, 'number'), 'status': _get(inv, 'status'),
        'created': _get(inv, 'created'), 'currency': _get(inv, 'currency'),
        'amount_due': _get(inv, 'amount_due', 0), 'amount_paid': _get(inv, 'amount_paid', 0),
        'amount_remaining': _get(inv, 'amount_remaining', 0), 'total': _get(inv, 'total', 0),
        'hosted_invoice_url': _get(inv, 'hosted_invoice_url'), 'invoice_pdf': _get(inv, 'invoice_pdf'),
        'customer': _ref_id(_get(inv, 'customer')), 'subscription': _invoice_subscription(inv),
        'usage_period_start': usage_start, 'usage_period_end': usage_end,
        'attempted': _get(inv, 'attempted', False), 'updated_at': time.time(),
        'due_date': _get(inv, 'due_date'), 'customer_name': _get(inv, 'customer_name'),
        'collection_method': _get(inv, 'collection_method'), 'description': _get(inv, 'description'),
        'payment_intent': _ref_id(_get(inv, 'payment_intent')),
        'kind': _get(_get(inv, 'metadata', {}), 'kind') or ('subscription' if _invoice_subscription(inv) else 'one_off'),
        'merchant': 'AgentFlow.ai',  # invoices are issued by the platform account
    }


async def store_invoice(db, inv, org_id: str) -> dict:
    doc = invoice_doc(inv, org_id)
    await db.stripe_invoices.update_one({'_id': doc['id']}, {'$set': doc}, upsert=True)
    return doc


def outcome_status(receipt: dict, invoices: list) -> str:
    """Billing lifecycle of a receipt: not_billable → authorized → pending → metered → invoiced → paid."""
    if receipt.get('decision') != 'ALLOW' or receipt.get('billing_status') == 'not_billable':
        return 'not_billable'
    status = receipt.get('billing_status')
    if status == 'ready':
        return 'authorized'
    if status == 'pending':
        return 'pending'
    if status != 'metered':
        return status or 'unknown'
    at = receipt.get('metered_at') or receipt.get('created_at') or 0
    for inv in invoices:
        if inv.get('status') in FINALIZED_INVOICE_STATES - {'void'} and inv.get('usage_period_start') and inv.get('usage_period_end') \
                and inv['usage_period_start'] <= at < inv['usage_period_end']:
            return 'paid' if inv.get('status') == 'paid' else 'invoiced'
    return 'metered'


# Other modules (finance) register async handlers(db, stripe, key, event) -> bool (True = handled).
EVENT_HANDLERS = []


# ---------------------------------------------------------------- routes
def register_stripe_routes(api, db, require_role):
    @api.post('/payments/checkout')
    async def checkout(body: CheckoutIn, user=Depends(require_role("admin"))):
        stripe, key = stripe_client()
        try:
            price = await resolve_price_id(body.package_id)
        except stripe.StripeError:
            logger.exception('Stripe price lookup failed')
            raise HTTPException(502, 'Stripe price lookup failed.')
        if not price.startswith('price_'):
            raise HTTPException(503, 'Stripe price not configured.')
        org_id = user['org_id']
        if body.package_id == 'verified_reviews' and is_subscribed(await get_billing_account(db, org_id)):
            raise HTTPException(409, 'This organization already has an active AgentFlow Verify subscription. Use Manage Billing.')
        if body.package_id in GROWTH_PACKAGES and ((await get_billing_account(db, org_id)) or {}).get('growth_status') in ('active', 'trialing'):
            raise HTTPException(409, 'This organization already has an active Growth plan. Use Manage Billing to change it.')
        origin = return_origin()
        ref = secrets.token_urlsafe(24)
        item = {'price': price}
        if body.package_id != 'verified_reviews':
            item['quantity'] = 1
        try:
            customer_id = await ensure_customer(db, stripe, key, org_id)
            session = await asyncio.to_thread(
                stripe.checkout.Session.create, api_key=key, mode='subscription', customer=customer_id,
                payment_method_types=['card'], line_items=[item],
                success_url=f'{origin}/pricing/success?checkout_ref={ref}', cancel_url=f'{origin}/pricing',
                metadata={'checkout_ref': ref, 'package_id': body.package_id, 'org_id': org_id},
                subscription_data={'metadata': {'checkout_ref': ref, 'org_id': org_id}},
                # Real payer/billing details for the subscription and its invoices.
                billing_address_collection='required', customer_update={'name': 'auto', 'address': 'auto'},
                idempotency_key=ref)
        except stripe.StripeError:
            logger.exception('Stripe checkout creation failed')
            raise HTTPException(502, 'Stripe checkout unavailable.')
        await db.payment_transactions.insert_one({'org_id': org_id, 'provider': 'stripe', 'session_id': session.id, 'checkout_ref': ref,
                                                  'package_id': body.package_id, 'payment_status': 'initiated', 'currency': 'usd',
                                                  'stripe_customer_id': customer_id, 'created_at': time.time()})
        return {'url': session.url, 'session_id': session.id, 'checkout_ref': ref, 'provider': 'stripe'}

    @api.get('/payments/status/{ref}')
    async def status(ref: str, user=Depends(require_role("viewer"))):
        # Tenant check: the record must belong to the caller's organization.
        record = await db.payment_transactions.find_one({'checkout_ref': ref, 'provider': 'stripe', 'org_id': user['org_id']}, {'_id': 0})
        if not record:
            raise HTTPException(404, 'Checkout not found.')
        if not checkout_is_final(record) and record.get('session_id'):
            # Webhooks can lag or be unconfigured: reconcile against Stripe directly.
            try:
                stripe, key = stripe_client()
                session = await asyncio.to_thread(stripe.checkout.Session.retrieve, record['session_id'], api_key=key)
                if _get(session, 'id') == record['session_id']:
                    update = await reconcile_session(stripe, key, session, record)
                    await apply_reconciliation(db, record, update)
                    record.update(update)
            except HTTPException:
                pass
            except Exception:
                logger.exception('Stripe status reconciliation failed')
        return _public_status(record)

    @api.get('/billing/summary')
    async def billing_summary(user=Depends(require_role("viewer"))):
        org_id = user['org_id']
        account = await get_billing_account(db, org_id) or {}
        receipts = await db.verify_receipts.find({'org_id': org_id}, {'_id': 0, 'decision': 1, 'billing_status': 1, 'units': 1,
                                                                       'metered_at': 1, 'created_at': 1}).to_list(5000)
        invoices = await db.stripe_invoices.find({'org_id': org_id}, {'_id': 0}).to_list(500)
        counts = {k: 0 for k in ('not_billable', 'authorized', 'pending', 'metered', 'invoiced', 'paid')}
        for r in receipts:
            s = outcome_status(r, invoices)
            counts[s] = counts.get(s, 0) + 1
        verified = sum(1 for r in receipts if r.get('decision') == 'ALLOW')
        blocked = sum(1 for r in receipts if r.get('decision') == 'BLOCK')
        upcoming = None
        if is_subscribed(account):
            try:
                stripe, key = stripe_client()
                preview = await asyncio.to_thread(stripe.Invoice.create_preview, api_key=key,
                                                  customer=account['stripe_customer_id'], subscription=account['stripe_subscription_id'])
                upcoming = {'amount_due': _get(preview, 'amount_due', 0), 'total': _get(preview, 'total', 0),
                            'currency': _get(preview, 'currency'), 'period_start': _invoice_usage_period(preview)[0],
                            'period_end': _invoice_usage_period(preview)[1], 'next_payment_attempt': _get(preview, 'next_payment_attempt')}
            except HTTPException:
                pass
            except Exception as e:
                logger.warning('Stripe upcoming invoice preview unavailable: %s', type(e).__name__)
        binding = await resolve_billing_binding(db, org_id)
        return {
            'growth': {'status': account.get('growth_status') or 'none', 'active': account.get('growth_status') in ('active', 'trialing'),
                       'interval': account.get('growth_interval'), 'activated_at': account.get('growth_activated_at'),
                       'annual_available': True, 'monthly_available': True},
            'plan': {'id': 'verified_reviews', 'label': PLAN_LABEL, 'unit_amount': REVIEW_UNIT_AMOUNT, 'currency': REVIEW_CURRENCY,
                     'price_configured': os.getenv(PRICE_ENV['verified_reviews'], '').startswith('price_')},
            'subscription': {'status': account.get('subscription_status') or 'none', 'subscribed': is_subscribed(account),
                             'activated_at': account.get('activated_at'), 'has_customer': bool(account.get('stripe_customer_id')),
                             'subscription_id': account.get('stripe_subscription_id'), 'billing_source': binding['source'] if binding else None,
                             'current_period_end': account.get('current_period_end'), 'cancel_at_period_end': account.get('cancel_at_period_end', False)},
            'billing_enabled': os.getenv('VERIFY_ENABLE_BILLING') == '1',
            'reviews': {'verified': verified, 'blocked': blocked, 'total': len(receipts)},
            'outcomes': counts,
            # Local estimate from signed receipts: metered but not yet on a finalized invoice.
            'estimated_current_amount': counts['metered'] * REVIEW_UNIT_AMOUNT,
            'authorized_amount': (counts['authorized'] + counts['pending']) * REVIEW_UNIT_AMOUNT,
            'charges_avoided_amount': blocked * REVIEW_UNIT_AMOUNT,
            'upcoming_invoice': upcoming,
            'currency': REVIEW_CURRENCY,
        }

    @api.get('/billing/invoices')
    async def billing_invoices(user=Depends(require_role("viewer"))):
        org_id = user['org_id']
        account = await get_billing_account(db, org_id)
        if account and account.get('stripe_customer_id'):
            try:
                stripe, key = stripe_client()
                listing = await asyncio.to_thread(stripe.Invoice.list, api_key=key, customer=account['stripe_customer_id'], limit=24)
                for inv in _get(listing, 'data', []) or []:
                    # Defense in depth: only the org's own customer.
                    if _ref_id(_get(inv, 'customer')) == account['stripe_customer_id']:
                        await store_invoice(db, inv, org_id)
            except HTTPException:
                pass
            except Exception as e:
                logger.warning('Stripe invoice listing failed; serving stored invoices: %s', type(e).__name__)
        rows = await db.stripe_invoices.find({'org_id': org_id}, {'_id': 0}).sort('created', -1).to_list(100)
        return {'invoices': [r for r in rows if r.get('status') in FINALIZED_INVOICE_STATES],
                'drafts': [r for r in rows if r.get('status') == 'draft']}

    @api.post('/billing/portal')
    async def billing_portal(user=Depends(require_role("admin"))):
        stripe, key = stripe_client()
        account = await get_billing_account(db, user['org_id'])
        if not account or not account.get('stripe_customer_id'):
            raise HTTPException(409, 'No Stripe customer for this organization yet. Subscribe first.')
        params = dict(api_key=key, customer=account['stripe_customer_id'], return_url=f'{return_origin()}/console/billing')
        if os.getenv('STRIPE_PORTAL_CONFIGURATION_ID', '').startswith('bpc_'):
            params['configuration'] = os.environ['STRIPE_PORTAL_CONFIGURATION_ID']
        try:
            session = await asyncio.to_thread(stripe.billing_portal.Session.create, **params)
        except stripe.InvalidRequestError as e:
            logger.warning('Stripe billing portal unavailable: %s', getattr(e, 'user_message', None) or type(e).__name__)
            raise HTTPException(503, 'Stripe Customer Portal is not configured. Save a portal configuration in the Stripe Dashboard (test mode).')
        except stripe.StripeError:
            raise HTTPException(502, 'Stripe Customer Portal unavailable.')
        return {'url': session.url}

    async def _sync_subscription(stripe, key, subscription_id: str):
        account = await db.billing_accounts.find_one({'growth_subscription_id': subscription_id}, {'_id': 0})
        if account:
            sub = await asyncio.to_thread(stripe.Subscription.retrieve, subscription_id, api_key=key)
            if _ref_id(_get(sub, 'customer')) == account.get('stripe_customer_id'):
                await db.billing_accounts.update_one({'org_id': account['org_id'], 'growth_subscription_id': subscription_id},
                                                     {'$set': {'growth_status': _get(sub, 'status'), 'updated_at': time.time()}})
            return
        account = await db.billing_accounts.find_one({'stripe_subscription_id': subscription_id}, {'_id': 0})
        if not account:
            return
        sub = await asyncio.to_thread(stripe.Subscription.retrieve, subscription_id, api_key=key)
        if _ref_id(_get(sub, 'customer')) != account.get('stripe_customer_id'):
            return
        items = _get(_get(sub, 'items', {}), 'data', []) or []
        period_end = _get(sub, 'current_period_end') or next((_get(i, 'current_period_end') for i in items if _get(i, 'current_period_end')), None)
        await db.billing_accounts.update_one({'org_id': account['org_id'], 'stripe_subscription_id': subscription_id},
                                             {'$set': {'subscription_status': _get(sub, 'status'), 'current_period_end': period_end,
                                                       'cancel_at_period_end': bool(_get(sub, 'cancel_at_period_end', False)),
                                                       'updated_at': time.time()}})

    @api.post('/webhook/stripe')
    async def webhook(request: Request):
        stripe, key = stripe_client()
        # Platform endpoint secret, plus an optional separate Connect endpoint secret.
        secrets_ = [s for s in (os.getenv('STRIPE_WEBHOOK_SECRET', ''), os.getenv('STRIPE_CONNECT_WEBHOOK_SECRET', '')) if s]
        if not secrets_:
            raise HTTPException(503, 'Stripe webhook not configured.')
        raw, sig = await request.body(), request.headers.get('stripe-signature', '')
        event = None
        for secret in secrets_:
            try:
                event = stripe.Webhook.construct_event(raw, sig, secret)
                break
            except (ValueError, stripe.SignatureVerificationError):
                continue
        if event is None:
            raise HTTPException(400, 'Invalid Stripe signature.')
        if event.get('livemode'):
            raise HTTPException(400, 'Live events not accepted.')
        # Deduplicate: handlers are idempotent, but skip events already processed.
        if await db.stripe_events.find_one({'_id': event['id']}, {'_id': 1}):
            return {'ok': True, 'duplicate': True}
        await process_event(stripe, key, event)
        await db.stripe_events.update_one({'_id': event['id']}, {'$set': {'type': event['type'], 'account': event.get('account'), 'processed_at': time.time()}}, upsert=True)
        return {'ok': True}

    async def process_event(stripe, key, event):
        obj = event['data']['object']
        etype = event['type']
        handled = False
        for handler in EVENT_HANDLERS:
            handled = await handler(db, stripe, key, event) or handled
        if handled:
            return
        if etype in ('checkout.session.completed', 'checkout.session.expired'):
            # Retrieve current state to avoid stale checkout events overwriting newer state.
            session = await asyncio.to_thread(stripe.checkout.Session.retrieve, obj['id'], api_key=key)
            record = await db.payment_transactions.find_one({'provider': 'stripe', 'session_id': session.id}, {'_id': 0})
            # Only update checkouts we created; ownership is the org_id stored at creation.
            if record and not checkout_is_final(record):
                update = await reconcile_session(stripe, key, session, record)
                await apply_reconciliation(db, record, update)
        elif etype in SUBSCRIPTION_EVENTS:
            await _sync_subscription(stripe, key, obj['id'])
        elif etype in INVOICE_EVENTS:
            # Audit trail of raw events (idempotent on event id).
            await db.stripe_invoice_events.update_one({'_id': event['id']}, {'$set': {'invoice_id': obj['id'], 'customer_id': obj.get('customer'), 'event_type': etype, 'amount_paid': obj.get('amount_paid', 0), 'currency': obj.get('currency')}}, upsert=True)
            account = await db.billing_accounts.find_one({'stripe_customer_id': obj.get('customer')}, {'_id': 0, 'org_id': 1})
            if account:
                # Re-read so out-of-order events cannot regress invoice state.
                inv = await asyncio.to_thread(stripe.Invoice.retrieve, obj['id'], api_key=key)
                await store_invoice(db, inv, account['org_id'])
                if etype == 'invoice.payment_failed':
                    logger.warning('Stripe invoice payment failed org=%s invoice=%s', account['org_id'], obj['id'])
