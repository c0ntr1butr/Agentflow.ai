import { useEffect, useState, useCallback } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { CreditCard, ExternalLink, FileDown, RefreshCw, Settings2, ShieldCheck } from "lucide-react";
import api, { formatErr } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { PageHeader, PageWrap, StatCard, EmptyState } from "@/components/ui-lib";

export const money = (cents, currency = "usd") =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: (currency || "usd").toUpperCase() }).format((cents || 0) / 100);
export const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : "—");
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString() : "—");

// Billing lifecycle of a verified outcome. Each stage is a distinct, real state.
export const OUTCOME = {
  not_billable: { label: "Not billable", cls: "text-neutral-400 border-neutral-600/40", hint: "BLOCK: never billed" },
  authorized: { label: "Authorized", cls: "text-amber-300 border-amber-500/40", hint: "Signed ALLOW receipt, not yet sent to the meter" },
  pending: { label: "Pending", cls: "text-amber-300 border-amber-500/40", hint: "Meter submission in progress or uncertain" },
  metered: { label: "Metered", cls: "text-cyan-300 border-cyan-500/40", hint: "Recorded on the Stripe meter, awaiting invoice" },
  invoiced: { label: "Invoiced", cls: "text-violet-300 border-violet-500/40", hint: "On a finalized Stripe invoice" },
  paid: { label: "Paid", cls: "text-emerald-300 border-emerald-500/40", hint: "Invoice paid in Stripe" },
};

export function OutcomePill({ status }) {
  const o = OUTCOME[status] || { label: status || "unknown", cls: "text-neutral-400 border-neutral-600/40" };
  return (
    <span title={o.hint} className={`text-[11px] font-mono-plex uppercase tracking-wider border rounded-full px-2 py-0.5 ${o.cls}`}>
      {o.label}
    </span>
  );
}

const INVOICE_CLS = { paid: "text-emerald-300", open: "text-amber-300", uncollectible: "text-red-400", void: "text-neutral-500" };

