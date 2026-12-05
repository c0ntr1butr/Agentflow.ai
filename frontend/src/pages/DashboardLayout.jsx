import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "@/lib/auth";
import {
  Shield,
  LayoutDashboard,
  Bot,
  ScrollText,
  Activity,
  Search,
  BarChart3,
  AlertTriangle,
  Settings as Cog,
  KeyRound,
  Plug,
  Webhook,
  ShieldCheck,
  Users,
  Code2,
  Network,
  Brain,
  Sparkles,
  Server,
  PauseCircle,
  ShieldAlert,
  Gauge,
  CreditCard,
  Wallet,
  Send,
  Store,
  Scale,
  ArrowLeftRight,
  FileText,
} from "lucide-react";

const sections = [
  { label: "AgentFlow Verify", items: [{to:"/console/verify",label:"PR reviews",icon:ShieldCheck,tid:"nav-verify"}] },
  { label: "Payments & Finance", items: [
      { to: "/console/finance", label: "Overview", icon: Wallet, tid: "nav-fin-overview", end: true },
      { to: "/console/finance/pay", label: "Make Payment", icon: Send, tid: "nav-fin-pay" },
      { to: "/console/finance/merchants", label: "Connected Merchants", icon: Store, tid: "nav-fin-merchants" },
      { to: "/console/finance/governance", label: "Payment Governance", icon: Scale, tid: "nav-fin-governance" },
      { to: "/console/finance/transactions", label: "Transactions", icon: ArrowLeftRight, tid: "nav-fin-transactions" },
      { to: "/console/finance/invoices", label: "Invoices", icon: FileText, tid: "nav-fin-invoices" },
      { to: "/console/billing", label: "Billing & Subscriptions", icon: CreditCard, tid: "nav-billing" },
  ] },
  {
    label: "RuntimeOS",
    items: [
      { to: "/console/workspace", label: "Agent workspace", icon: Sparkles, tid: "nav-workspace" },
      { to: "/console/approvals", label: "Approvals", icon: PauseCircle, tid: "nav-approvals" },
      { to: "/console/alerts", label: "Security alerts", icon: ShieldAlert, tid: "nav-alerts" },
      { to: "/console/mcp", label: "MCP registry", icon: Server, tid: "nav-mcp" },
      { to: "/console/runtime-analytics", label: "Latency & evals", icon: Gauge, tid: "nav-rt-analytics" },
    ],
  },
  {
    label: "Security",
    items: [
      { to: "/console", label: "Overview", icon: LayoutDashboard, end: true, tid: "nav-overview" },
      { to: "/console/runtime", label: "Runtime", icon: Activity, tid: "nav-runtime" },
      { to: "/console/memory", label: "Memory", icon: Brain, tid: "nav-memory" },
      { to: "/console/escalations", label: "Escalations", icon: AlertTriangle, tid: "nav-escalations" },
    ],
  },
  {
    label: "Policy",
    items: [
      { to: "/console/policies", label: "Policies", icon: ScrollText, tid: "nav-policies" },
      { to: "/console/compliance", label: "Compliance", icon: ShieldCheck, tid: "nav-compliance" },
    ],
  },
  {
    label: "Agents & Access",
    items: [
      { to: "/console/agents", label: "Agents", icon: Bot, tid: "nav-agents" },
      { to: "/console/keys", label: "API keys", icon: KeyRound, tid: "nav-keys" },
      { to: "/console/members", label: "Members", icon: Users, tid: "nav-members" },
    ],
  },
  {
    label: "Integrations",
    items: [
      { to: "/console/connectors", label: "Connectors", icon: Plug, tid: "nav-connectors" },
      { to: "/console/webhooks", label: "Webhooks", icon: Webhook, tid: "nav-webhooks" },
      { to: "/console/sdks", label: "SDKs & Docs", icon: Code2, tid: "nav-sdks" },
    ],
  },
  {
    label: "Observability",
    items: [
      { to: "/console/audit", label: "Audit logs", icon: Search, tid: "nav-audit" },
      { to: "/console/analytics", label: "Analytics", icon: BarChart3, tid: "nav-analytics" },
    ],
  },
  {
    label: "System",
    items: [
      { to: "/console/architecture", label: "Architecture", icon: Network, tid: "nav-architecture" },
      { to: "/console/settings", label: "Settings", icon: Cog, tid: "nav-settings" },
    ],
  },
];

export default function DashboardLayout() {
  const { user } = useAuth();

  return (
    <div className="min-h-screen flex" data-testid="dashboard-layout">
      <aside className="w-[240px] shrink-0 border-r hairline flex flex-col sticky top-0 h-screen">
        <div className="flex items-center gap-2 p-4 pb-5 border-b hairline">
          <div className="w-8 h-8 rounded-lg surface flex items-center justify-center">
            <Shield size={16} className="text-cyan-300" />
          </div>
          <div>
            <div className="font-display text-[15px] leading-none">RuntimeOS</div>
            <div className="text-[10px] text-neutral-500 font-mono-plex mt-1">
              runtime.governance
            </div>
          </div>
        </div>

        <nav className="flex-1 overflow-y-auto px-3 py-3 flex flex-col gap-4">
          {sections.map((s) => (
            <div key={s.label}>
              <div className="text-[10px] uppercase tracking-[0.14em] text-neutral-600 font-mono-plex px-2 mb-1.5">
                {s.label}
              </div>
              <div className="flex flex-col gap-0.5">
                {s.items.map((n) => (
                  <NavLink
                    key={n.to}
                    to={n.to}
                    end={n.end}
                    data-testid={n.tid}
                    className={({ isActive }) =>
                      `sidebar-link ${isActive ? "active" : ""}`
                    }
                  >
                    <n.icon size={14} />
                    {n.label}
                  </NavLink>
                ))}
              </div>
            </div>
          ))}
        </nav>

        <div className="border-t hairline p-3">
          <div className="px-2 pb-1">
            <div className="text-[13px] truncate">{user?.name || user?.email}</div>
            <div className="text-[11px] text-neutral-500 font-mono-plex truncate flex items-center gap-2">
              <span className="capitalize">{user?.role || "member"}</span>
              <span className="text-neutral-700">·</span>
              <span className="truncate">{user?.email}</span>
            </div>
          </div>
        </div>
      </aside>

      <main className="flex-1 min-w-0">
        <Outlet />
      </main>
    </div>
  );
}
