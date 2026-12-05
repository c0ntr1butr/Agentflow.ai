import { useState, useEffect, useCallback } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import api, { formatErr } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { PageHeader, PageWrap } from "@/components/ui-lib";
import { OutcomePill, money, when } from "@/pages/Billing";

function ResultCard({ r }) {
  const b = r.billing || {};
  return (
    <div className={`surface border rounded-xl p-5 mb-6 ${r.decision === "ALLOW" ? "border-emerald-500/40" : "border-red-500/40"}`} data-testid="verify-result">
      <div className="flex justify-between flex-wrap gap-3">
        <strong>{r.repository} #{r.number}</strong>
        <span className={r.decision === "ALLOW" ? "text-emerald-300" : "text-red-400"}>{r.decision}</span>
      </div>
      <p className="text-sm text-neutral-400 mt-1">{r.reason}</p>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-4 text-sm">
        <div><div className="text-xs text-neutral-500">Authorized amount</div><div className="font-mono-plex text-lg">{money(r.authorized_amount)}</div></div>
        <div><div className="text-xs text-neutral-500">Billing status</div><div className="mt-1"><OutcomePill status={b.status === "ready" ? "authorized" : b.status} /></div></div>
        <div><div className="text-xs text-neutral-500">Execution time</div><div className="font-mono-plex">{r.elapsed_seconds}s review{b.billing_latency_ms != null && <> · {b.billing_latency_ms}ms meter</>}</div></div>
        <div><div className="text-xs text-neutral-500">Receipt signature</div><div className={r.signature_valid ? "text-emerald-300" : "text-neutral-400"}>{r.signature_valid ? "Valid (HMAC-SHA256)" : r.signature_valid === false ? "Invalid" : "—"}</div></div>
      </div>
      {b.detail && <p className="text-xs text-neutral-500 mt-3">{b.detail}</p>}
      {r.findings?.map((f, i) => (
        <div key={i} className="border hairline rounded p-3 my-2 text-sm">
          <p>Diff line {f.line}: {f.message}</p>
          <pre className="whitespace-pre-wrap break-all text-neutral-400">{f.evidence}</pre>
        </div>
      ))}
      <details className="text-xs text-neutral-400 mt-3"><summary className="cursor-pointer">Signed outcome receipt {r.id?.slice(0, 12)}…</summary><pre className="whitespace-pre-wrap break-all">{JSON.stringify(r, null, 2)}</pre></details>
    </div>
  );
}

export default function Verify() {
  const { user } = useAuth();
  const isAdmin = ["admin", "owner"].includes(user?.role);
  const [repo, setRepo] = useState(""), [number, setNumber] = useState(1);
  const [reviews, setReviews] = useState([]), [busy, setBusy] = useState(false), [config, setConfig] = useState(null), [last, setLast] = useState(null);

  const load = useCallback(async () => {
    try { setReviews((await api.get("/verify/ledger")).data.reviews || []); } catch (e) { toast.error(formatErr(e.response?.data?.detail)); }
  }, []);
  useEffect(() => { load(); api.get("/verify/configuration").then((r) => setConfig(r.data)).catch(() => {}); }, [load]);

  const review = async (e) => {
    e.preventDefault(); setBusy(true); setLast(null);
    try {
      const { data } = await api.post("/verify/review", { repository: repo.trim(), number: Number(number) });
      setLast(data);
      toast.success(data.decision === "ALLOW" ? `Verified · ${data.billing?.status === "metered" ? "$5 metered" : "not billed"}` : "Blocked · no charge");
    } catch (err) { toast.error(formatErr(err.response?.data?.detail)); }
    finally { setBusy(false); load(); }
  };
  const bill = async (id) => {
    setBusy(true);
    try { await api.post("/verify/bill", { receipt_id: id }); toast.success("Usage metered"); }
    catch (err) { toast.error(formatErr(err.response?.data?.detail)); }
    finally { setBusy(false); load(); }
  };

  return (
    <PageWrap>
      <PageHeader eyebrow="AGENTFLOW / VERIFY" title="Governed code reviews" subtitle="$5 per verified PR review · signed receipts · Stripe sandbox"
        right={<div className="flex gap-2"><Link to="/console/billing" className="btn-secondary">Billing & invoices</Link><button className="btn-secondary" onClick={load}>Refresh</button></div>} />
      {config && (
        <div className="surface border hairline rounded-xl p-4 mb-4 text-xs text-neutral-400 flex flex-wrap gap-x-4 gap-y-1">
          <span>Model: {config.model_ready ? "Ready" : "Not configured"}</span>
          <span>Subscription: {config.subscribed ? <span className="text-emerald-300">Active</span> : <Link to="/console/billing" className="text-amber-300 underline">Not subscribed: subscribe to bill usage</Link>}</span>
          <span>Metering: {config.billing_enabled ? "Enabled" : "Disabled"}</span>
          <span>Repositories: public GitHub repos{config.repositories?.length ? ` + ${config.repositories.join(", ")}` : ""}</span>
        </div>
      )}
      {config && !config.review_allowed && (
        <div className="surface border border-amber-500/40 rounded-xl p-4 mb-4 text-sm text-amber-200">This organization needs an active AgentFlow Verify subscription to run reviews. <Link to="/console/billing" className="underline">Subscribe</Link>.</div>
      )}
      <form className="surface border hairline rounded-xl p-5 flex flex-wrap gap-3 mb-6" onSubmit={review} data-testid="verify-form">
        <input required pattern="[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+" className="bg-transparent border hairline rounded p-2 flex-1 min-w-[12rem]" placeholder="owner/repository" value={repo} onChange={(e) => setRepo(e.target.value)} />
        <input required type="number" min="1" className="bg-transparent border hairline rounded p-2 w-24" value={number} onChange={(e) => setNumber(e.target.value)} aria-label="PR number" />
        <button disabled={busy} className="btn-primary">{busy ? "Reviewing…" : "Review pull request"}</button>
      </form>
      {last && <ResultCard r={last} />}
      <h2 className="text-lg mb-3">Recent receipts</h2>
      <div className="space-y-3">
        {reviews.map((x) => (
          <div key={x.id} className="surface border hairline rounded-xl p-4">
            <div className="flex justify-between gap-3 flex-wrap items-center">
              <strong>{x.repository} #{x.number}</strong>
              <span className="flex items-center gap-3"><span className={x.decision === "ALLOW" ? "text-emerald-300" : "text-red-400"}>{x.decision}</span><span className="font-mono-plex">{money(x.authorized_amount)}</span><OutcomePill status={x.outcome_status} /></span>
            </div>
            <p className="text-sm text-neutral-400 mt-1">{x.reason} · {x.elapsed_seconds}s · {when(x.created_at)}</p>
            {x.outcome_status === "authorized" && isAdmin && (
              <button disabled={busy} className="btn-secondary mt-3" onClick={() => bill(x.id)}>Meter $5 usage</button>
            )}
          </div>
        ))}
      </div>
    </PageWrap>
  );
}
