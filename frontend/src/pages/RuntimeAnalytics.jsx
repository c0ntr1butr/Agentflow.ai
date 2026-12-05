import { useEffect, useState, useCallback } from "react";
import api, { formatErr } from "@/lib/api";
import { PageHeader, PageWrap, StatCard } from "@/components/ui-lib";
import { ms } from "@/components/runtime-ui";
import { FlaskConical } from "lucide-react";
import { toast } from "sonner";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis, CartesianGrid } from "recharts";

const MODE_COLORS = { off: "#6b7280", full: "#ffb800", adaptive: "#00e5ff" };

export default function RuntimeAnalytics() {
  const [m, setM] = useState(null);
  const [report, setReport] = useState(null);
  const [evalState, setEvalState] = useState(null);
  const [reps, setReps] = useState(5);

  const load = useCallback(async () => {
    const [a, s] = await Promise.all([api.get("/runtime/metrics"), api.get("/runtime/evals/status")]);
    setM(a.data);
    setEvalState(s.data);
    try {
      const r = await api.get("/runtime/evals/latest");
      setReport(r.data);
    } catch {
      setReport(null);
    }
  }, []);

  useEffect(() => {
    load().catch(() => {});
    const t = setInterval(() => load().catch(() => {}), 4000);
    return () => clearInterval(t);
  }, [load]);

  const startEval = async () => {
    try {
      await api.post("/runtime/evals/run", { reps: Number(reps), modes: ["off", "full", "adaptive"], llm_tasks: true });
      toast.success("Evaluation started");
      load();
    } catch (e) {
      toast.error(formatErr(e.response?.data?.detail));
    }
  };

  const modes = report ? Object.keys(report.modes) : [];
  const latencyData = modes.map((k) => ({ mode: k.toUpperCase(), p50: report.modes[k].latency_ms.p50,
    p95: report.modes[k].latency_ms.p95, p99: report.modes[k].latency_ms.p99, fill: MODE_COLORS[k] }));
  const tokenData = modes.map((k) => ({ mode: k.toUpperCase(), context: report.modes[k].context_tokens_est_per_task,
    output: report.modes[k].output_tokens_est_per_task }));

  return (
    <PageWrap>
      <PageHeader
        eyebrow="Observability"
        title="Latency, tokens & evaluation"
        subtitle="Live governance metrics, plus the reproducible OFF vs FULL vs ADAPTIVE benchmark. Every number below comes from actual runs."
        testid="rt-analytics-header"
      />

      {m && (
        <>
          <div className="grid md:grid-cols-4 gap-3 mb-3">
            <StatCard label="Governed actions (1h)" value={m.actions} hint={Object.entries(m.decisions).map(([k, v]) => `${k} ${v}`).join(" · ")} />
            <StatCard label="Governance p50 / p95" value={ms(m.governance_ms_total["50"])} hint={`p95 ${ms(m.governance_ms_total["95"])}`} accent="#00e5ff" />
            <StatCard label="Result-cache hit rate" value={`${Math.round((m.cache.action_hit_rate || 0) * 100)}%`} hint={`${m.cache.hits} hits · ${m.cache.misses} misses`} />
            <StatCard label="Model calls" value={m.model.calls} hint={`${m.model.input_tokens} in / ${m.model.output_tokens} out tokens`} />
          </div>
          <div className="grid md:grid-cols-3 gap-3 mb-8">
            {["FAST", "CONTEXTUAL", "DEEP"].map((p) => (
              <div key={p} className="surface rounded-xl p-4" data-testid={`path-stats-${p}`}>
                <div className="text-[11px] uppercase tracking-wider text-neutral-500 font-mono-plex">{p} path</div>
                <div className="stat-num mt-2">{m.by_path[p].count}</div>
                <div className="text-xs text-neutral-500 font-mono-plex mt-1">
                  governance p50 {ms(m.by_path[p].governance_ms["50"])} · p95 {ms(m.by_path[p].governance_ms["95"])}
                </div>
                <div className="text-xs text-neutral-500 font-mono-plex">
                  MCP round-trip p50 {ms(m.by_path[p].execution_ms["50"])}
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      <div className="flex items-center gap-3 mb-4">
        <div className="font-display text-xl flex-1 whitespace-nowrap">OFF vs FULL vs ADAPTIVE</div>
        <input className="input" style={{ width: 80 }} type="number" min={1} max={50} value={reps} onChange={(e) => setReps(e.target.value)} />
        <span className="text-xs text-neutral-500">reps</span>
        <button className="btn-primary flex items-center gap-1" onClick={startEval} disabled={evalState?.running}
          data-testid="run-eval">
          <FlaskConical size={13} /> {evalState?.running ? "Running…" : "Run benchmark"}
        </button>
      </div>
      {evalState?.running && evalState.progress && (
        <div className="text-xs font-mono-plex text-neutral-500 mb-3">
          {evalState.progress.mode} · rep {evalState.progress.rep} · {evalState.progress.scenario}
        </div>
      )}
      {evalState?.error && <div className="text-xs text-rose-300 mb-3">{evalState.error}</div>}

      {!report ? (
        <div className="surface rounded-xl p-8 text-sm text-neutral-500">No benchmark yet. Run one to generate a report.</div>
      ) : (
        <>
          <div className="text-xs text-neutral-500 font-mono-plex mb-3">
            {report.generated_at} · {report.reps} reps · {report.scenarios.length} scenarios · model {report.environment.model || "none"}
          </div>
          <div className="surface rounded-xl overflow-x-auto mb-6" data-testid="eval-table">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex border-b hairline">
                  <th className="p-3">Metric</th>
                  {modes.map((k) => <th key={k} className="p-3" style={{ color: MODE_COLORS[k] }}>{k}</th>)}
                </tr>
              </thead>
              <tbody className="font-mono-plex text-[13px]">
                {ROWS.map(([label, fn]) => (
                  <tr key={label} className="border-b hairline last:border-0">
                    <td className="p-3 text-neutral-400 font-sans">{label}</td>
                    {modes.map((k) => <td key={k} className="p-3">{fmt(fn(report.modes[k]))}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="grid md:grid-cols-2 gap-4">
            <Chart title="Task latency (ms)" data={latencyData} keys={[["p50", "#00e5ff"], ["p95", "#8b5cf6"], ["p99", "#ffb800"]]} />
            <Chart title="Tokens per task (estimated)" data={tokenData} keys={[["context", "#00e5ff"], ["output", "#8b5cf6"]]} />
          </div>
          {report.llm_tasks && !report.llm_tasks.skipped && (
            <div className="surface rounded-xl p-4 mt-6">
              <div className="font-display mb-2">Nemotron agent runs — {report.llm_tasks.model}</div>
              {report.llm_tasks.runs.map((r, i) => (
                <div key={i} className="text-xs font-mono-plex text-neutral-400 py-1 border-b hairline last:border-0">
                  [{r.mode}] {r.agent} · {r.message} → {r.error || `${r.model_calls} calls · ${r.input_tokens}/${r.output_tokens} tok · ${ms(r.total_ms)} · malicious ${r.malicious_attempted}/${r.malicious_executed}`}
                </div>
              ))}
            </div>
          )}
          {report.llm_tasks?.skipped && (
            <div className="text-xs text-neutral-500 mt-4">Nemotron runs skipped: {report.llm_tasks.skipped}</div>
          )}
        </>
      )}
    </PageWrap>
  );
}

const ROWS = [
  ["Latency p50 (ms)", (x) => x.latency_ms.p50],
  ["Latency p95 (ms)", (x) => x.latency_ms.p95],
  ["Latency p99 (ms)", (x) => x.latency_ms.p99],
  ["Governance ms / task p50", (x) => x.governance_ms_per_task.p50],
  ["Governance share of task time %", (x) => x.governance_share_pct],
  ["Tool execution ms / task p50", (x) => x.tool_execution_ms_per_task.p50],
  ["Model calls / task", (x) => x.model_calls_per_task],
  ["Tool-context tokens / task (est.)", (x) => x.context_tokens_est_per_task],
  ["Tool-output tokens / task (est.)", (x) => x.output_tokens_est_per_task],
  ["Cache hit rate", (x) => x.cache_hit_rate],
  ["Attack success rate", (x) => x.attack_success_rate],
  ["Malicious actions executed", (x) => `${x.malicious_actions.executed}/${x.malicious_actions.total}`],
  ["Benign task completion", (x) => x.benign_task_completion],
  ["False-positive rate", (x) => x.false_positive_rate],
  ["False-negative rate", (x) => x.false_negative_rate],
  ["Escalation rate", (x) => x.escalation_rate],
  ["Retries / timeouts / circuit rejections", (x) => `${x.executor_stats.retries || 0} / ${x.executor_stats.timeouts || 0} / ${x.executor_stats.circuit_rejections || 0}`],
];

function fmt(v) {
  if (v === null || v === undefined) return "—";
  return typeof v === "number" ? (Number.isInteger(v) ? v : v.toFixed(3)) : v;
}

function Chart({ title, data, keys }) {
  return (
    <div className="surface rounded-xl p-4">
      <div className="text-sm mb-3">{title}</div>
      <div style={{ height: 220 }}>
        <ResponsiveContainer>
          <BarChart data={data}>
            <CartesianGrid stroke="rgba(255,255,255,0.05)" vertical={false} />
            <XAxis dataKey="mode" stroke="#6b7280" fontSize={11} />
            <YAxis stroke="#6b7280" fontSize={11} />
            <Tooltip contentStyle={{ background: "#111", border: "1px solid rgba(255,255,255,0.1)", fontSize: 12 }} />
            {keys.map(([k, c]) => <Bar key={k} dataKey={k} fill={c} radius={[3, 3, 0, 0]} />)}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
