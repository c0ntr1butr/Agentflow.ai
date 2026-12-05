"""Payments & Finance: Stripe Connect merchants, deterministic payment governance,
signed financial authorization receipts, approvals, Stripe-hosted Checkout,
reconciliation and authorized enterprise invoicing (Stripe sandbox only).

No model or agent can create, approve or execute a payment: every step is an
authenticated human request evaluated by deterministic policy code here.
"""
import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from stripe_payments import (EVENT_HANDLERS, _get, _ref_id, ensure_customer, get_billing_account, return_origin,
                             store_invoice, stripe_client)
from verify import digest, sign

log = logging.getLogger('agentflow.finance')

# Two-decimal currencies only (amounts are integer minor units).
SUPPORTED_CURRENCIES = {'usd', 'eur', 'gbp', 'cad', 'aud', 'sgd', 'inr'}
MIN_AMOUNT = 50  # Stripe minimum charge is ~0.50 in most currencies
DEFAULT_POLICY = {
    'allowed_currencies': ['usd'],
    'max_single_amount': 50_000,     # 500.00
    'daily_limit': 200_000,          # 2,000.00 per currency per 24h
    'monthly_limit': 1_000_000,      # 10,000.00 per currency per 30d
    'dual_control': False,           # if true, approver must differ from requester
    'preauthorized': [],             # [{id, merchant_id, currency, max_amount, expires_at}]
}
COUNTED = {'pending_approval', 'authorized', 'pending', 'paid', 'transferred'}
DUPLICATE_WINDOW_S = 600


