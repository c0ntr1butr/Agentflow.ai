"""Live Stripe *sandbox* smoke test for AgentFlow.ai's billing configuration.

Run it with the same environment variables as the backend (test-mode key only):

    cd backend && set -a && . ./.env && set +a && .venv/bin/python scripts/stripe_sandbox_smoke.py

It makes real Stripe test-mode API calls, prints PASS/FAIL per check, and deletes
or voids every object it creates. It never prints secrets. It does not complete
payments: open the printed Checkout URLs and pay with test card 4242 4242 4242 4242
to exercise the full flow end to end.
"""
import os
import sys
import uuid

import stripe

results = []


def check(name, fn):
    try:
        detail = fn() or ''
        results.append((True, name, detail))
        print(f'PASS  {name}  {detail}')
    except Exception as e:  # noqa: BLE001
        msg = getattr(e, 'user_message', None) or str(e)
        results.append((False, name, msg))
        print(f'FAIL  {name}  {msg[:300]}')


key = os.getenv('STRIPE_SECRET_KEY', '')
if not key.startswith('sk_test_'):
    sys.exit('STRIPE_SECRET_KEY must be a Stripe sandbox secret key (sk_test_...).')
stripe.api_key = key
tag = 'agentflow-smoke-' + uuid.uuid4().hex[:8]
cleanup = []


LOOKUP = {'STRIPE_GROWTH_MONTHLY_PRICE_ID': 'agentflow_growth_monthly', 'STRIPE_GROWTH_ANNUAL_PRICE_ID': 'agentflow_growth_annual'}


def price_id(env):
    pid = os.getenv(env, '')
    if pid.startswith('price_'):
        return pid
    if env in LOOKUP:  # server creates these on first checkout if no env override
        found = stripe.Price.list(lookup_keys=[LOOKUP[env]], active=True, limit=1).data
        assert found, f'{env} not set and no price with lookup_key {LOOKUP[env]} yet (click Subscribe once to create it)'
        return found[0].id
    raise AssertionError(f'{env} not set')


def price(env, interval=None, metered=False, amount=None):
    def run():
        p = stripe.Price.retrieve(price_id(env))
        assert p.active, 'price inactive'
        assert p.recurring, 'price is not recurring'
        if interval:
            assert p.recurring.interval == interval, f'interval {p.recurring.interval} != {interval}'
        if metered:
            assert p.recurring.usage_type == 'metered', 'not metered'
            meter = stripe.billing.Meter.retrieve(p.recurring.meter)
            ev = os.getenv('VERIFY_STRIPE_METER_EVENT', '')
            assert meter.event_name == ev, f'meter event {meter.event_name} != VERIFY_STRIPE_METER_EVENT'
            assert meter.status == 'active' and meter.default_aggregation.formula == 'sum'
            assert meter.customer_mapping.event_payload_key == 'stripe_customer_id' and meter.value_settings.event_payload_key == 'value'
        if amount is not None:
            assert p.unit_amount == amount, f'unit_amount {p.unit_amount} != {amount}'
        return f'{p.currency} {p.unit_amount} / {p.recurring.interval}'
    return run


check('Growth monthly price ($1,499/mo)', price('STRIPE_GROWTH_MONTHLY_PRICE_ID', 'month', amount=149_900))
check('Growth annual price ($14,990/yr)', price('STRIPE_GROWTH_ANNUAL_PRICE_ID', 'year', amount=1_499_000))
check('Verify metered price ($5) + meter', price('STRIPE_REVIEW_PRICE_ID', metered=True, amount=500))

state = {}


def customer():
    c = stripe.Customer.create(name=tag, metadata={'org_id': tag, 'app': 'agentflow-smoke'})
    state['customer'] = c.id
    cleanup.append(lambda: stripe.Customer.delete(c.id))
    return c.id


check('Create customer', customer)

origin = os.getenv('STRIPE_RETURN_ORIGIN', 'http://localhost:3000').rstrip('/')


def growth_checkout():
    s = stripe.checkout.Session.create(mode='subscription', customer=state['customer'], payment_method_types=['card'],
                                       line_items=[{'price': price_id('STRIPE_GROWTH_MONTHLY_PRICE_ID'), 'quantity': 1}],
                                       success_url=f'{origin}/pricing/success?checkout_ref=smoke', cancel_url=f'{origin}/pricing',
                                       metadata={'checkout_ref': 'smoke', 'package_id': 'growth_monthly'})
    cleanup.append(lambda: stripe.checkout.Session.expire(s.id))
    return s.url[:60] + '…'


check('Growth Checkout session (subscription mode)', growth_checkout)


def portal():
    params = {'customer': state['customer'], 'return_url': f'{origin}/console/billing'}
    if os.getenv('STRIPE_PORTAL_CONFIGURATION_ID'):
        params['configuration'] = os.environ['STRIPE_PORTAL_CONFIGURATION_ID']
    return stripe.billing_portal.Session.create(**params).url[:50] + '…'


check('Customer Portal session', portal)


def invoice():
    inv = stripe.Invoice.create(customer=state['customer'], currency='usd', collection_method='send_invoice', days_until_due=30,
                                auto_advance=False, pending_invoice_items_behavior='exclude', metadata={'kind': 'enterprise_custom', 'org_id': tag})
    stripe.InvoiceItem.create(customer=state['customer'], invoice=inv.id, currency='usd', amount=100_000, description='Smoke test line')
    inv = stripe.Invoice.finalize_invoice(inv.id)
    cleanup.insert(0, lambda: stripe.Invoice.void_invoice(inv.id))
    assert inv.hosted_invoice_url and inv.invoice_pdf, 'missing hosted URL / PDF'
    return f'{inv.number} total={inv.total} hosted+pdf ok'


check('Custom invoice create + finalize (hosted page + PDF)', invoice)


def connect():
    acct = stripe.Account.create(type='express', country=os.getenv('STRIPE_CONNECT_DEFAULT_COUNTRY', 'US'),
                                 capabilities={'card_payments': {'requested': True}, 'transfers': {'requested': True}},
                                 metadata={'org_id': tag, 'merchant_id': 'smoke'})
    cleanup.append(lambda: stripe.Account.delete(acct.id))
    link = stripe.AccountLink.create(account=acct.id, type='account_onboarding', refresh_url=f'{origin}/console/finance/merchants',
                                     return_url=f'{origin}/console/finance/merchants')
    return f'{acct.id} onboarding link ok ({link.url[:40]}…)'


check('Stripe Connect Express account + hosted onboarding link', connect)


def webhooks():
    required = {'checkout.session.completed', 'checkout.session.expired', 'customer.subscription.updated', 'customer.subscription.deleted',
                'invoice.paid', 'invoice.payment_failed', 'invoice.finalized', 'charge.refunded', 'payment_intent.payment_failed', 'account.updated'}
    eps = [e for e in stripe.WebhookEndpoint.list(limit=100).auto_paging_iter() if e.url.rstrip('/').endswith('/api/webhook/stripe') and e.status == 'enabled']
    assert eps, 'no enabled endpoint ending in /api/webhook/stripe'
    enabled = set().union(*[set(e.enabled_events) for e in eps])
    missing = sorted(required - enabled) if '*' not in enabled else []
    assert not missing, 'missing events: ' + ', '.join(missing)
    return f'{len(eps)} endpoint(s)'


check('Webhook endpoint + events', webhooks)

for fn in cleanup:
    try:
        fn()
    except Exception:  # noqa: BLE001
        pass

failed = [r for r in results if not r[0]]
print(f'\n{len(results) - len(failed)}/{len(results)} checks passed')
sys.exit(1 if failed else 0)
