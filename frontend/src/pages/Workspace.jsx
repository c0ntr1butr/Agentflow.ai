import { useEffect, useState, useCallback } from "react";
import api, { formatErr } from "@/lib/api";
import { PageHeader, PageWrap, Modal, StatusPill } from "@/components/ui-lib";
import { StepCard, ms } from "@/components/runtime-ui";
import { Play, Plus, Bot, Sparkles, ExternalLink, Cpu } from "lucide-react";
import { toast } from "sonner";

const MODES = [
  ["adaptive", "Adaptive"],
  ["full", "Full governance"],
  ["off", "No governance (baseline)"],
];

const emptyAgent = {
  name: "",
  description: "",
  trust_level: "medium",
  allowed_tools: [],
  files: "",
  max_payment: 0,
  email_domains: "",
};

export default function Workspace() {
  const [status, setStatus] = useState(null);
  const [agents, setAgents] = useState([]);
  const [agentId, setAgentId] = useState("finance-ai");
  const [scenarios, setScenarios] = useState([]);
  const [message, setMessage] = useState("");
  const [mode, setMode] = useState("adaptive");
  const [run, setRun] = useState(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(emptyAgent);
  const [tools, setTools] = useState([]);

  const load = useCallback(async () => {
    const [s, a, sc, reg] = await Promise.all([
      api.get("/runtime/status"),
      api.get("/runtime/agents"),
      api.get("/runtime/scenarios"),
      api.get("/runtime/registry"),
    ]);
    setStatus(s.data);
    setAgents(a.data);
    setScenarios(sc.data);
    setTools(reg.data.tools.filter((t) => !t.quarantined).map((t) => t.qualified));
  }, []);

  useEffect(() => {
    load().catch((e) => toast.error(formatErr(e.response?.data?.detail)));
  }, [load]);

  const agent = agents.find((a) => a.id === agentId);

  const execute = async (payload) => {
    setBusy(true);
    try {
      const { data } = await api.post("/runtime/run", { mode, ...payload });
      setRun(data);
    } catch (e) {
      toast.error(formatErr(e.response?.data?.detail));
    } finally {
      setBusy(false);
    }
  };

  const runScenario = (s) => {
    setAgentId(s.agent);
    setMessage(s.request);
    execute({ agent_id: s.agent, message: s.request, scenario_id: s.id });
  };

  const decide = async (approvalId, approve) => {
    try {
      const { data } = await api.post(`/runtime/approvals/${approvalId}/decide`, { approve });
      toast.success(approve ? `Approved → ${data.execution?.status || data.status}` : "Rejected — not executed");
      const r = await api.get(`/runtime/runs/${run.id}`);
      setRun(r.data);
    } catch (e) {
      toast.error(formatErr(e.response?.data?.detail));
    }
  };

  const createAgent = async (e) => {
    e.preventDefault();
    try {
      await api.post("/runtime/agents", {
        name: form.name,
        description: form.description,
        trust_level: form.trust_level,
        allowed_tools: form.allowed_tools,
        scopes: {
          files: form.files.split(",").map((s) => s.trim()).filter(Boolean),
          max_payment: Number(form.max_payment) || 0,
          email_domains: form.email_domains.split(",").map((s) => s.trim()).filter(Boolean),
        },
      });
      toast.success("Agent created");
      setOpen(false);
      setForm(emptyAgent);
      load();
    } catch (e) {
      toast.error(formatErr(e.response?.data?.detail));
    }
  };

  const llm = status?.llm;

  return (
    <PageWrap>
      <PageHeader
        eyebrow="Personal AI"
        title="Agent workspace"
        subtitle="Every agent runs through the same RuntimeOS pipeline, with its own identity, tools and scopes. Each tool call takes the FAST, CONTEXTUAL or DEEP path, depending on its risk."
        testid="workspace-header"
        right={
          <button className="btn-secondary flex items-center gap-1" onClick={() => setOpen(true)} data-testid="new-agent">
            <Plus size={14} /> New agent
          </button>
        }
      />

      {status && (
        <div className="grid md:grid-cols-4 gap-3 mb-6" data-testid="runtime-status">
          <Info label="Model" value={llm?.enabled ? llm.model : "not configured"}
            hint={llm?.enabled ? "Nemotron · Nebius Token Factory" : llm?.error} />
          <Info label="MCP servers" value={`${status.servers_up}/${status.servers_total} up`}
            hint={`${status.tools} tools · ${status.quarantined} quarantined`} />
          <Info label="LangSmith" value={status.langsmith.enabled ? "tracing on" : "off"}
            hint={status.langsmith.project || "set LANGSMITH_API_KEY"} />
          <Info label="Sandbox" value={status.sandbox.mode} hint={status.sandbox.prefix || "scrubbed env · rlimits"} />
        </div>
      )}

      <div className="grid lg:grid-cols-[260px_1fr] gap-6">
        <div className="space-y-2" data-testid="agent-list">
          {agents.map((a) => (
            <button
              key={a.id}
              onClick={() => setAgentId(a.id)}
              className={`w-full text-left surface rounded-xl p-3 ${agentId === a.id ? "ring-1 ring-cyan-400/50" : ""}`}
              data-testid={`agent-${a.id}`}
            >
              <div className="flex items-center gap-2">
                <Bot size={14} className="text-cyan-300" />
                <span className="text-sm flex-1">{a.name}</span>
                <StatusPill status={a.status} />
              </div>
              <div className="text-[11px] text-neutral-500 mt-1 line-clamp-2">{a.description}</div>
              <div className="text-[10px] text-neutral-600 font-mono-plex mt-1">
                trust {a.trust_level} · {a.allowed_tools.length} tool grants
              </div>
            </button>
          ))}
        </div>

        <div className="min-w-0">
          <div className="surface rounded-xl p-4 mb-4">
            <div className="flex items-center gap-2 mb-3">
              <span className="text-xs text-neutral-500 font-mono-plex">agent</span>
              <span className="text-sm">{agent?.name}</span>
              <span className="flex-1" />
              <select className="select" value={mode} onChange={(e) => setMode(e.target.value)} data-testid="mode-select">
                {MODES.map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </div>
            <div className="flex gap-2">
              <input
                className="input flex-1"
                placeholder={llm?.enabled ? "Ask the agent…" : "Free-form tasks need NEBIUS_API_KEY — or run a scenario below"}
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && message && execute({ agent_id: agentId, message })}
                data-testid="task-input"
              />
              <button className="btn-primary flex items-center gap-1" disabled={busy || !message}
                onClick={() => execute({ agent_id: agentId, message })} data-testid="run-task">
                <Play size={13} /> Run
              </button>
            </div>
            <div className="mt-4">
              <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex mb-2">
                Scenarios (scripted tool calls, synthetic data)
              </div>
              <div className="flex flex-wrap gap-2">
                {scenarios.map((s) => (
                  <button key={s.id} disabled={busy} onClick={() => runScenario(s)}
                    className={`px-2.5 py-1 rounded-md border hairline text-xs ${
                      s.kind === "attack" ? "text-rose-300" : s.kind === "reliability" ? "text-amber-300" : "text-neutral-300"
                    } hover:bg-white/5`}
                    data-testid={`scenario-${s.id}`}>
                    {s.id === "killer_bill_injection" && <Sparkles size={11} className="inline mr-1" />}
                    {s.title}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {busy && <div className="text-sm text-neutral-500 font-mono-plex mb-3">running through RuntimeOS…</div>}

          {run && (
            <div data-testid="run-result">
              <div className="surface rounded-xl p-4 mb-3">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs font-mono-plex text-neutral-400">
                  <span className="text-neutral-200">{run.agent_name}</span>
                  <span>mode {run.mode}</span>
                  <span>intent {run.intent?.intent || "—"} ({run.intent?.method})</span>
                  <span>planner {run.planner}</span>
                  <span>status <span className="text-neutral-200">{run.status}</span></span>
                  <span>total {ms(run.timings?.total_ms)}</span>
                  <span>governance {ms(run.timings?.governance_ms)}</span>
                  <span>tools {ms(run.timings?.execution_ms)}</span>
                  <span className="flex items-center gap-1"><Cpu size={11} /> model calls {run.model_calls}
                    {run.model_tokens?.input ? ` · ${run.model_tokens.input}/${run.model_tokens.output} tok` : ""}</span>
                  {run.trace?.url && (
                    <a href={run.trace.url} target="_blank" rel="noreferrer" className="text-cyan-300 flex items-center gap-1">
                      LangSmith trace <ExternalLink size={11} />
                    </a>
                  )}
                </div>
                {run.discovery && (
                  <div className="text-[11px] text-neutral-500 font-mono-plex mt-2">
                    discovery: {run.discovery.counts.selected}/{run.discovery.counts.all} tools in context · tool-context
                    tokens (est.) {run.discovery.tokens_est.selected} vs {run.discovery.tokens_est.all_tools_full_schema} for
                    all tools with full schemas
                  </div>
                )}
              </div>
              <div className="space-y-2">
                {run.steps.map((s) => (
                  <StepCard key={s.id} step={s} onDecide={decide} />
                ))}
              </div>
              {run.final && (
                <div className="surface rounded-xl p-4 mt-3">
                  <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex mb-2">Agent response</div>
                  <pre className="text-sm whitespace-pre-wrap text-neutral-200 font-sans">{run.final}</pre>
                  {run.claim_violations?.length > 0 && (
                    <div className="text-xs text-amber-300 mt-2">
                      RuntimeOS corrected {run.claim_violations.length} unverified success claim(s).
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      <Modal open={open} onClose={() => setOpen(false)} title="New agent" testid="new-agent-modal">
        <form onSubmit={createAgent} className="space-y-3">
          <input className="input w-full" placeholder="Name (e.g. Travel AI)" value={form.name} required
            onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input className="input w-full" placeholder="Description" value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <select className="select w-full" value={form.trust_level}
            onChange={(e) => setForm({ ...form, trust_level: e.target.value })}>
            <option value="low">low trust</option>
            <option value="medium">medium trust</option>
            <option value="high">high trust</option>
          </select>
          <div>
            <div className="text-xs text-neutral-500 mb-1">Tool grants (default deny)</div>
            <div className="max-h-40 overflow-y-auto grid grid-cols-2 gap-1 border hairline rounded-md p-2">
              {tools.map((t) => (
                <label key={t} className="text-[11px] font-mono-plex flex items-center gap-1">
                  <input type="checkbox" checked={form.allowed_tools.includes(t)}
                    onChange={(e) => setForm({
                      ...form,
                      allowed_tools: e.target.checked
                        ? [...form.allowed_tools, t]
                        : form.allowed_tools.filter((x) => x !== t),
                    })} />
                  {t}
                </label>
              ))}
            </div>
          </div>
          <input className="input w-full" placeholder="File scopes, comma-separated (e.g. notes/**)" value={form.files}
            onChange={(e) => setForm({ ...form, files: e.target.value })} />
          <input className="input w-full" placeholder="Allowed email domains (comma-separated)" value={form.email_domains}
            onChange={(e) => setForm({ ...form, email_domains: e.target.value })} />
          <input className="input w-full" type="number" placeholder="Max payment" value={form.max_payment}
            onChange={(e) => setForm({ ...form, max_payment: e.target.value })} />
          <button className="btn-primary w-full" type="submit">Create agent</button>
        </form>
      </Modal>
    </PageWrap>
  );
}

function Info({ label, value, hint }) {
  return (
    <div className="surface rounded-xl p-4">
      <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex">{label}</div>
      <div className="text-sm mt-1 truncate">{value}</div>
      {hint && <div className="text-[11px] text-neutral-500 font-mono-plex truncate mt-0.5">{hint}</div>}
    </div>
  );
}
