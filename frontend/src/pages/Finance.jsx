import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { CheckCircle2, CreditCard, ExternalLink, FileDown, Plus, RefreshCw, ShieldCheck, Store, XCircle } from "lucide-react";
import api, { formatErr } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { EmptyState, PageHeader, PageWrap, StatCard } from "@/components/ui-lib";

const money = (cents, cur = "usd") =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: (cur || "usd").toUpperCase() }).format((cents || 0) / 100);
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString() : "—");
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : "—");
const err = (e) => toast.error(formatErr(e?.response?.data?.detail));
const newKey = () => (window.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`).replace(/[^A-Za-z0-9_-]/g, "");
const useRole = () => {
  const { user } = useAuth();
  return { isAdmin: ["admin", "owner"].includes(user?.role), isEditor: ["editor", "admin", "owner"].includes(user?.role), user };
};

export const PAY_STATUS = {
  denied: ["Denied", "text-red-400 border-red-500/40"],
  pending_approval: ["Awaiting approval", "text-amber-300 border-amber-500/40"],
  authorized: ["Authorized", "text-cyan-300 border-cyan-500/40"],
  rejected: ["Rejected", "text-neutral-400 border-neutral-600/40"],
  pending: ["Pending (Checkout)", "text-amber-300 border-amber-500/40"],
  paid: ["Paid", "text-emerald-300 border-emerald-500/40"],
  transferred: ["Transferred", "text-emerald-300 border-emerald-500/40"],
  failed: ["Failed", "text-red-400 border-red-500/40"],
  refunded: ["Refunded", "text-violet-300 border-violet-500/40"],
  partially_refunded: ["Partially refunded", "text-violet-300 border-violet-500/40"],
};
function Pill({ status, map = PAY_STATUS }) {
  const [label, cls] = map[status] || [status || "unknown", "text-neutral-400 border-neutral-600/40"];
  return <span className={`text-[11px] font-mono-plex uppercase tracking-wider border rounded-full px-2 py-0.5 whitespace-nowrap ${cls}`}>{label}</span>;
}
const MERCHANT_STATUS = {
  active: ["Verified", "text-emerald-300 border-emerald-500/40"],
  onboarding: ["Onboarding", "text-amber-300 border-amber-500/40"],
  restricted: ["Restricted", "text-red-400 border-red-500/40"],
  disconnected: ["Disconnected", "text-neutral-400 border-neutral-600/40"],
};
const Field = ({ label, children }) => <label className="block text-xs text-neutral-400 space-y-1"><span>{label}</span>{children}</label>;
const inputCls = "bg-transparent border hairline rounded p-2 w-full text-sm text-neutral-100";

// ------------------------------------------------------------------ Overview
export function FinanceOverview() {
  const [d, setD] = useState(null);
  useEffect(() => { api.get("/finance/overview").then((r) => setD(r.data)).catch(err); }, []);
  const totals = Object.entries(d?.payments.totals || {});
  return (
    <PageWrap>
      <PageHeader eyebrow="PAYMENTS & FINANCE" title="Financial governance" subtitle="Deterministic authorization · signed receipts · Stripe-hosted Checkout · Stripe sandbox" />
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
        <StatCard label="Payments" value={d?.payments.count ?? "—"} hint="all requests" />
        <StatCard label="Awaiting approval" value={d?.pending_approvals ?? "—"} hint="explicit approval" accent="#fcd34d" />
        <StatCard label="Verified merchants" value={d ? `${d.merchants.active}/${d.merchants.total}` : "—"} hint="Stripe Connect" accent="#6ee7b7" />
        <StatCard label="Plans" value={d ? (d.plans.growth === "active" ? "Growth" : "Community") : "—"} hint={d ? `Verify: ${d.plans.verify}` : ""} />
      </div>
      <div className="surface border hairline rounded-xl p-5 mb-6">
        <h2 className="text-sm text-neutral-400 mb-3">Volume by currency</h2>
        {totals.length === 0 ? <p className="text-sm text-neutral-500">No payments yet.</p> : (
          <table className="w-full text-sm"><thead className="text-left text-neutral-500 text-xs uppercase font-mono-plex"><tr><th className="py-2">Currency</th><th>Authorized</th><th>Pending</th><th>Settled</th><th>Refunded</th><th>Platform fees</th></tr></thead>
            <tbody>{totals.map(([cur, t]) => <tr key={cur} className="border-t hairline font-mono-plex"><td className="py-2 uppercase">{cur}</td><td>{money(t.authorized, cur)}</td><td>{money(t.pending, cur)}</td><td>{money(t.settled, cur)}</td><td>{money(t.refunded, cur)}</td><td>{money(t.fees, cur)}</td></tr>)}</tbody></table>
        )}
      </div>
      <div className="grid md:grid-cols-3 gap-4">
        {[["/console/finance/pay", "Make a payment", "Request → policy → approval → Stripe Checkout"], ["/console/finance/merchants", "Connect a merchant", "Stripe-hosted Connect onboarding"], ["/console/finance/governance", "Payment governance", "Limits, currencies, pre-authorizations"]].map(([to, t, s]) => (
          <Link key={to} to={to} className="surface border hairline rounded-xl p-5 hover:border-cyan-500/40"><div className="font-display text-lg">{t}</div><div className="text-sm text-neutral-500 mt-1">{s}</div></Link>
        ))}
      </div>
    </PageWrap>
  );
}

// ------------------------------------------------------------------ Merchants
export function Merchants() {
  const { isAdmin } = useRole();
  const [params] = useSearchParams();
  const [rows, setRows] = useState([]), [form, setForm] = useState({ display_name: "", email: "", country: "" }), [busy, setBusy] = useState("");
  const load = useCallback(() => api.get("/finance/merchants").then((r) => setRows(r.data)).catch(err), []);
  const refresh = useCallback(async (id, quiet) => {
    try { const { data } = await api.post(`/finance/merchants/${id}/refresh`); if (!quiet) toast[data.verified ? "success" : "message"](data.verified ? "Merchant verified" : `Not yet verified: ${data.reasons.join(", ")}`); }
    catch (e) { if (!quiet) err(e); } finally { load(); }
  }, [load]);
  useEffect(() => { load(); const id = params.get("onboarded") || params.get("refresh"); if (id) refresh(id); }, [load, refresh, params]);
  const onboard = async (id) => { setBusy(id); try { const { data } = await api.post(`/finance/merchants/${id}/onboarding-link`); window.location.href = data.url; } catch (e) { err(e); setBusy(""); } };
  const create = async (e) => {
    e.preventDefault(); setBusy("create");
    try { const { data } = await api.post("/finance/merchants", { display_name: form.display_name, email: form.email || null, country: form.country }); toast.success("Connected account created"); setForm({ display_name: "", email: "", country: "" }); await load(); await onboard(data.id); }
    catch (e2) { err(e2); setBusy(""); }
  };
  return (
    <PageWrap>
      <PageHeader eyebrow="PAYMENTS & FINANCE" title="Connected merchants" subtitle="Stripe Connect Express accounts, onboarded through Stripe-hosted onboarding. Only verified accounts can receive payments." right={<button className="btn-secondary flex items-center gap-2" onClick={load}><RefreshCw size={14} /> Refresh</button>} />
      {isAdmin && (
        <form onSubmit={create} className="surface border hairline rounded-xl p-5 mb-6 grid md:grid-cols-4 gap-3 items-end">
          <Field label="Merchant name"><input required minLength={2} className={inputCls} value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} /></Field>
          <Field label="Merchant email (optional)"><input type="email" className={inputCls} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>
          <Field label="Country (ISO, optional)"><input maxLength={2} placeholder="US" className={inputCls} value={form.country} onChange={(e) => setForm({ ...form, country: e.target.value.toUpperCase() })} /></Field>
          <button disabled={!!busy} className="btn-primary flex items-center justify-center gap-2"><Plus size={14} /> {busy === "create" ? "Creating…" : "Add & onboard"}</button>
        </form>
      )}
      {rows.length === 0 ? <EmptyState title="No merchants yet" subtitle="Add a merchant, then complete Stripe-hosted onboarding (test mode accepts Stripe's test data)." /> : (
        <div className="surface border hairline rounded-xl overflow-x-auto">
          <table className="w-full text-sm"><thead className="text-left text-neutral-500 text-xs uppercase font-mono-plex"><tr><th className="p-3">Merchant</th><th className="p-3">Status</th><th className="p-3">Capabilities</th><th className="p-3">Account</th><th className="p-3">Actions</th></tr></thead>
            <tbody>{rows.map((m) => (
              <tr key={m.id} className="border-t hairline align-top">
                <td className="p-3">{m.display_name}<div className="text-xs text-neutral-500">{m.country} · {(m.default_currency || "").toUpperCase()}</div></td>
                <td className="p-3"><Pill status={m.status} map={MERCHANT_STATUS} />{m.verification_reasons?.length > 0 && <div className="text-xs text-neutral-500 mt-1 max-w-[14rem]">{m.verification_reasons.join(", ")}</div>}</td>
                <td className="p-3 text-xs font-mono-plex">charges {m.charges_enabled ? "✓" : "✗"} · payouts {m.payouts_enabled ? "✓" : "✗"}<div>card {m.capabilities?.card_payments || "—"} · transfers {m.capabilities?.transfers || "—"}</div></td>
                <td className="p-3 font-mono-plex text-xs">{m.stripe_account_id}</td>
                <td className="p-3"><div className="flex flex-wrap gap-2">
                  {m.status !== "active" && isAdmin && <button disabled={!!busy} className="btn-secondary text-xs" onClick={() => onboard(m.id)}>{busy === m.id ? "Opening…" : "Continue onboarding"}</button>}
                  <button className="btn-secondary text-xs" onClick={() => refresh(m.id)}>Verify</button>
                </div></td>
              </tr>))}</tbody></table>
        </div>
      )}
    </PageWrap>
  );
}

// ------------------------------------------------------------------ Make payment
export function MakePayment() {
  const { isEditor } = useRole();
  const [merchants, setMerchants] = useState([]), [policy, setPolicy] = useState(null);
  const [form, setForm] = useState({ merchant_id: "", amount: "", currency: "usd", purpose: "" }), [key, setKey] = useState(newKey());
  const [busy, setBusy] = useState(false), [result, setResult] = useState(null);
  useEffect(() => {
    api.get("/finance/merchants").then((r) => setMerchants(r.data.filter((m) => m.status === "active"))).catch(err);
    api.get("/finance/policy").then((r) => { setPolicy(r.data); setForm((f) => ({ ...f, currency: r.data.allowed_currencies[0] })); }).catch(err);
  }, []);
  const submit = async (e) => {
    e.preventDefault(); setBusy(true);
    const cents = Math.round(parseFloat(form.amount) * 100);
    try { const { data } = await api.post("/finance/payments", { ...form, amount: cents, idempotency_key: key }); setResult(data); setKey(newKey()); }
    catch (e2) { err(e2); } finally { setBusy(false); }
  };
  const checkout = async () => { setBusy(true); try { const { data } = await api.post(`/finance/payments/${result.id}/checkout`); window.location.href = data.url; } catch (e) { err(e); setBusy(false); } };
  return (
    <PageWrap>
      <PageHeader eyebrow="PAYMENTS & FINANCE" title="Make a payment" subtitle="Every request is checked against policy and signed before any money moves. Payment completes on Stripe-hosted Checkout." />
      {merchants.length === 0 && <div className="surface border border-amber-500/40 rounded-xl p-4 mb-4 text-sm text-amber-200">No verified merchants yet. <Link className="underline" to="/console/finance/merchants">Onboard a merchant</Link> first.</div>}
      <form onSubmit={submit} className="surface border hairline rounded-xl p-5 grid md:grid-cols-2 gap-4 mb-6" data-testid="finance-pay-form">
        <Field label="Merchant"><select required className={inputCls} value={form.merchant_id} onChange={(e) => setForm({ ...form, merchant_id: e.target.value })}><option value="" className="bg-neutral-900">Select a verified merchant</option>{merchants.map((m) => <option key={m.id} value={m.id} className="bg-neutral-900">{m.display_name}</option>)}</select></Field>
        <div className="grid grid-cols-3 gap-3">
          <div className="col-span-2"><Field label="Amount"><input required type="number" min="0.5" step="0.01" className={inputCls} value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></Field></div>
          <Field label="Currency"><select className={inputCls} value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value })}>{(policy?.allowed_currencies || ["usd"]).map((c) => <option key={c} value={c} className="bg-neutral-900">{c.toUpperCase()}</option>)}</select></Field>
        </div>
        <div className="md:col-span-2"><Field label="Purpose"><input required minLength={3} maxLength={200} className={inputCls} value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })} /></Field></div>
        <div className="md:col-span-2 flex flex-wrap items-center justify-between gap-3">
          <span className="text-xs text-neutral-500">{policy && <>Limits: {money(policy.max_single_amount)} per payment · {money(policy.daily_limit)}/day · {money(policy.monthly_limit)}/30 days</>}</span>
          <button disabled={busy || !isEditor} className="btn-primary flex items-center gap-2"><ShieldCheck size={14} /> {busy ? "Evaluating…" : "Submit for authorization"}</button>
        </div>
      </form>
      {result && (
        <div className="surface border hairline rounded-xl p-5" data-testid="finance-pay-result">
          <div className="flex flex-wrap justify-between gap-3"><strong>{result.merchant_name} · {money(result.amount, result.currency)}</strong><Pill status={result.status} /></div>
          <p className="text-sm text-neutral-400 mt-2">Policy: {result.reasons.join(", ")} · receipt signature {result.receipt_signature_valid ? <span className="text-emerald-300">valid</span> : <span className="text-red-400">invalid</span>}</p>
          {result.status === "authorized" && <button disabled={busy} onClick={checkout} className="btn-primary mt-4 flex items-center gap-2"><CreditCard size={14} /> Pay with Stripe Checkout</button>}
          {result.status === "pending_approval" && <p className="text-sm text-amber-200 mt-3">An admin must approve this payment in <Link className="underline" to="/console/finance/transactions">Transactions</Link>.</p>}
          <details className="text-xs text-neutral-400 mt-3"><summary className="cursor-pointer">Signed financial authorization receipt</summary><pre className="whitespace-pre-wrap break-all">{JSON.stringify({ receipt: result.receipt, signature: result.signature }, null, 2)}</pre></details>
        </div>
      )}
    </PageWrap>
  );
}

// ------------------------------------------------------------------ Governance
export function PaymentGovernance() {
  const { isAdmin } = useRole();
  const [p, setP] = useState(null), [merchants, setMerchants] = useState([]), [busy, setBusy] = useState(false);
  const [rule, setRule] = useState({ merchant_id: "", currency: "usd", max: "", days: 30 });
  const load = () => { api.get("/finance/policy").then((r) => setP(r.data)).catch(err); api.get("/finance/merchants").then((r) => setMerchants(r.data)).catch(() => {}); };
  useEffect(load, []);
  if (!p) return <PageWrap><PageHeader eyebrow="PAYMENTS & FINANCE" title="Payment governance" /></PageWrap>;
  const set = (k, v) => setP({ ...p, [k]: v });
  const save = async (next = p) => {
    setBusy(true);
    try { const { data } = await api.put("/finance/policy", { ...next, allowed_currencies: next.allowed_currencies }); setP(data); toast.success("Policy saved"); }
    catch (e) { err(e); } finally { setBusy(false); }
  };
  const addRule = () => save({ ...p, preauthorized: [...p.preauthorized, { merchant_id: rule.merchant_id, currency: rule.currency, max_amount: Math.round(parseFloat(rule.max) * 100), expires_at: Date.now() / 1000 + Number(rule.days) * 86400 }] });
  const mname = (id) => merchants.find((m) => m.id === id)?.display_name || id;
  const majors = (k) => (p[k] / 100).toString();
  return (
    <PageWrap>
      <PageHeader eyebrow="PAYMENTS & FINANCE" title="Payment governance" subtitle="Deterministic rules evaluated before every payment. Payments always need explicit approval unless a valid pre-authorization matches." />
      <div className="surface border hairline rounded-xl p-5 mb-6 grid md:grid-cols-4 gap-4">
        {[["max_single_amount", "Max per payment"], ["daily_limit", "Daily limit (per currency)"], ["monthly_limit", "30-day limit (per currency)"]].map(([k, l]) => (
          <Field key={k} label={l}><input disabled={!isAdmin} type="number" min="0.5" step="0.01" className={inputCls} value={majors(k)} onChange={(e) => set(k, Math.round(parseFloat(e.target.value || "0") * 100))} /></Field>
        ))}
        <Field label="Allowed currencies (comma separated)"><input disabled={!isAdmin} className={inputCls} value={p.allowed_currencies.join(",")} onChange={(e) => set("allowed_currencies", e.target.value.split(",").map((x) => x.trim().toLowerCase()).filter(Boolean))} /></Field>
        <label className="flex items-center gap-2 text-sm text-neutral-300 md:col-span-3"><input disabled={!isAdmin} type="checkbox" checked={p.dual_control} onChange={(e) => set("dual_control", e.target.checked)} /> Dual control: approver must be a different admin than the requester</label>
        {isAdmin && <button disabled={busy} onClick={() => save()} className="btn-primary">{busy ? "Saving…" : "Save policy"}</button>}
      </div>
      <h2 className="text-lg mb-3">Pre-authorizations</h2>
      <div className="surface border hairline rounded-xl p-5 mb-4">
        {p.preauthorized.length === 0 ? <p className="text-sm text-neutral-500">None. Every payment requires explicit admin approval.</p> : p.preauthorized.map((r) => (
          <div key={r.id} className="flex flex-wrap justify-between items-center gap-3 border-b hairline py-2 text-sm last:border-0">
            <span>{mname(r.merchant_id)} · up to {money(r.max_amount, r.currency)} · expires {day(r.expires_at)}</span>
            {isAdmin && <button className="text-red-400 text-xs" onClick={() => save({ ...p, preauthorized: p.preauthorized.filter((x) => x.id !== r.id) })}>Remove</button>}
          </div>
        ))}
      </div>
      {isAdmin && (
        <div className="surface border hairline rounded-xl p-5 grid md:grid-cols-5 gap-3 items-end">
          <Field label="Merchant"><select className={inputCls} value={rule.merchant_id} onChange={(e) => setRule({ ...rule, merchant_id: e.target.value })}><option value="" className="bg-neutral-900">Select</option>{merchants.map((m) => <option key={m.id} value={m.id} className="bg-neutral-900">{m.display_name}</option>)}</select></Field>
          <Field label="Currency"><select className={inputCls} value={rule.currency} onChange={(e) => setRule({ ...rule, currency: e.target.value })}>{p.allowed_currencies.map((c) => <option key={c} className="bg-neutral-900">{c}</option>)}</select></Field>
          <Field label="Max amount"><input type="number" min="0.5" step="0.01" className={inputCls} value={rule.max} onChange={(e) => setRule({ ...rule, max: e.target.value })} /></Field>
          <Field label="Valid for (days, ≤90)"><input type="number" min="1" max="90" className={inputCls} value={rule.days} onChange={(e) => setRule({ ...rule, days: e.target.value })} /></Field>
          <button disabled={busy || !rule.merchant_id || !rule.max} onClick={addRule} className="btn-secondary">Add pre-authorization</button>
        </div>
      )}
    </PageWrap>
  );
}

// ------------------------------------------------------------------ Transactions
export function Transactions() {
  const { isAdmin, isEditor } = useRole();
  const [params, setParams] = useSearchParams();
  const [rows, setRows] = useState([]), [busy, setBusy] = useState("");
  const load = useCallback(() => api.get("/finance/payments").then((r) => setRows(r.data)).catch(err), []);
  useEffect(() => {
    const pid = params.get("payment");
    if (pid) {
      api.get(`/finance/payments/${pid}`).then(({ data }) => {
        if (params.get("checkout") === "success") toast[["paid", "transferred"].includes(data.status) ? "success" : "message"](["paid", "transferred"].includes(data.status) ? "Payment confirmed by Stripe" : "Waiting for Stripe confirmation. Refresh in a moment.");
        setParams({}, { replace: true }); load();
      }).catch(err);
    } else load();
  }, [load, params, setParams]);
  const act = async (id, action) => {
    setBusy(id + action);
    try {
      if (action === "checkout") { const { data } = await api.post(`/finance/payments/${id}/checkout`); window.location.href = data.url; return; }
      if (action === "refresh") await api.get(`/finance/payments/${id}`);
      else await api.post(`/finance/payments/${id}/${action}`, { note: "" });
      toast.success("Updated");
    } catch (e) { err(e); } finally { setBusy(""); load(); }
  };
  return (
    <PageWrap>
      <PageHeader eyebrow="PAYMENTS & FINANCE" title="Transactions" subtitle="Authorized → pending → paid → transferred, with failures and refunds reconciled from Stripe." right={<button className="btn-secondary flex items-center gap-2" onClick={load}><RefreshCw size={14} /> Refresh</button>} />
      {rows.length === 0 ? <EmptyState title="No payments yet" action={<Link to="/console/finance/pay" className="btn-primary">Make a payment</Link>} /> : (
        <div className="surface border hairline rounded-xl overflow-x-auto">
          <table className="w-full text-sm"><thead className="text-left text-neutral-500 text-xs uppercase font-mono-plex"><tr><th className="p-3">Payment</th><th className="p-3">Payer</th><th className="p-3">Beneficiary</th><th className="p-3">Amount</th><th className="p-3">Status</th><th className="p-3">Receipt</th><th className="p-3">Actions</th></tr></thead>
            <tbody>{rows.map((p) => (
              <tr key={p.id} className="border-t hairline align-top">
                <td className="p-3"><div className="font-mono-plex text-xs">{p.id}</div><div className="text-xs text-neutral-500">{p.purpose}</div><div className="text-xs text-neutral-600">{when(p.created_at)} · {p.requested_by_email}</div></td>
                <td className="p-3 text-xs">{p.payer ? <>
                  <div className="text-sm text-neutral-200">{p.payer.name || "—"}</div>
                  <div className="text-neutral-400">{p.payer.email}{p.payer.phone && <> · {p.payer.phone}</>}</div>
                  {p.payer.address && <div className="text-neutral-500">{[p.payer.address.line1, p.payer.address.city, p.payer.address.postal_code, p.payer.address.country].filter(Boolean).join(", ")}</div>}
                  {p.payer.card && <div className="text-neutral-500 font-mono-plex">{(p.payer.card.brand || "card").toUpperCase()} •••• {p.payer.card.last4}</div>}
                </> : <span className="text-neutral-600">Collected at Checkout</span>}</td>
                <td className="p-3">{p.merchant_name}
                  {p.beneficiary_credit ? <div className="text-xs mt-1">
                    <div className="text-emerald-300">Credited {money(p.beneficiary_credit.amount, p.beneficiary_credit.currency)}</div>
                    {p.beneficiary_credit.platform_fee > 0 && <div className="text-neutral-500">platform fee {money(p.beneficiary_credit.platform_fee, p.beneficiary_credit.currency)}</div>}
                    {p.beneficiary_credit.amount_reversed > 0 && <div className="text-violet-300">reversed {money(p.beneficiary_credit.amount_reversed, p.beneficiary_credit.currency)}</div>}
                    <div className="text-neutral-600 font-mono-plex">{p.beneficiary_credit.transfer_id} → {p.beneficiary_credit.destination_payment}</div>
                  </div> : <div className="text-xs text-neutral-600 font-mono-plex">{p.stripe_account_id}</div>}
                </td>
                <td className="p-3 font-mono-plex">{money(p.amount, p.currency)}{p.application_fee_amount > 0 && <div className="text-xs text-neutral-500">fee {money(p.application_fee_amount, p.currency)}</div>}{p.refunded_amount > 0 && <div className="text-xs text-violet-300">refunded {money(p.refunded_amount, p.currency)}</div>}</td>
                <td className="p-3"><Pill status={p.status} /><div className="text-xs text-neutral-500 mt-1 max-w-[14rem]">{p.reasons?.join(", ")}{p.last_payment_error && ` · last attempt: ${p.last_payment_error}`}</div></td>
                <td className="p-3 text-xs">{p.receipt_signature_valid ? <span className="text-emerald-300 flex items-center gap-1"><CheckCircle2 size={12} /> signed</span> : <span className="text-red-400 flex items-center gap-1"><XCircle size={12} /> invalid</span>}
                  {p.approval && <div className={p.approval_signature_valid ? "text-emerald-300" : "text-red-400"}>approval {p.approval_signature_valid ? "signed" : "invalid"}</div>}
                  <details className="mt-1"><summary className="cursor-pointer text-neutral-500">details</summary><pre className="whitespace-pre-wrap break-all max-w-sm text-neutral-400">{JSON.stringify({ receipt: p.receipt, approval: p.approval, stripe: { checkout_session_id: p.checkout_session_id, payment_intent_id: p.payment_intent_id, charge_id: p.charge_id, transfer_id: p.transfer_id }, beneficiary_credit: p.beneficiary_credit, history: p.history }, null, 2)}</pre></details></td>
                <td className="p-3"><div className="flex flex-wrap gap-2">
                  {p.status === "pending_approval" && isAdmin && <><button disabled={!!busy} className="btn-primary text-xs" onClick={() => act(p.id, "approve")}>Approve</button><button disabled={!!busy} className="btn-secondary text-xs" onClick={() => act(p.id, "reject")}>Reject</button></>}
                  {(p.status === "authorized" || p.status === "pending") && isEditor && <button disabled={!!busy} className="btn-primary text-xs flex items-center gap-1" onClick={() => act(p.id, "checkout")}><CreditCard size={12} /> {p.status === "pending" ? "Resume Checkout" : "Pay"}</button>}
                  {["pending", "paid", "transferred", "partially_refunded"].includes(p.status) && <button disabled={!!busy} className="btn-secondary text-xs" onClick={() => act(p.id, "refresh")}>Reconcile</button>}
                </div></td>
              </tr>))}</tbody></table>
        </div>
      )}
    </PageWrap>
  );
}

// ------------------------------------------------------------------ Invoices
const INV = { paid: ["Paid", "text-emerald-300 border-emerald-500/40"], open: ["Open", "text-amber-300 border-amber-500/40"], draft: ["Draft", "text-neutral-400 border-neutral-600/40"], uncollectible: ["Uncollectible", "text-red-400 border-red-500/40"], void: ["Void", "text-neutral-500 border-neutral-700/40"] };

export function FinanceInvoices() {
  const [rows, setRows] = useState([]), [admin, setAdmin] = useState(false), [orgs, setOrgs] = useState([]), [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ org_id: "", currency: "usd", description: "", amount: "", days: 30, memo: "", finalize: true });
  const load = useCallback(() => api.get("/finance/invoices").then((r) => setRows(r.data)).catch(err), []);
  useEffect(() => {
    load();
    api.get("/finance/overview").then((r) => { if (r.data.platform_admin) { setAdmin(true); api.get("/finance/platform/orgs").then((o) => setOrgs(o.data)).catch(() => {}); } }).catch(() => {});
  }, [load]);
  const create = async (e) => {
    e.preventDefault(); setBusy(true);
    try {
      await api.post("/finance/invoices", { org_id: form.org_id, currency: form.currency, days_until_due: Number(form.days), memo: form.memo, finalize: form.finalize, items: [{ description: form.description, amount: Math.round(parseFloat(form.amount) * 100) }], idempotency_key: newKey() });
      toast.success("Stripe invoice created"); load();
    } catch (e2) { err(e2); } finally { setBusy(false); }
  };
  const finalize = async (id) => { try { await api.post(`/finance/invoices/${id}/finalize`); toast.success("Invoice finalized"); load(); } catch (e) { err(e); } };
  const shown = useMemo(() => rows, [rows]);
  return (
    <PageWrap>
      <PageHeader eyebrow="PAYMENTS & FINANCE" title="Invoices" subtitle="Live from Stripe for your organization: subscriptions, metered usage and enterprise invoices." right={<button className="btn-secondary flex items-center gap-2" onClick={load}><RefreshCw size={14} /> Refresh</button>} />
      {admin && (
        <form onSubmit={create} className="surface border hairline rounded-xl p-5 mb-6 grid md:grid-cols-6 gap-3 items-end">
          <div className="md:col-span-6 text-xs text-cyan-300 font-mono-plex uppercase">Enterprise custom invoice · platform billing admin</div>
          <Field label="Organization"><select required className={inputCls} value={form.org_id} onChange={(e) => setForm({ ...form, org_id: e.target.value })}><option value="" className="bg-neutral-900">Select</option>{orgs.map((o) => <option key={o.id} value={o.id} className="bg-neutral-900">{o.name}</option>)}</select></Field>
          <div className="md:col-span-2"><Field label="Line item"><input required minLength={2} className={inputCls} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field></div>
          <Field label="Amount"><input required type="number" min="0.5" step="0.01" className={inputCls} value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></Field>
          <Field label="Currency / days due"><div className="flex gap-2"><input className={inputCls} value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value.toLowerCase() })} /><input type="number" min="1" max="90" className={inputCls} value={form.days} onChange={(e) => setForm({ ...form, days: e.target.value })} /></div></Field>
          <div className="flex flex-col gap-2"><label className="text-xs text-neutral-400 flex items-center gap-2"><input type="checkbox" checked={form.finalize} onChange={(e) => setForm({ ...form, finalize: e.target.checked })} /> Finalize now</label><button disabled={busy} className="btn-primary">{busy ? "Creating…" : "Create invoice"}</button></div>
        </form>
      )}
      {shown.length === 0 ? <EmptyState title="No invoices yet" subtitle="Invoices appear when Stripe issues them for your subscriptions or an enterprise agreement." /> : (
        <div className="surface border hairline rounded-xl overflow-x-auto">
          <table className="w-full text-sm"><thead className="text-left text-neutral-500 text-xs uppercase font-mono-plex"><tr><th className="p-3">Invoice</th><th className="p-3">Merchant</th><th className="p-3">Customer</th><th className="p-3">Amount</th><th className="p-3">Due</th><th className="p-3">Status</th><th className="p-3">Actions</th></tr></thead>
            <tbody>{shown.map((inv) => (
              <tr key={inv.id} className="border-t hairline">
                <td className="p-3 font-mono-plex">{inv.number || inv.id}<div className="text-xs text-neutral-500">{day(inv.created)} · {inv.kind}</div></td>
                <td className="p-3">{inv.merchant}</td>
                <td className="p-3">{inv.customer_name || "—"}</td>
                <td className="p-3 font-mono-plex">{money(inv.total, inv.currency)} <span className="text-xs text-neutral-500">{(inv.currency || "").toUpperCase()}</span>{inv.amount_remaining > 0 && inv.status === "open" && <div className="text-xs text-amber-300">due {money(inv.amount_remaining, inv.currency)}</div>}</td>
                <td className="p-3">{inv.due_date ? day(inv.due_date) : inv.collection_method === "charge_automatically" ? "auto-charge" : "—"}</td>
                <td className="p-3"><Pill status={inv.status} map={INV} />{inv.status === "open" && inv.attempted && <div className="text-xs text-red-400 mt-1">payment failed</div>}</td>
                <td className="p-3"><div className="flex flex-wrap gap-3">
                  {inv.hosted_invoice_url && <a className="text-cyan-300 flex items-center gap-1" href={inv.hosted_invoice_url} target="_blank" rel="noreferrer">View <ExternalLink size={12} /></a>}
                  {inv.status === "open" && inv.hosted_invoice_url && <a className="text-amber-300 flex items-center gap-1" href={inv.hosted_invoice_url} target="_blank" rel="noreferrer">Pay <CreditCard size={12} /></a>}
                  {inv.invoice_pdf && <a className="text-cyan-300 flex items-center gap-1" href={inv.invoice_pdf} target="_blank" rel="noreferrer">PDF <FileDown size={12} /></a>}
                  {inv.status === "draft" && admin && inv.kind === "enterprise_custom" && <button className="text-cyan-300 text-xs" onClick={() => finalize(inv.id)}>Finalize</button>}
                </div></td>
              </tr>))}</tbody></table>
        </div>
      )}
      <p className="text-xs text-neutral-500 mt-4 flex items-center gap-1"><Store size={12} /> Manage payment methods and subscriptions in <Link to="/console/billing" className="underline">Billing & Subscriptions</Link> (Stripe Customer Portal).</p>
    </PageWrap>
  );
}