export default function Billing() {
  const { user } = useAuth();
  const isAdmin = ["admin", "owner"].includes(user?.role);
  const [summary, setSummary] = useState(null);
  const [invoices, setInvoices] = useState({ invoices: [], drafts: [] });
  const [ledger, setLedger] = useState([]);
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    const results = await Promise.allSettled([api.get("/billing/summary"), api.get("/billing/invoices"), api.get("/verify/ledger")]);
    if (results[0].status === "fulfilled") setSummary(results[0].value.data);
    if (results[1].status === "fulfilled") setInvoices(results[1].value.data);
    if (results[2].status === "fulfilled") setLedger(results[2].value.data.reviews || []);
    const failed = results.find((r) => r.status === "rejected");
    if (failed) toast.error(formatErr(failed.reason?.response?.data?.detail));
  }, []);
  useEffect(() => { load(); }, [load]);

  const go = async (key, path, body) => {
    setBusy(key);
    try {
      const { data } = await api.post(path, body);
      if (data.url) window.location.href = data.url;
    } catch (e) {
      toast.error(formatErr(e.response?.data?.detail));
    } finally {
      setBusy("");
    }
  };

  const sub = summary?.subscription;
  const plan = summary?.plan;
  const o = summary?.outcomes || {};

  return (
    <PageWrap>
      <PageHeader
        eyebrow="AGENTFLOW / BILLING"
        title="Billing & usage"
        subtitle="Stripe sandbox · usage is billed only for verified, signed, policy-authorized outcomes."
        right={<button className="btn-secondary flex items-center gap-2" onClick={load}><RefreshCw size={14} /> Refresh</button>}
      />

      {/* Subscription */}
      <div className="surface border hairline rounded-xl p-6 mb-6 flex flex-wrap items-center justify-between gap-4" data-testid="billing-subscription">
        <div>
          <div className="text-cyan-300 font-mono-plex text-xs uppercase">AgentFlow Verify</div>
          <div className="font-display text-2xl mt-1">{plan?.label || "$5 per verified PR review"}</div>
          <div className="text-sm text-neutral-400 mt-1">
            Subscription:{" "}
            <span className={sub?.subscribed || sub?.billing_source ? "text-emerald-300" : "text-neutral-300"}>
              {sub?.subscribed ? "Active" : sub?.billing_source === "legacy_env" ? "Active (configured binding)" : sub?.status && sub.status !== "none" ? sub.status : "Not subscribed"}
            </span>
            {sub?.activated_at && <> · since {day(sub.activated_at)}</>}
            {sub?.current_period_end && <> · period ends {day(sub.current_period_end)}</>}
            {sub?.cancel_at_period_end && <span className="text-amber-300"> · cancels at period end</span>}
          </div>
          {summary && !summary.billing_enabled && (
            <div className="text-xs text-amber-300 mt-2">Usage metering is disabled on this server (VERIFY_ENABLE_BILLING≠1). Receipts stay "Authorized".</div>
          )}
          {plan && !plan.price_configured && <div className="text-xs text-amber-300 mt-2">Stripe price not configured on the server.</div>}
        </div>
        <div className="flex flex-wrap gap-2">
          {!sub?.subscribed && sub?.billing_source !== "legacy_env" && (
            <button className="btn-primary flex items-center gap-2" disabled={!isAdmin || !!busy}
              title={isAdmin ? "" : "Requires admin role"}
              onClick={() => go("subscribe", "/payments/checkout", { package_id: "verified_reviews" })} data-testid="billing-subscribe">
              <CreditCard size={14} /> {busy === "subscribe" ? "Redirecting…" : "Subscribe with Stripe"}
            </button>
          )}
          {sub?.has_customer && (
            <button className="btn-secondary flex items-center gap-2" disabled={!isAdmin || !!busy}
              title={isAdmin ? "" : "Requires admin role"}
              onClick={() => go("portal", "/billing/portal")} data-testid="billing-manage">
              <Settings2 size={14} /> {busy === "portal" ? "Opening…" : "Manage Billing"}
            </button>
          )}
          <Link to="/console/verify" className="btn-secondary flex items-center gap-2"><ShieldCheck size={14} /> Review a PR</Link>
        </div>
      </div>

      {/* Growth plan */}
      <div className="surface border hairline rounded-xl p-6 mb-6 flex flex-wrap items-center justify-between gap-4" data-testid="billing-growth">
        <div>
          <div className="text-cyan-300 font-mono-plex text-xs uppercase">Platform plan</div>
          <div className="font-display text-2xl mt-1">{summary?.growth?.active ? `Growth · ${summary.growth.interval === "year" ? "$14,990/yr" : "$1,499/mo"}` : "Community (free)"}</div>
          <div className="text-sm text-neutral-400 mt-1">
            {summary?.growth?.active ? <>Active since {day(summary.growth.activated_at)}. Verified server-side against Stripe.</> : summary?.growth?.status && summary.growth.status !== "none" ? <>Growth subscription status: <span className="text-amber-300">{summary.growth.status}</span></> : "Upgrade to Growth from the pricing page."}
          </div>
        </div>
        {!summary?.growth?.active && <Link to="/pricing" className="btn-secondary">View plans</Link>}
      </div>

      {/* KPIs */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-4">
        <StatCard label="Verified reviews" value={summary?.reviews.verified ?? "—"} hint="ALLOW receipts" accent="#6ee7b7" />
        <StatCard label="Blocked reviews" value={summary?.reviews.blocked ?? "—"} hint="never billable" accent="#fca5a5" />
        <StatCard label="Estimated current" value={summary ? money(summary.estimated_current_amount) : "—"} hint="metered, not yet invoiced" accent="#67e8f9" />
        <StatCard label="Charges avoided" value={summary ? money(summary.charges_avoided_amount) : "—"} hint="blocked by governance" />
      </div>
      <div className="surface border hairline rounded-xl p-4 mb-6 flex flex-wrap gap-x-6 gap-y-2 text-sm" data-testid="billing-outcomes">
        {Object.keys(OUTCOME).map((k) => (
          <span key={k} className="flex items-center gap-2"><OutcomePill status={k} /> <span className="font-mono-plex">{o[k] ?? 0}</span></span>
        ))}
        {summary?.authorized_amount > 0 && <span className="text-neutral-400">Authorized, awaiting meter: {money(summary.authorized_amount)}</span>}
      </div>

      {/* Upcoming vs finalized invoices */}
      <h2 className="text-lg mb-3">Upcoming charges (estimate)</h2>
      <div className="surface border hairline rounded-xl p-5 mb-8" data-testid="billing-upcoming">
        {summary?.upcoming_invoice ? (
          <div className="flex flex-wrap justify-between gap-3">
            <div>
              <div className="font-mono-plex text-2xl">{money(summary.upcoming_invoice.amount_due, summary.upcoming_invoice.currency)}</div>
              <div className="text-xs text-neutral-500 mt-1">
                Stripe invoice preview · usage {day(summary.upcoming_invoice.period_start)} – {day(summary.upcoming_invoice.period_end)}
                {summary.upcoming_invoice.next_payment_attempt && <> · next attempt {day(summary.upcoming_invoice.next_payment_attempt)}</>}
              </div>
            </div>
            <div className="text-xs text-neutral-500 max-w-sm">Not an invoice. Meter events can take a few minutes to appear in Stripe's preview; the local estimate above is computed from signed receipts.</div>
          </div>
        ) : (
          <p className="text-sm text-neutral-500">{sub?.subscribed ? "Stripe preview not available yet." : "Subscribe to see upcoming charges."}</p>
        )}
      </div>

      <h2 className="text-lg mb-3">Invoices</h2>
      {invoices.invoices.length === 0 ? (
        <div className="mb-8"><EmptyState title="No finalized invoices yet" subtitle="Stripe finalizes the metered invoice at the end of each billing period." /></div>
      ) : (
        <div className="surface border hairline rounded-xl overflow-x-auto mb-8" data-testid="billing-invoices">
          <table className="w-full text-sm">
            <thead className="text-left text-neutral-500 text-xs uppercase font-mono-plex">
              <tr><th className="p-3">Invoice</th><th className="p-3">Date</th><th className="p-3">Amount</th><th className="p-3">Status</th><th className="p-3">Actions</th></tr>
            </thead>
            <tbody>
              {invoices.invoices.map((inv) => (
                <tr key={inv.id} className="border-t hairline">
                  <td className="p-3 font-mono-plex">{inv.number || inv.id}</td>
                  <td className="p-3">{day(inv.created)}</td>
                  <td className="p-3 font-mono-plex">{money(inv.total, inv.currency)} <span className="text-neutral-500 text-xs">{(inv.currency || "").toUpperCase()}</span></td>
                  <td className={`p-3 capitalize ${INVOICE_CLS[inv.status] || ""}`}>{inv.status}{inv.status === "open" && inv.attempted ? " · payment failed" : ""}</td>
                  <td className="p-3">
                    <div className="flex flex-wrap gap-3">
                      {inv.hosted_invoice_url && <a className="text-cyan-300 flex items-center gap-1" href={inv.hosted_invoice_url} target="_blank" rel="noreferrer">View <ExternalLink size={12} /></a>}
                      {inv.invoice_pdf && <a className="text-cyan-300 flex items-center gap-1" href={inv.invoice_pdf} target="_blank" rel="noreferrer">PDF <FileDown size={12} /></a>}
                      {inv.status === "open" && inv.hosted_invoice_url && <a className="text-amber-300 flex items-center gap-1" href={inv.hosted_invoice_url} target="_blank" rel="noreferrer">Pay <CreditCard size={12} /></a>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h2 className="text-lg mb-3">Usage ledger</h2>
      {ledger.length === 0 ? (
        <EmptyState title="No reviews yet" subtitle="Run a governed PR review to create a signed outcome receipt." />
      ) : (
        <div className="surface border hairline rounded-xl overflow-x-auto" data-testid="billing-ledger">
          <table className="w-full text-sm">
            <thead className="text-left text-neutral-500 text-xs uppercase font-mono-plex">
              <tr><th className="p-3">Pull request</th><th className="p-3">Decision</th><th className="p-3">Amount</th><th className="p-3">Billing</th><th className="p-3">Signature</th><th className="p-3">Time</th><th className="p-3">Receipt</th></tr>
            </thead>
            <tbody>
              {ledger.map((r) => (
                <tr key={r.id} className="border-t hairline align-top">
                  <td className="p-3">{r.repository} #{r.number}<div className="text-xs text-neutral-500">{when(r.created_at)}</div></td>
                  <td className={`p-3 ${r.decision === "ALLOW" ? "text-emerald-300" : "text-red-400"}`}>{r.decision}<div className="text-xs text-neutral-500 max-w-[16rem]">{r.reason}</div></td>
                  <td className="p-3 font-mono-plex">{money(r.authorized_amount)}</td>
                  <td className="p-3"><OutcomePill status={r.outcome_status} />{r.metered_at && <div className="text-xs text-neutral-500 mt-1">metered {when(r.metered_at)}</div>}</td>
                  <td className="p-3">{r.signature_valid === true ? <span className="text-emerald-300">Valid</span> : r.signature_valid === false ? <span className="text-red-400">Invalid</span> : <span className="text-neutral-500">—</span>}</td>
                  <td className="p-3 font-mono-plex text-xs">{r.elapsed_seconds}s{r.billing_latency_ms != null && <div>meter {r.billing_latency_ms}ms</div>}</td>
                  <td className="p-3"><details className="text-xs text-neutral-400"><summary className="cursor-pointer font-mono-plex">{r.id.slice(0, 12)}…</summary><pre className="whitespace-pre-wrap break-all max-w-md">{JSON.stringify(r, null, 2)}</pre></details></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </PageWrap>
  );
}
