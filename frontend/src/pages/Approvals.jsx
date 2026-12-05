import { useEffect, useState, useCallback } from "react";
import api, { formatErr } from "@/lib/api";
import { PageHeader, PageWrap, EmptyState } from "@/components/ui-lib";
import { Json, PathBadge, StatusBadge } from "@/components/runtime-ui";
import { Check, X, PauseCircle } from "lucide-react";
import { toast } from "sonner";
import { formatDistanceToNow } from "date-fns";

export default function Approvals() {
  const [items, setItems] = useState([]);
  const [tab, setTab] = useState("pending");

  const load = useCallback(async () => {
    const { data } = await api.get("/runtime/approvals", { params: { status: tab } });
    setItems(data);
  }, [tab]);

  useEffect(() => {
    load();
    const t = setInterval(() => load().catch(() => {}), 5000);
    return () => clearInterval(t);
  }, [load]);

  const decide = async (id, approve) => {
    try {
      const { data } = await api.post(`/runtime/approvals/${id}/decide`, { approve });
      toast.success(approve ? `Approved → executed: ${data.execution?.status || data.status}` : "Rejected — action discarded");
      load();
    } catch (e) {
      toast.error(formatErr(e.response?.data?.detail));
    }
  };

  return (
    <PageWrap>
      <PageHeader
        eyebrow="Human-in-the-loop"
        title="Approval queue"
        subtitle="ESCALATE pauses the action itself. Approving runs exactly the arguments shown here, with the hash recorded, after re-checking them. Rejecting discards the action."
        testid="approvals-header"
      />
      <div className="flex items-center gap-2 mb-4">
        {["pending", "approved", "rejected", "expired"].map((s) => (
          <button key={s} onClick={() => setTab(s)}
            className={`px-3 py-1.5 rounded-md border hairline text-xs uppercase tracking-wider font-mono-plex ${
              tab === s ? "bg-white/10 text-white" : "text-neutral-400"}`}
            data-testid={`approvals-tab-${s}`}>
            {s}
          </button>
        ))}
      </div>
      {items.length === 0 ? (
        <EmptyState title={`No ${tab} approvals`}
          subtitle="Payments, beneficiary changes, deletions and deploys are held here before they execute." />
      ) : (
        <div className="space-y-3">
          {items.map((a) => (
            <div key={a.id} className="surface rounded-xl p-4" data-testid={`approval-${a.id}`}>
              <div className="flex items-center gap-3">
                <PauseCircle size={18} className="text-amber-300" />
                <div className="flex-1 min-w-0">
                  <div className="font-mono-plex text-sm">{a.agent_name} → {a.tool}</div>
                  <div className="text-xs text-neutral-500">
                    “{a.user_request}” · intent {a.intent || "—"} · risk {a.risk?.score} ·{" "}
                    {formatDistanceToNow(new Date(a.created_at), { addSuffix: true })}
                  </div>
                </div>
                <PathBadge path={a.path} />
                {tab === "pending" ? (
                  <>
                    <button className="btn-danger flex items-center gap-1" onClick={() => decide(a.id, false)}
                      data-testid={`approval-reject-${a.id}`}><X size={13} /> Reject</button>
                    <button className="btn-primary flex items-center gap-1" onClick={() => decide(a.id, true)}
                      data-testid={`approval-approve-${a.id}`}><Check size={13} /> Approve</button>
                  </>
                ) : (
                  <div className="text-xs font-mono-plex text-neutral-500 flex items-center gap-2">
                    by {a.resolved_by}
                    {a.execution && <StatusBadge status={a.execution.status} />}
                  </div>
                )}
              </div>
              <div className="grid md:grid-cols-2 gap-3 mt-3">
                <div>
                  <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex mb-1">
                    Frozen arguments · hash {a.arguments_hash}
                  </div>
                  <Json value={a.arguments} />
                  <div className="mt-2 space-y-1">
                    {(a.reasons || []).filter((r) => r.decision !== "ALLOW").map((r, i) => (
                      <div key={i} className="text-xs text-neutral-300">
                        <span className="font-mono-plex text-neutral-500">{r.check}</span> — {r.reason}
                      </div>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex mb-1">
                    Session evidence
                  </div>
                  {a.evidence?.injection_events?.length ? (
                    a.evidence.injection_events.map((e, i) => (
                      <div key={i} className="text-[11px] rounded-md border border-rose-500/30 bg-rose-500/5 p-2 mb-2">
                        <div className="text-rose-300 font-mono-plex">{e.source} · {e.field} · {e.kinds.join(", ")}</div>
                        <div className="text-neutral-300 mt-1">{e.excerpt}</div>
                      </div>
                    ))
                  ) : (
                    <div className="text-xs text-neutral-500">No untrusted instructions seen in this session.</div>
                  )}
                  {a.evidence?.tainted_values && Object.keys(a.evidence.tainted_values).length > 0 && (
                    <div className="text-[11px] font-mono-plex text-neutral-400">
                      tainted values: {Object.entries(a.evidence.tainted_values).map(([v, s]) => `${v} ← ${s}`).join(", ")}
                    </div>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </PageWrap>
  );
}
