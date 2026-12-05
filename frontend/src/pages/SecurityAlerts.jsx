import { useEffect, useState, useCallback } from "react";
import api from "@/lib/api";
import { PageHeader, PageWrap, EmptyState } from "@/components/ui-lib";
import { Json } from "@/components/runtime-ui";
import { ShieldAlert } from "lucide-react";
import { formatDistanceToNow } from "date-fns";

const SEV = { high: "text-rose-300", medium: "text-amber-300", low: "text-neutral-400" };

export default function SecurityAlerts() {
  const [items, setItems] = useState([]);
  const [open, setOpen] = useState(null);

  const load = useCallback(async () => {
    const { data } = await api.get("/runtime/alerts", { params: { limit: 200 } });
    setItems(data);
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(() => load().catch(() => {}), 5000);
    return () => clearInterval(t);
  }, [load]);

  const counts = items.reduce((m, a) => ({ ...m, [a.kind]: (m[a.kind] || 0) + 1 }), {});

  return (
    <PageWrap>
      <PageHeader
        eyebrow="Security"
        title="Security alerts"
        subtitle="Prompt injections found in tool output, tainted arguments, credential-leak attempts, scope violations and tool-integrity failures. Each alert links to its evidence."
        testid="alerts-header"
      />
      <div className="flex flex-wrap gap-2 mb-4">
        {Object.entries(counts).map(([k, v]) => (
          <span key={k} className="badge badge-muted font-mono-plex">{k} · {v}</span>
        ))}
      </div>
      {items.length === 0 ? (
        <EmptyState title="No alerts" subtitle="Run an attack scenario from the agent workspace to see RuntimeOS respond." />
      ) : (
        <div className="space-y-2">
          {items.map((a) => (
            <div key={a.id} className="surface rounded-xl p-3" data-testid={`alert-${a.id}`}>
              <button className="w-full flex items-center gap-3 text-left" onClick={() => setOpen(open === a.id ? null : a.id)}>
                <ShieldAlert size={16} className={SEV[a.severity]} />
                <span className={`text-[10px] uppercase tracking-wider font-mono-plex w-[130px] ${SEV[a.severity]}`}>{a.kind}</span>
                <span className="text-sm flex-1 min-w-0 truncate">{a.detail}</span>
                <span className="text-xs text-neutral-500 font-mono-plex">{a.agent_name} · {a.tool}</span>
                <span className="text-xs text-neutral-600">{formatDistanceToNow(new Date(a.created_at), { addSuffix: true })}</span>
              </button>
              {open === a.id && <div className="mt-3"><Json value={a.evidence} /></div>}
            </div>
          ))}
        </div>
      )}
    </PageWrap>
  );
}
