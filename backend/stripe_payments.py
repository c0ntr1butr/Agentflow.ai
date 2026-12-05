"""Stripe-only sandbox checkout. No agent receives payment credentials."""
import os
import secrets
import asyncio
from fastapi import HTTPException, Request, Depends
from pydantic import BaseModel
from typing import Literal, Optional

class CheckoutIn(BaseModel):
    package_id: Literal['growth_monthly', 'growth_annual', 'verified_reviews']
    origin_url: Optional[str] = None  # legacy UI compatibility; never trusted


def stripe_client():
    key = os.getenv('STRIPE_SECRET_KEY', '')
    if not key.startswith('sk_test_'):
        raise HTTPException(503, 'Configure a Stripe sandbox secret key.')
    import stripe
    return stripe, key


def register_stripe_routes(api, db, require_role):
    @api.post('/payments/checkout')
    async def checkout(body: CheckoutIn, user=Depends(require_role("admin"))):
        stripe, key = stripe_client()
        price = os.getenv({'growth_monthly':'STRIPE_GROWTH_MONTHLY_PRICE_ID', 'growth_annual':'STRIPE_GROWTH_ANNUAL_PRICE_ID', 'verified_reviews':'STRIPE_REVIEW_PRICE_ID'}[body.package_id], '')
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
        record = await db.payment_transactions.find_one({'checkout_ref':ref,'provider':'stripe','org_id':user['org_id']}, {'_id':0})
        if not record:
            raise HTTPException(404, 'Checkout not found.')
        return {k:record.get(k) for k in ('payment_status','amount_total','currency','package_id','provider')}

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
            state = 'failed' if session.status == 'expired' else ('paid' if session.payment_status == 'paid' else 'active' if session.status == 'complete' and session.payment_status == 'no_payment_required' else 'initiated')
            await db.payment_transactions.update_one({'provider':'stripe','session_id':session.id},{'$set':{'payment_status':state,'amount_total':session.amount_total,'currency':session.currency,'stripe_customer_id':session.customer,'stripe_subscription_id':session.subscription}})
        if event['type'] in ('invoice.paid','invoice.payment_failed'):
            # Store invoice events separately: replaying the same event is harmless.
            await db.stripe_invoice_events.update_one({'_id':event['id']},{'$set':{'invoice_id':obj['id'],'customer_id':obj.get('customer'),'event_type':event['type'],'amount_paid':obj.get('amount_paid',0),'currency':obj.get('currency')}},upsert=True)
        return {'ok':True}
