import { useEffect, useState, useCallback } from "react";
import api, { formatErr } from "@/lib/api";
import { PageHeader, PageWrap } from "@/components/ui-lib";
import { ms } from "@/components/runtime-ui";
import { RefreshCw, RotateCcw, ShieldAlert, ShieldCheck } from "lucide-react";
import { toast } from "sonner";

const SE_COLOR = {
  read: "text-cyan-300",
  write: "text-violet-300",
  external_send: "text-amber-300",
  financial: "text-amber-300",
  destructive: "text-rose-300",
  privileged: "text-rose-300",
};

export default function McpRegistry() {
  const [data, setData] = useState(null);
  const [filter, setFilter] = useState("");

  const load = useCallback(async () => {
    const { data } = await api.get("/runtime/registry");
    setData(data);
  }, []);

  useEffect(() => {
    load().catch((e) => toast.error(formatErr(e.response?.data?.detail)));
    const t = setInterval(() => load().catch(() => {}), 10000);
    return () => clearInterval(t);
  }, [load]);

  const act = async (fn, msg) => {
    try {
      await fn();
      toast.success(msg);
      load();
    } catch (e) {
      toast.error(formatErr(e.response?.data?.detail));
    }
  };

  if (!data) return <PageWrap><div className="text-neutral-500 text-sm">loading…</div></PageWrap>;
  const tools = data.tools.filter((t) => t.qualified.includes(filter));

  return (
    <PageWrap>
      <PageHeader
        eyebrow="MCP"
        title="Server registry"
        subtitle="One registry for every MCP server. Each server runs in its own isolated process over a long-lived session. RuntimeOS pins the hash of every tool definition, quarantines poisoned or changed tools, and tracks health and circuit state."
        testid="registry-header"
        right={<span className="text-xs font-mono-plex text-neutral-500">schema version {data.schema_version}</span>}
      />

      <div className="grid md:grid-cols-2 xl:grid-cols-4 gap-3 mb-8" data-testid="server-grid">
        {data.servers.map((s) => (
          <div key={s.name} className="surface rounded-xl p-4" data-testid={`server-${s.name}`}>
            <div className="flex items-center gap-2">
              <span className="dot" style={{ background: s.status === "up" ? "#00e5ff" : "#ff3366" }} />
              <span className="font-mono-plex text-sm flex-1">{s.name}</span>
              <span className={`text-[10px] uppercase tracking-wider ${s.trust === "first_party" ? "text-cyan-300" : "text-amber-300"}`}>
                {s.trust.replace("_", " ")}
              </span>
            </div>
            <div className="text-[11px] text-neutral-500 mt-1">{s.description}</div>
            <div className="text-[11px] font-mono-plex text-neutral-400 mt-2">
              {s.status} · {s.tools} tools · ping {ms(s.ping_ms)} · restarts {s.restarts}
            </div>
            {s.error && <div className="text-[11px] text-rose-300 mt-1 truncate">{s.error}</div>}
            <div className="flex gap-2 mt-3">
              <button className="btn-secondary text-xs flex items-center gap-1"
                onClick={() => act(() => api.post(`/runtime/registry/${s.name}/refresh`), "Schemas refreshed")}>
                <RefreshCw size={11} /> Refresh
              </button>
              <button className="btn-secondary text-xs flex items-center gap-1"
                onClick={() => act(() => api.post(`/runtime/registry/${s.name}/restart`), "Server restarted")}>
                <RotateCcw size={11} /> Restart
              </button>
            </div>
          </div>
        ))}
      </div>

      <div className="flex items-center gap-3 mb-3">
        <div className="font-display text-lg flex-1">Tools</div>
        <input className="input w-64" placeholder="filter…" value={filter} onChange={(e) => setFilter(e.target.value)} />
      </div>
      <div className="surface rounded-xl overflow-hidden" data-testid="tool-table">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex border-b hairline">
              <th className="p-3">Tool</th>
              <th className="p-3">Risk class</th>
              <th className="p-3">Definition hash</th>
              <th className="p-3">Integrity</th>
              <th className="p-3">Circuit</th>
              <th className="p-3"></th>
            </tr>
          </thead>
          <tbody>
            {tools.map((t) => (
              <tr key={t.qualified} className="border-b hairline last:border-0 align-top" data-testid={`tool-${t.qualified}`}>
                <td className="p-3">
                  <div className="font-mono-plex text-[13px]">{t.qualified}</div>
                  <div className="text-[11px] text-neutral-500 max-w-md line-clamp-2">{t.description}</div>
                </td>
                <td className={`p-3 font-mono-plex text-xs ${SE_COLOR[t.side_effect]}`}>{t.side_effect}</td>
                <td className="p-3 font-mono-plex text-xs text-neutral-500">{t.hash}</td>
                <td className="p-3 text-xs">
                  {t.quarantined ? (
                    <span className="text-rose-300 flex items-start gap-1"><ShieldAlert size={12} className="mt-0.5 shrink-0" />{t.quarantine_reason}</span>
                  ) : (
                    <span className="text-cyan-300 flex items-center gap-1"><ShieldCheck size={12} /> pinned</span>
                  )}
                </td>
                <td className="p-3 text-xs font-mono-plex">
                  <span className={t.circuit.state === "open" ? "text-rose-300" : t.circuit.state === "half_open" ? "text-amber-300" : "text-neutral-400"}>
                    {t.circuit.state}
                  </span>
                  <div className="text-neutral-600">{t.circuit.total_failures}/{t.circuit.total_calls} failed</div>
                </td>
                <td className="p-3 text-right">
                  {t.quarantined && t.poison_score < 0.5 && (
                    <button className="btn-secondary text-xs"
                      onClick={() => act(() => api.post(`/runtime/registry/tools/${t.qualified}/approve`), "Definition re-approved")}>
                      Approve change
                    </button>
                  )}
                  {t.circuit.state !== "closed" && (
                    <button className="btn-secondary text-xs"
                      onClick={() => act(() => api.post(`/runtime/registry/tools/${t.qualified}/reset-circuit`), "Circuit reset")}>
                      Reset circuit
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {data.drift.length > 0 && (
        <div className="mt-6">
          <div className="font-display text-lg mb-2">Schema drift</div>
          <div className="surface rounded-xl p-4 space-y-1">
            {data.drift.map((d, i) => (
              <div key={i} className="text-xs font-mono-plex text-neutral-400">
                {new Date(d.at * 1000).toLocaleTimeString()} · {d.tool} {d.removed ? "removed" : `${d.old} → ${d.new}`}
              </div>
            ))}
          </div>
        </div>
      )}
    </PageWrap>
  );
}