# ------------------------------------------------------------------ models
class MerchantIn(BaseModel):
    display_name: str = Field(min_length=2, max_length=80)
    email: Optional[str] = Field(default=None, max_length=200, pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
    country: str = Field(default='', max_length=2)


class PreAuthIn(BaseModel):
    id: Optional[str] = None
    merchant_id: str = Field(min_length=1, max_length=64)
    currency: str = Field(min_length=3, max_length=3)
    max_amount: int = Field(gt=0)
    expires_at: float


class PolicyIn(BaseModel):
    allowed_currencies: List[str] = Field(min_length=1, max_length=7)
    max_single_amount: int = Field(ge=MIN_AMOUNT, le=100_000_000)
    daily_limit: int = Field(ge=MIN_AMOUNT, le=1_000_000_000)
    monthly_limit: int = Field(ge=MIN_AMOUNT, le=10_000_000_000)
    dual_control: bool = False
    preauthorized: List[PreAuthIn] = Field(default_factory=list, max_length=50)


class PaymentIn(BaseModel):
    merchant_id: str = Field(min_length=1, max_length=64)
    amount: int = Field(gt=0, le=100_000_000)  # minor units
    currency: str = Field(min_length=3, max_length=3)
    purpose: str = Field(min_length=3, max_length=200)
    idempotency_key: str = Field(min_length=8, max_length=80, pattern=r'^[A-Za-z0-9_\-]+$')


class DecisionIn(BaseModel):
    note: Optional[str] = Field(default='', max_length=300)


class InvoiceItemIn(BaseModel):
    description: str = Field(min_length=2, max_length=200)
    amount: int = Field(gt=0, le=100_000_000)


class InvoiceIn(BaseModel):
    org_id: str = Field(min_length=1, max_length=64)
    currency: str = Field(min_length=3, max_length=3)
    items: List[InvoiceItemIn] = Field(min_length=1, max_length=20)
    days_until_due: int = Field(default=30, ge=1, le=90)
    memo: Optional[str] = Field(default='', max_length=500)
    finalize: bool = False
    idempotency_key: str = Field(min_length=8, max_length=80, pattern=r'^[A-Za-z0-9_\-]+$')


# ------------------------------------------------------------------ pure helpers (unit-tested)
def merchant_verification(account, merchant: dict) -> list:
    """Return the reasons a connected account cannot receive payments ([] = verified)."""
    reasons = []
    meta = _get(account, 'metadata', {})
    if _get(account, 'id') != merchant.get('stripe_account_id'):
        reasons.append('account_mismatch')
    if _get(meta, 'org_id') != merchant.get('org_id') or _get(meta, 'merchant_id') != merchant.get('id'):
        reasons.append('ownership_mismatch')
    if not _get(account, 'details_submitted'):
        reasons.append('onboarding_incomplete')
    if not _get(account, 'charges_enabled'):
        reasons.append('charges_disabled')
    caps = _get(account, 'capabilities', {})
    if _get(caps, 'card_payments') != 'active':
        reasons.append('card_payments_inactive')
    if _get(caps, 'transfers') != 'active':
        reasons.append('transfers_inactive')
    if _get(_get(account, 'requirements', {}), 'disabled_reason'):
        reasons.append('account_restricted')
    return reasons


def merchant_snapshot(account) -> dict:
    caps = _get(account, 'capabilities', {})
    return {'charges_enabled': bool(_get(account, 'charges_enabled')), 'payouts_enabled': bool(_get(account, 'payouts_enabled')),
            'details_submitted': bool(_get(account, 'details_submitted')),
            'capabilities': {'card_payments': _get(caps, 'card_payments'), 'transfers': _get(caps, 'transfers')},
            'default_currency': _get(account, 'default_currency'), 'country': _get(account, 'country'),
            'disabled_reason': _get(_get(account, 'requirements', {}), 'disabled_reason'),
            'currently_due': len(_get(_get(account, 'requirements', {}), 'currently_due', []) or []), 'updated_at': time.time()}


def evaluate_payment(policy: dict, body: dict, spent_day: int, spent_month: int, now: float) -> dict:
    """Deterministic governance decision. Returns {decision, reasons, preauthorization_id}."""
    reasons = []
    cur = body['currency']
    if cur not in SUPPORTED_CURRENCIES:
        reasons.append('currency_not_supported')
    if cur not in policy['allowed_currencies']:
        reasons.append('currency_not_allowed_by_policy')
    if body['amount'] < MIN_AMOUNT:
        reasons.append('amount_below_minimum')
    if body['amount'] > policy['max_single_amount']:
        reasons.append('exceeds_single_payment_limit')
    if spent_day + body['amount'] > policy['daily_limit']:
        reasons.append('exceeds_daily_limit')
    if spent_month + body['amount'] > policy['monthly_limit']:
        reasons.append('exceeds_monthly_limit')
    if reasons:
        return {'decision': 'denied', 'reasons': reasons, 'preauthorization_id': None}
    for rule in policy.get('preauthorized', []):
        if rule['merchant_id'] == body['merchant_id'] and rule['currency'] == cur and body['amount'] <= rule['max_amount'] \
                and rule['expires_at'] > now:
            return {'decision': 'authorized', 'reasons': ['preauthorized_policy'], 'preauthorization_id': rule['id']}
    return {'decision': 'pending_approval', 'reasons': ['explicit_approval_required'], 'preauthorization_id': None}


def platform_fee(amount: int) -> int:
    bps = int(os.getenv('STRIPE_PLATFORM_FEE_BPS', '0') or 0)
    fixed = int(os.getenv('STRIPE_PLATFORM_FEE_FIXED', '0') or 0)
    if os.getenv('STRIPE_PLATFORM_FEE_ENABLED') != '1' or (bps <= 0 and fixed <= 0):
        return 0
    fee = amount * max(0, min(bps, 2000)) // 10_000 + max(0, fixed)
    return fee if 0 < fee < amount else 0


def receipt_valid(payload: dict, signature: str) -> bool:
    try:
        return bool(signature) and hmac.compare_digest(sign(payload), signature)
    except HTTPException:
        return False


def platform_admin(user: dict) -> bool:
    allowed = {e.strip().lower() for e in os.getenv('PLATFORM_ADMIN_EMAILS', '').split(',') if e.strip()}
    return bool(allowed) and (user.get('email') or '').lower() in allowed and user.get('role') in ('admin', 'owner')


def _public_payment(p: dict) -> dict:
    p = {k: v for k, v in p.items() if k != '_id'}
    p['receipt_signature_valid'] = receipt_valid(p.get('receipt', {}), p.get('signature', ''))
    if p.get('approval'):
        p['approval_signature_valid'] = receipt_valid(p['approval'], p.get('approval_signature', ''))
    return p


# ------------------------------------------------------------------ router
def build_finance_router(db, require_role):
    r = APIRouter(prefix='/finance', tags=['Payments & Finance'])

    async def get_policy(org_id):
        doc = await db.finance_policies.find_one({'org_id': org_id}, {'_id': 0}) or {}
        return {**DEFAULT_POLICY, **{k: v for k, v in doc.items() if k in DEFAULT_POLICY}}

    async def spent(org_id, currency, since):
        rows = await db.finance_payments.find({'org_id': org_id, 'currency': currency, 'status': {'$in': list(COUNTED)},
                                               'created_at': {'$gte': since}}, {'amount': 1}).to_list(10_000)
        return sum(x['amount'] for x in rows)

    async def history(pid, org_id, event, **extra):
        await db.finance_payments.update_one({'id': pid, 'org_id': org_id},
                                             {'$push': {'history': {'at': time.time(), 'event': event, **extra}}, '$set': {'updated_at': time.time()}})

    async def load_merchant(org_id, merchant_id):
        m = await db.merchants.find_one({'id': merchant_id, 'org_id': org_id}, {'_id': 0})
        if not m:
            raise HTTPException(404, 'Merchant not found.')
        return m

    async def live_verify_merchant(stripe, key, m):
        account = await asyncio.to_thread(stripe.Account.retrieve, m['stripe_account_id'], api_key=key)
        reasons = merchant_verification(account, m)
        snap = merchant_snapshot(account)
        await db.merchants.update_one({'id': m['id'], 'org_id': m['org_id']},
                                      {'$set': {**snap, 'status': 'active' if not reasons else ('onboarding' if 'onboarding_incomplete' in reasons else 'restricted'),
                                                'verification_reasons': reasons}})
        return reasons, snap

    # ---------------- merchants (Stripe Connect, Stripe-hosted onboarding)
    @r.get('/merchants')
    async def merchants(user=Depends(require_role('viewer'))):
        return await db.merchants.find({'org_id': user['org_id']}, {'_id': 0}).sort('created_at', -1).to_list(200)

    @r.post('/merchants')
    async def create_merchant(body: MerchantIn, user=Depends(require_role('admin'))):
        stripe, key = stripe_client()
        mid = 'mer_' + uuid.uuid4().hex[:20]
        country = (body.country or os.getenv('STRIPE_CONNECT_DEFAULT_COUNTRY', 'US')).upper()
        if not re.fullmatch(r'[A-Z]{2}', country):
            raise HTTPException(422, 'Country must be a 2-letter ISO code.')
        params = dict(api_key=key, type='express', country=country, business_profile={'name': body.display_name},
                      capabilities={'card_payments': {'requested': True}, 'transfers': {'requested': True}},
                      metadata={'org_id': user['org_id'], 'merchant_id': mid, 'app': 'agentflow'}, idempotency_key=f'agentflow-{mid}')
        if body.email:
            params['email'] = body.email
        try:
            account = await asyncio.to_thread(stripe.Account.create, **params)
        except stripe.StripeError as e:
            log.warning('Connect account creation failed: %s', getattr(e, 'user_message', None) or type(e).__name__)
            raise HTTPException(502, getattr(e, 'user_message', None) or 'Stripe Connect is unavailable. Is Connect enabled for this platform?')
        doc = {'id': mid, 'org_id': user['org_id'], 'stripe_account_id': account.id, 'display_name': body.display_name,
               'status': 'onboarding', 'created_by': user.get('id'), 'created_at': time.time(), **merchant_snapshot(account)}
        await db.merchants.insert_one(dict(doc))
        return doc

    @r.post('/merchants/{merchant_id}/onboarding-link')
    async def onboarding_link(merchant_id: str, user=Depends(require_role('admin'))):
        stripe, key = stripe_client()
        m = await load_merchant(user['org_id'], merchant_id)
        origin = return_origin()
        try:
            link = await asyncio.to_thread(stripe.AccountLink.create, api_key=key, account=m['stripe_account_id'], type='account_onboarding',
                                           refresh_url=f'{origin}/console/finance/merchants?refresh={merchant_id}',
                                           return_url=f'{origin}/console/finance/merchants?onboarded={merchant_id}')
        except stripe.StripeError as e:
            raise HTTPException(502, getattr(e, 'user_message', None) or 'Could not create Stripe onboarding link.')
        return {'url': link.url, 'expires_at': _get(link, 'expires_at')}

    @r.post('/merchants/{merchant_id}/refresh')
    async def refresh_merchant(merchant_id: str, user=Depends(require_role('viewer'))):
        stripe, key = stripe_client()
        m = await load_merchant(user['org_id'], merchant_id)
        reasons, snap = await live_verify_merchant(stripe, key, m)
        return {'verified': not reasons, 'reasons': reasons, **snap}

    # ---------------- governance policy
    @r.get('/policy')
    async def policy(user=Depends(require_role('viewer'))):
        return await get_policy(user['org_id'])

    @r.put('/policy')
    async def update_policy(body: PolicyIn, user=Depends(require_role('admin'))):
        currencies = sorted({c.lower() for c in body.allowed_currencies})
        if not set(currencies) <= SUPPORTED_CURRENCIES:
            raise HTTPException(422, f'Supported currencies: {", ".join(sorted(SUPPORTED_CURRENCIES))}.')
        if not body.max_single_amount <= body.daily_limit <= body.monthly_limit:
            raise HTTPException(422, 'Limits must satisfy single ≤ daily ≤ monthly.')
        rules, now = [], time.time()
        for rule in body.preauthorized:
            await load_merchant(user['org_id'], rule.merchant_id)
            cur = rule.currency.lower()
            if cur not in currencies or rule.max_amount > body.max_single_amount or not now < rule.expires_at <= now + 90 * 86400:
                raise HTTPException(422, 'Pre-authorizations need an allowed currency, an amount within the single-payment limit and an expiry within 90 days.')
            rules.append({'id': rule.id or 'pa_' + secrets.token_hex(6), 'merchant_id': rule.merchant_id, 'currency': cur,
                          'max_amount': rule.max_amount, 'expires_at': rule.expires_at})
        doc = {'allowed_currencies': currencies, 'max_single_amount': body.max_single_amount, 'daily_limit': body.daily_limit,
               'monthly_limit': body.monthly_limit, 'dual_control': body.dual_control, 'preauthorized': rules,
               'updated_by': user.get('id'), 'updated_at': now}
        await db.finance_policies.update_one({'org_id': user['org_id']}, {'$set': doc, '$setOnInsert': {'org_id': user['org_id']}}, upsert=True)
        return await get_policy(user['org_id'])

    # ---------------- payments
    @r.post('/payments')
    async def request_payment(body: PaymentIn, user=Depends(require_role('editor'))):
        org = user['org_id']
        req = {'merchant_id': body.merchant_id, 'amount': body.amount, 'currency': body.currency.lower(), 'purpose': body.purpose.strip()}
        existing = await db.finance_payments.find_one({'org_id': org, 'idempotency_key': body.idempotency_key}, {'_id': 0})
        if existing:
            if any(existing[k] != v for k, v in req.items()):
                raise HTTPException(409, 'Idempotency key already used with different payment details.')
            return _public_payment(existing)
        now = time.time()
        dup = await db.finance_payments.find_one({'org_id': org, **req, 'status': {'$in': list(COUNTED)}, 'created_at': {'$gte': now - DUPLICATE_WINDOW_S}}, {'id': 1})
        if dup:
            raise HTTPException(409, f"Possible duplicate of payment {dup['id']} created in the last 10 minutes.")
        m = await load_merchant(org, body.merchant_id)
        stripe, key = stripe_client()
        reasons, _ = await live_verify_merchant(stripe, key, m)
        policy_doc = await get_policy(org)
        decision = evaluate_payment(policy_doc, req, await spent(org, req['currency'], now - 86400), await spent(org, req['currency'], now - 30 * 86400), now) \
            if not reasons else {'decision': 'denied', 'reasons': ['merchant_not_verified'] + reasons, 'preauthorization_id': None}
        pid = 'pay_' + uuid.uuid4().hex[:24]
        receipt = {'type': 'financial_authorization', 'payment_id': pid, 'org_id': org, 'merchant_id': m['id'],
                   'stripe_account_id': m['stripe_account_id'], **{k: req[k] for k in ('amount', 'currency', 'purpose')},
                   'requested_by': user.get('id'), 'policy_digest': digest(policy_doc), 'decision': decision['decision'],
                   'reasons': decision['reasons'], 'preauthorization_id': decision['preauthorization_id'],
                   'application_fee_amount': platform_fee(req['amount']), 'created_at': now}
        doc = {'id': pid, 'org_id': org, **req, 'merchant_name': m['display_name'], 'stripe_account_id': m['stripe_account_id'],
               'idempotency_key': body.idempotency_key, 'requested_by': user.get('id'), 'requested_by_email': user.get('email'),
               'status': decision['decision'], 'reasons': decision['reasons'], 'receipt': receipt, 'signature': sign(receipt),
               'application_fee_amount': receipt['application_fee_amount'], 'created_at': now, 'updated_at': now,
               'history': [{'at': now, 'event': decision['decision'], 'by': user.get('id')}]}
        try:
            await db.finance_payments.insert_one(dict(doc))
        except Exception:  # unique (org_id, idempotency_key) race
            existing = await db.finance_payments.find_one({'org_id': org, 'idempotency_key': body.idempotency_key}, {'_id': 0})
            if existing:
                return _public_payment(existing)
            raise
        log.info('finance.payment.requested org=%s payment=%s decision=%s', org, pid, decision['decision'])
        return _public_payment(doc)

    @r.get('/payments')
    async def payments(user=Depends(require_role('viewer'))):
        rows = await db.finance_payments.find({'org_id': user['org_id']}, {'_id': 0}).sort('created_at', -1).to_list(200)
        return [_public_payment(p) for p in rows]

    async def load_payment(org, pid):
        p = await db.finance_payments.find_one({'id': pid, 'org_id': org}, {'_id': 0})
        if not p:
            raise HTTPException(404, 'Payment not found.')
        if not receipt_valid(p['receipt'], p['signature']) or p['receipt'].get('org_id') != org or p['receipt'].get('payment_id') != pid:
            raise HTTPException(403, 'Financial authorization receipt failed verification.')
        return p

    @r.post('/payments/{pid}/approve')
    async def approve(pid: str, body: DecisionIn, user=Depends(require_role('admin'))):
        org = user['org_id']
        p = await load_payment(org, pid)
        policy_doc = await get_policy(org)
        if policy_doc.get('dual_control') and p.get('requested_by') == user.get('id'):
            raise HTTPException(403, 'Dual control is enabled: a different admin must approve this payment.')
        approval = {'type': 'payment_approval', 'payment_id': pid, 'receipt_signature': p['signature'], 'decision': 'approved',
                    'approved_by': user.get('id'), 'note': body.note or '', 'approved_at': time.time()}
        res = await db.finance_payments.update_one({'id': pid, 'org_id': org, 'status': 'pending_approval'},
                                                   {'$set': {'status': 'authorized', 'approval': approval, 'approval_signature': sign(approval), 'updated_at': time.time()}})
        if not res.modified_count:
            raise HTTPException(409, 'Payment is not awaiting approval.')
        await history(pid, org, 'approved', by=user.get('id'))
        return _public_payment(await db.finance_payments.find_one({'id': pid, 'org_id': org}, {'_id': 0}))

    @r.post('/payments/{pid}/reject')
    async def reject(pid: str, body: DecisionIn, user=Depends(require_role('admin'))):
        org = user['org_id']
        await load_payment(org, pid)
        res = await db.finance_payments.update_one({'id': pid, 'org_id': org, 'status': {'$in': ['pending_approval', 'authorized']}},
                                                   {'$set': {'status': 'rejected', 'updated_at': time.time()}})
        if not res.modified_count:
            raise HTTPException(409, 'Payment can no longer be rejected.')
        await history(pid, org, 'rejected', by=user.get('id'), note=body.note or '')
        return _public_payment(await db.finance_payments.find_one({'id': pid, 'org_id': org}, {'_id': 0}))

    @r.post('/payments/{pid}/checkout')
    async def checkout(pid: str, user=Depends(require_role('editor'))):
        org = user['org_id']
        p = await load_payment(org, pid)
        if p['status'] == 'pending' and p.get('checkout_url') and (p.get('checkout_expires_at') or 0) > time.time() + 60:
            return {'url': p['checkout_url'], 'payment_id': pid}
        if p['status'] != 'authorized':
            raise HTTPException(409, f"Payment is {p['status']}; only authorized payments can be paid.")
        r_ = p['receipt']
        if r_['decision'] == 'pending_approval':
            if not p.get('approval') or not receipt_valid(p['approval'], p.get('approval_signature', '')) \
                    or p['approval'].get('receipt_signature') != p['signature']:
                raise HTTPException(403, 'Explicit approval missing or invalid.')
        elif r_['decision'] != 'authorized' or not r_.get('preauthorization_id'):
            raise HTTPException(403, 'No valid authorization for this payment.')
        stripe, key = stripe_client()
        m = await load_merchant(org, p['merchant_id'])
        if m['stripe_account_id'] != r_['stripe_account_id']:
            raise HTTPException(403, 'Merchant changed since authorization.')
        reasons, _ = await live_verify_merchant(stripe, key, m)
        if reasons:
            raise HTTPException(409, 'Merchant can no longer accept payments: ' + ', '.join(reasons))
        if r_['currency'] not in (await get_policy(org))['allowed_currencies']:
            raise HTTPException(403, 'Currency no longer allowed by policy.')
        customer = await ensure_customer(db, stripe, key, org)
        attempt = int(p.get('checkout_attempts', 0)) + 1
        origin = return_origin()
        pi_data = {'transfer_data': {'destination': r_['stripe_account_id']}, 'on_behalf_of': r_['stripe_account_id'],
                   'description': r_['purpose'][:200], 'metadata': {'finance_payment_id': pid, 'org_id': org}}
        if r_.get('application_fee_amount'):
            pi_data['application_fee_amount'] = r_['application_fee_amount']
        try:
            session = await asyncio.to_thread(
                stripe.checkout.Session.create, api_key=key, mode='payment', customer=customer, client_reference_id=pid,
                line_items=[{'quantity': 1, 'price_data': {'currency': r_['currency'], 'unit_amount': r_['amount'],
                                                           'product_data': {'name': f"{p['merchant_name']}: {r_['purpose']}"[:250]}}}],
                payment_intent_data=pi_data, metadata={'finance_payment_id': pid, 'org_id': org, 'receipt_digest': digest(r_)[:32]},
                # Collect the payer's real details on Stripe's page (saved to the org's Stripe customer).
                billing_address_collection='required', phone_number_collection={'enabled': True},
                customer_update={'name': 'auto', 'address': 'auto'},
                success_url=f'{origin}/console/finance/transactions?payment={pid}&checkout=success',
                cancel_url=f'{origin}/console/finance/transactions?payment={pid}&checkout=cancel',
                idempotency_key=f'agentflow-{pid}-checkout-{attempt}')
        except stripe.StripeError as e:
            log.warning('Finance checkout failed payment=%s: %s', pid, getattr(e, 'user_message', None) or type(e).__name__)
            raise HTTPException(502, getattr(e, 'user_message', None) or 'Stripe Checkout unavailable.')
        res = await db.finance_payments.update_one(
            {'id': pid, 'org_id': org, 'status': 'authorized'},
            {'$set': {'status': 'pending', 'checkout_session_id': session.id, 'checkout_url': session.url,
                      'checkout_expires_at': _get(session, 'expires_at'), 'checkout_attempts': attempt, 'stripe_customer_id': customer, 'updated_at': time.time()}})
        if not res.modified_count:
            raise HTTPException(409, 'Payment state changed; refresh and retry.')
        await history(pid, org, 'checkout_created', session=session.id, by=user.get('id'))
        return {'url': session.url, 'payment_id': pid}

    @r.get('/payments/{pid}')
    async def payment(pid: str, user=Depends(require_role('viewer'))):
        org = user['org_id']
        p = await load_payment(org, pid)
        if p['status'] in ('pending', 'paid', 'transferred', 'partially_refunded') and p.get('checkout_session_id'):
            try:
                stripe, key = stripe_client()
                await reconcile_payment(db, stripe, key, p)
            except HTTPException:
                pass
            except Exception as e:
                log.warning('Finance reconcile failed payment=%s: %s', pid, type(e).__name__)
        return _public_payment(await db.finance_payments.find_one({'id': pid, 'org_id': org}, {'_id': 0}))

    # ---------------- overview
    @r.get('/overview')
    async def overview(user=Depends(require_role('viewer'))):
        org = user['org_id']
        rows = await db.finance_payments.find({'org_id': org}, {'_id': 0, 'status': 1, 'amount': 1, 'currency': 1, 'application_fee_amount': 1, 'refunded_amount': 1}).to_list(10_000)
        by_status, totals = {}, {}
        for x in rows:
            by_status[x['status']] = by_status.get(x['status'], 0) + 1
            t = totals.setdefault(x['currency'], {'authorized': 0, 'pending': 0, 'settled': 0, 'refunded': 0, 'fees': 0})
            if x['status'] in ('authorized', 'pending_approval'): t['authorized'] += x['amount']
            if x['status'] == 'pending': t['pending'] += x['amount']
            if x['status'] in ('paid', 'transferred', 'partially_refunded'): t['settled'] += x['amount']; t['fees'] += x.get('application_fee_amount') or 0
            t['refunded'] += x.get('refunded_amount') or 0
        merchants_ = await db.merchants.find({'org_id': org}, {'_id': 0, 'status': 1}).to_list(500)
        account = await get_billing_account(db, org) or {}
        return {'payments': {'count': len(rows), 'by_status': by_status, 'totals': totals},
                'merchants': {'total': len(merchants_), 'active': sum(1 for x in merchants_ if x.get('status') == 'active')},
                'pending_approvals': by_status.get('pending_approval', 0),
                'plans': {'growth': account.get('growth_status') or 'none', 'verify': account.get('subscription_status') or 'none'},
                'platform_fee_enabled': platform_fee(10_000) > 0, 'platform_admin': platform_admin(user)}

    # ---------------- invoices (org-scoped list; platform-authorized creation)
    @r.get('/invoices')
    async def invoices(user=Depends(require_role('viewer'))):
        org = user['org_id']
        account = await get_billing_account(db, org)
        if account and account.get('stripe_customer_id'):
            try:
                stripe, key = stripe_client()
                listing = await asyncio.to_thread(stripe.Invoice.list, api_key=key, customer=account['stripe_customer_id'], limit=50)
                for inv in _get(listing, 'data', []) or []:
                    if _ref_id(_get(inv, 'customer')) == account['stripe_customer_id']:
                        await store_invoice(db, inv, org)
            except HTTPException:
                pass
            except Exception as e:
                log.warning('Invoice listing failed: %s', type(e).__name__)
        return await db.stripe_invoices.find({'org_id': org}, {'_id': 0}).sort('created', -1).to_list(200)

    @r.get('/platform/orgs')
    async def platform_orgs(user=Depends(require_role('admin'))):
        if not platform_admin(user):
            raise HTTPException(403, 'Platform billing administrators only.')
        return await db.orgs.find({}, {'_id': 0, 'id': 1, 'name': 1}).sort('name', 1).to_list(500)

    @r.post('/invoices')
    async def create_invoice(body: InvoiceIn, user=Depends(require_role('admin'))):
        """Enterprise custom invoicing: platform billing administrators only (PLATFORM_ADMIN_EMAILS)."""
        if not platform_admin(user):
            raise HTTPException(403, 'Platform billing administrators only.')
        cur = body.currency.lower()
        if cur not in SUPPORTED_CURRENCIES:
            raise HTTPException(422, 'Unsupported currency.')
        if not await db.orgs.find_one({'id': body.org_id}, {'_id': 1}):
            raise HTTPException(404, 'Organization not found.')
        done = await db.platform_invoice_requests.find_one({'_id': body.idempotency_key}, {'_id': 0})
        if done:
            return done['invoice']
        stripe, key = stripe_client()
        customer = await ensure_customer(db, stripe, key, body.org_id)
        k = body.idempotency_key
        try:
            inv = await asyncio.to_thread(stripe.Invoice.create, api_key=key, customer=customer, currency=cur, collection_method='send_invoice',
                                          days_until_due=body.days_until_due, auto_advance=False, description=body.memo or None,
                                          pending_invoice_items_behavior='exclude',
                                          metadata={'org_id': body.org_id, 'kind': 'enterprise_custom', 'created_by': user.get('id') or ''},
                                          idempotency_key=f'agentflow-inv-{k}')
            for i, item in enumerate(body.items):
                await asyncio.to_thread(stripe.InvoiceItem.create, api_key=key, customer=customer, invoice=inv.id, currency=cur,
                                        amount=item.amount, description=item.description, idempotency_key=f'agentflow-inv-{k}-item-{i}')
            if body.finalize:
                inv = await asyncio.to_thread(stripe.Invoice.finalize_invoice, inv.id, api_key=key, idempotency_key=f'agentflow-inv-{k}-final')
            else:
                inv = await asyncio.to_thread(stripe.Invoice.retrieve, inv.id, api_key=key)
        except stripe.StripeError as e:
            raise HTTPException(502, getattr(e, 'user_message', None) or 'Stripe invoice creation failed.')
        doc = await store_invoice(db, inv, body.org_id)
        await db.platform_invoice_requests.update_one({'_id': k}, {'$set': {'invoice': doc, 'by': user.get('id'), 'at': time.time()}}, upsert=True)
        log.info('finance.invoice.created org=%s invoice=%s by=%s', body.org_id, doc['id'], user.get('id'))
        return doc

    @r.post('/invoices/{invoice_id}/finalize')
    async def finalize_invoice(invoice_id: str, user=Depends(require_role('admin'))):
        if not platform_admin(user):
            raise HTTPException(403, 'Platform billing administrators only.')
        stored = await db.stripe_invoices.find_one({'_id': invoice_id}, {'_id': 0})
        if not stored or stored.get('kind') != 'enterprise_custom':
            raise HTTPException(404, 'Custom invoice not found.')
        stripe, key = stripe_client()
        try:
            inv = await asyncio.to_thread(stripe.Invoice.finalize_invoice, invoice_id, api_key=key, idempotency_key=f'agentflow-finalize-{invoice_id}')
        except stripe.StripeError as e:
            raise HTTPException(502, getattr(e, 'user_message', None) or 'Stripe invoice finalization failed.')
        return await store_invoice(db, inv, stored['org_id'])

    return r


# ------------------------------------------------------------------ reconciliation
def payer_details(session, charge) -> dict:
    """Payer identity as collected by Stripe Checkout (no full card data is ever available)."""
    cd = _get(session, 'customer_details', {}) or {}
    addr = _get(cd, 'address', {}) or {}
    card = _get(_get(charge, 'payment_method_details', {}), 'card', {}) or {}
    billing = _get(charge, 'billing_details', {}) or {}
    return {'name': _get(cd, 'name') or _get(billing, 'name'), 'email': _get(cd, 'email') or _get(billing, 'email'),
            'phone': _get(cd, 'phone') or _get(billing, 'phone'),
            'address': {k: _get(addr, k) for k in ('line1', 'line2', 'city', 'state', 'postal_code', 'country')} if addr else None,
            'card': {'brand': _get(card, 'brand'), 'last4': _get(card, 'last4'), 'country': _get(card, 'country')} if card else None}


async def reconcile_payment(db, stripe, key, p: dict):
    """Derive payment state from the live Checkout Session / PaymentIntent / Charge."""
    session = await asyncio.to_thread(stripe.checkout.Session.retrieve, p['checkout_session_id'], api_key=key,
                                      expand=['payment_intent', 'payment_intent.latest_charge', 'payment_intent.latest_charge.transfer'])
    meta = _get(session, 'metadata', {})
    update, event = {}, None
    if _get(meta, 'finance_payment_id') != p['id'] or _get(meta, 'org_id') != p['org_id']:
        log.error('finance.reconcile.metadata_mismatch payment=%s', p['id'])
        return
    if _get(session, 'status') == 'expired' and p['status'] == 'pending':
        update = {'status': 'authorized', 'checkout_url': None}; event = 'checkout_expired'
    elif _get(session, 'status') == 'complete' and _get(session, 'payment_status') == 'paid':
        pi = _get(session, 'payment_intent')
        charge = _get(pi, 'latest_charge')
        dest = _ref_id(_get(_get(pi, 'transfer_data', {}), 'destination'))
        if _get(session, 'amount_total') != p['amount'] or _get(session, 'currency') != p['currency'] or dest != p['stripe_account_id'] \
                or _get(pi, 'status') != 'succeeded':
            update = {'status': 'failed', 'failure_reason': 'reconciliation_mismatch'}; event = 'reconciliation_mismatch'
            log.error('finance.reconcile.amount_or_destination_mismatch payment=%s', p['id'])
        else:
            transfer_obj = _get(charge, 'transfer')
            transfer = _ref_id(transfer_obj)
            refunded = _get(charge, 'amount_refunded', 0) or 0
            update = {'payment_intent_id': _ref_id(pi), 'charge_id': _ref_id(charge), 'transfer_id': transfer,
                      'refunded_amount': refunded, 'paid_at': p.get('paid_at') or time.time(), 'payer': payer_details(session, charge)}
            if transfer_obj and not isinstance(transfer_obj, str):
                # Beneficiary credit as recorded by Stripe on the transfer to the connected account.
                if _ref_id(_get(transfer_obj, 'destination')) != p['stripe_account_id']:
                    update = {'status': 'failed', 'failure_reason': 'transfer_destination_mismatch'}; event = 'reconciliation_mismatch'
                    log.error('finance.reconcile.transfer_destination_mismatch payment=%s', p['id'])
                else:
                    update['beneficiary_credit'] = {
                        'merchant_id': p['merchant_id'], 'merchant_name': p.get('merchant_name'), 'stripe_account_id': p['stripe_account_id'],
                        'amount': _get(transfer_obj, 'amount'), 'currency': _get(transfer_obj, 'currency'),
                        'amount_reversed': _get(transfer_obj, 'amount_reversed', 0) or 0, 'transfer_id': transfer,
                        'destination_payment': _ref_id(_get(transfer_obj, 'destination_payment')),
                        'platform_fee': p['amount'] - (_get(transfer_obj, 'amount') or 0)}
            if 'status' not in update:
                status = 'refunded' if refunded >= p['amount'] else 'partially_refunded' if refunded else ('transferred' if transfer else 'paid')
                update['status'] = status
                event = status
    if update and (update.get('status') != p['status'] or any(p.get(k) != v for k, v in update.items() if k != 'paid_at')):
        update['updated_at'] = time.time()
        await db.finance_payments.update_one({'id': p['id'], 'org_id': p['org_id']},
                                             {'$set': update, '$push': {'history': {'at': time.time(), 'event': event}}})


async def handle_finance_event(db, stripe, key, event) -> bool:
    """Stripe webhook dispatch for finance objects. Returns True if the event was ours."""
    etype, obj = event['type'], event['data']['object']
    if etype.startswith('checkout.session.') and _get(_get(obj, 'metadata', {}), 'finance_payment_id'):
        p = await db.finance_payments.find_one({'id': obj['metadata']['finance_payment_id'], 'checkout_session_id': obj['id']}, {'_id': 0})
        if p:
            await reconcile_payment(db, stripe, key, p)
        return True
    if etype in ('payment_intent.payment_failed', 'payment_intent.succeeded') and _get(_get(obj, 'metadata', {}), 'finance_payment_id'):
        pid = obj['metadata']['finance_payment_id']
        if etype == 'payment_intent.payment_failed':
            err = _get(_get(obj, 'last_payment_error', {}), 'code') or 'payment_failed'
            await db.finance_payments.update_one({'id': pid, 'status': 'pending'},
                                                 {'$set': {'last_payment_error': err, 'updated_at': time.time()},
                                                  '$push': {'history': {'at': time.time(), 'event': 'payment_attempt_failed', 'code': err}}})
        else:
            p = await db.finance_payments.find_one({'id': pid}, {'_id': 0})
            if p and p.get('checkout_session_id'):
                await reconcile_payment(db, stripe, key, p)
        return True
    if etype in ('charge.refunded', 'charge.refund.updated', 'refund.created', 'refund.updated', 'charge.succeeded', 'charge.failed', 'transfer.created'):
        if etype == 'transfer.created':
            charge_id = _ref_id(_get(obj, 'source_transaction'))
        elif etype.startswith('refund') or etype == 'charge.refund.updated':
            charge_id = _ref_id(_get(obj, 'charge'))
        else:
            charge_id = obj.get('id')
        pi_id = _ref_id(_get(obj, 'payment_intent'))
        q = {'$or': [x for x in ({'charge_id': charge_id} if charge_id else None, {'payment_intent_id': pi_id} if pi_id else None) if x]}
        p = await db.finance_payments.find_one(q, {'_id': 0}) if q['$or'] else None
        if not p and etype in ('charge.succeeded', 'charge.failed') and _get(_get(obj, 'metadata', {}), 'finance_payment_id'):
            p = await db.finance_payments.find_one({'id': obj['metadata']['finance_payment_id']}, {'_id': 0})
        if p and p.get('checkout_session_id'):
            await reconcile_payment(db, stripe, key, p)
            if etype == 'charge.failed':
                await db.finance_payments.update_one({'id': p['id'], 'status': 'pending'}, {'$set': {'last_payment_error': _get(obj, 'failure_code') or 'charge_failed'}})
            return True
        return False
    if etype in ('account.updated', 'account.application.deauthorized', 'capability.updated'):
        acct = obj.get('id') if etype == 'account.updated' else (event.get('account') or _ref_id(_get(obj, 'account')))
        m = await db.merchants.find_one({'stripe_account_id': acct}, {'_id': 0})
        if m:
            if etype == 'account.application.deauthorized':
                await db.merchants.update_one({'id': m['id']}, {'$set': {'status': 'disconnected', 'updated_at': time.time()}})
            else:
                account = await asyncio.to_thread(stripe.Account.retrieve, acct, api_key=key)
                reasons = merchant_verification(account, m)
                await db.merchants.update_one({'id': m['id']}, {'$set': {**merchant_snapshot(account), 'verification_reasons': reasons,
                                                                         'status': 'active' if not reasons else ('onboarding' if 'onboarding_incomplete' in reasons else 'restricted')}})
        return True
    return False


EVENT_HANDLERS.append(handle_finance_event)
