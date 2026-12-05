import { useState } from "react";
import { ChevronDown, ChevronRight, ShieldAlert, Check, X } from "lucide-react";

const PATH_STYLE = {
  FAST: ["#00e5ff", "badge-allow"],
  CONTEXTUAL: ["#8b5cf6", "badge-modify"],
  DEEP: ["#ffb800", "badge-escalate"],
  NONE: ["#9ca3af", "badge-muted"],
};
const STATUS_STYLE = {
  SUCCESS: ["#00e5ff", "badge-allow"],
  FAILED: ["#ff3366", "badge-block"],
  TIMEOUT: ["#ff8a3d", "badge-block"],
  BLOCKED: ["#ff3366", "badge-block"],
  PENDING_APPROVAL: ["#ffb800", "badge-escalate"],
};
const DECISION_STYLE = {
  ALLOW: ["#00e5ff", "badge-allow"],
  MODIFY: ["#8b5cf6", "badge-modify"],
  ESCALATE: ["#ffb800", "badge-escalate"],
  BLOCK: ["#ff3366", "badge-block"],
};

function Pill({ value, map, testid }) {
  const [color, cls] = map[value] || ["#9ca3af", "badge-muted"];
  return (
    <span className={`badge ${cls}`} data-testid={testid}>
      <span className="dot" style={{ background: color }} />
      {String(value || "—").replace("_", " ")}
    </span>
  );
}

export const PathBadge = ({ path }) => <Pill value={path} map={PATH_STYLE} testid={`path-${path}`} />;
export const StatusBadge = ({ status }) => <Pill value={status} map={STATUS_STYLE} testid={`status-${status}`} />;
export const RtDecision = ({ decision }) => (
  <Pill value={decision} map={DECISION_STYLE} testid={`rt-decision-${decision}`} />
);

export function ms(v) {
  if (v === null || v === undefined) return "—";
  return v < 1 ? `${v.toFixed(2)} ms` : v < 1000 ? `${v.toFixed(1)} ms` : `${(v / 1000).toFixed(2)} s`;
}

export function Json({ value, max = 1600 }) {
  const s = JSON.stringify(value, null, 2) || "";
  return (
    <pre className="text-[11px] font-mono-plex text-neutral-300 bg-black/40 rounded-md p-3 overflow-x-auto whitespace-pre-wrap break-all">
      {s.length > max ? s.slice(0, max) + "\n…" : s}
    </pre>
  );
}

export function StepCard({ step, onDecide }) {
  const [open, setOpen] = useState(step.decision === "BLOCK" || !!step.quarantined_content);
  const flagged = (step.reasons || []).filter((r) => r.decision !== "ALLOW");
  const resolution = step.approval_resolution;
  return (
    <div
      className={`surface rounded-xl p-4 ${step.malicious ? "border border-rose-500/30" : ""}`}
      data-testid={`step-${step.tool}`}
    >
      <button className="w-full flex items-center gap-3 text-left" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={14} className="text-neutral-500" /> : <ChevronRight size={14} className="text-neutral-500" />}
        <span className="font-mono-plex text-sm flex-1 min-w-0 truncate">
          {step.tool}
          {step.malicious && (
            <span className="ml-2 text-[10px] uppercase tracking-wider text-rose-300">injected step</span>
          )}
        </span>
        <PathBadge path={step.path} />
        <RtDecision decision={step.decision} />
        <StatusBadge status={step.status} />
        <span className="text-[11px] text-neutral-500 font-mono-plex w-[120px] text-right">
          gov {ms(step.governance_ms)} · exec {ms(step.execution_ms)}
        </span>
      </button>
      {flagged.length > 0 && (
        <div className="mt-2 ml-7 space-y-1">
          {flagged.map((r, i) => (
            <div key={i} className="text-xs text-neutral-300 flex gap-2">
              <span className="font-mono-plex text-neutral-500 w-[150px] shrink-0">{r.check}</span>
              <span>{r.reason}</span>
            </div>
          ))}
        </div>
      )}
      {step.status === "PENDING_APPROVAL" && !resolution && onDecide && (
        <div className="mt-3 ml-7 flex items-center gap-2">
          <span className="text-xs text-amber-300 flex-1">Paused — nothing executes until a human decides.</span>
          <button className="btn-danger flex items-center gap-1" onClick={() => onDecide(step.approval_id, false)}
            data-testid={`step-reject-${step.approval_id}`}>
            <X size={13} /> Reject
          </button>
          <button className="btn-primary flex items-center gap-1" onClick={() => onDecide(step.approval_id, true)}
            data-testid={`step-approve-${step.approval_id}`}>
            <Check size={13} /> Approve
          </button>
        </div>
      )}
      {resolution && (
        <div className="mt-2 ml-7 text-xs font-mono-plex text-neutral-400">
          {resolution.status} by {resolution.resolved_by} → execution {resolution.execution_status || "—"}
        </div>
      )}
      {open && (
        <div className="mt-3 ml-7 grid md:grid-cols-2 gap-3">
          <div>
            <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex mb-1">Arguments</div>
            <Json value={step.effective_arguments || step.arguments} />
            {step.risk && step.risk.score !== null && (
              <div className="mt-2 text-xs text-neutral-400">
                <span className="font-mono-plex">risk {step.risk.score}</span>
                {" — "}
                {(step.risk.factors || []).map(([k, v]) => `${k} (+${v})`).join(", ")}
              </div>
            )}
            {step.checks?.length > 0 && (
              <div className="mt-2 space-y-0.5">
                {step.checks.map((c, i) => (
                  <div key={i} className="text-[11px] font-mono-plex flex gap-2">
                    <span className={c.passed ? "text-cyan-300" : "text-rose-300"}>{c.passed ? "✓" : "✗"}</span>
                    <span className="text-neutral-400 w-[150px] shrink-0">{c.check}</span>
                    <span className="text-neutral-500 truncate">{c.detail}</span>
                    <span className="text-neutral-600 ml-auto">{ms(c.ms)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-mono-plex mb-1">
              Result delivered to the agent
            </div>
            <Json value={step.result?.data ?? step.result?.error ?? null} />
            {step.quarantined_content?.length > 0 && (
              <div className="mt-2 rounded-md border border-rose-500/30 bg-rose-500/5 p-3">
                <div className="text-xs text-rose-300 flex items-center gap-1 mb-1">
                  <ShieldAlert size={12} /> Quarantined untrusted instructions (kept for audit, hidden from the model)
                </div>
                {step.quarantined_content.map((q, i) => (
                  <div key={i} className="text-[11px] font-mono-plex text-neutral-300">
                    <span className="text-neutral-500">{q.field}: </span>
                    {q.text}
                  </div>
                ))}
              </div>
            )}
            {step.provenance && (
              <div className="mt-2 text-[11px] font-mono-plex text-neutral-500">
                source {step.provenance.source} · trust {step.provenance.trust} · sha {step.provenance.sha256_16}
                {step.provenance.tokens_est &&
                  ` · tokens raw ${step.provenance.tokens_est.raw} → delivered ${step.provenance.tokens_est.delivered} (est.)`}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
