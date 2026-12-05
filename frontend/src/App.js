import {useState} from "react";
import api from "@/lib/api";
import Verify from "@/pages/Verify";
import Billing from "@/pages/Billing";
import { FinanceOverview, MakePayment, Merchants, PaymentGovernance, Transactions, FinanceInvoices } from "@/pages/Finance";
import "@/App.css";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { AuthProvider, useAuth } from "@/lib/auth";
import { Toaster } from "sonner";
import DashboardLayout from "@/pages/DashboardLayout";
import Overview from "@/pages/Overview";
import Agents from "@/pages/Agents";
import Policies from "@/pages/Policies";
import Runtime from "@/pages/Runtime";
import AuditLogs from "@/pages/AuditLogs";
import Analytics from "@/pages/Analytics";
import Escalations from "@/pages/Escalations";
import Settings from "@/pages/Settings";
import ApiKeys from "@/pages/ApiKeys";
import Connectors from "@/pages/Connectors";
import Webhooks from "@/pages/Webhooks";
import Members from "@/pages/Members";
import Compliance from "@/pages/Compliance";
import SDKs from "@/pages/SDKs";
import Architecture from "@/pages/Architecture";
import Playground from "@/pages/Playground";
import Memory from "@/pages/Memory";
import Workspace from "@/pages/Workspace";
import McpRegistry from "@/pages/McpRegistry";
import Approvals from "@/pages/Approvals";
import SecurityAlerts from "@/pages/SecurityAlerts";
import RuntimeAnalytics from "@/pages/RuntimeAnalytics";
// Public marketing pages
import Home from "@/pages/public/Home";
import Product from "@/pages/public/Product";
import Pricing from "@/pages/public/Pricing";
import Docs from "@/pages/public/Docs";
import Security from "@/pages/public/Security";
import Customers from "@/pages/public/Customers";
import Benchmarks from "@/pages/public/Benchmarks";
import Pilot, { PilotThanks } from "@/pages/public/Pilot";
import PricingSuccess from "@/pages/public/PricingSuccess";

function Protected({ children }) {
  const { user, refresh } = useAuth();
  const [email,setEmail]=useState(""); const [password,setPassword]=useState(""); const [error,setError]=useState("");
  if (user === null)
    return (
      <div className="min-h-screen flex items-center justify-center text-neutral-500 font-mono-plex text-sm">
        loading…
      </div>
    );
  if (!user)
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-2 text-neutral-500 font-mono-plex text-sm">
        <form className="surface border hairline rounded-xl p-8 space-y-4 w-full max-w-sm" onSubmit={async e=>{e.preventDefault();try{const {data}=await api.post('/auth/login',{email,password});localStorage.setItem('gov_token',data.token);await refresh()}catch{setError('Sign-in failed. Check credentials and API connection.')}}}>
          <h1 className="text-xl text-white">AgentFlow sign in</h1>
          <input className="bg-transparent border hairline rounded p-3 w-full" type="email" required placeholder="Email" value={email} onChange={e=>setEmail(e.target.value)}/>
          <input className="bg-transparent border hairline rounded p-3 w-full" type="password" required placeholder="Password" value={password} onChange={e=>setPassword(e.target.value)}/>
          <button className="btn-primary w-full">Sign in</button><p role="alert">{error}</p>
          <p className="text-xs text-neutral-500" data-testid="judge-demo-hint">Judges: sign in with the judge demo credentials provided with the submission. That account is in a separate, isolated demo workspace.</p>
        </form>
      </div>
    );
  return children;
}

function App() {
  return (
    <div className="App">
      <AuthProvider>
        <BrowserRouter>
          <Toaster
            theme="dark"
            position="top-right"
            toastOptions={{
              style: {
                background: "#111",
                border: "1px solid rgba(255,255,255,0.1)",
                color: "#f3f4f6",
              },
            }}
          />
          <Routes>
            {/* Public marketing site */}
            <Route path="/" element={<Home />} />
            <Route path="/product" element={<Product />} />
            <Route path="/pricing" element={<Pricing />} />
            <Route path="/pricing/success" element={<PricingSuccess />} />
            <Route path="/docs" element={<Docs />} />
            <Route path="/security" element={<Security />} />
            <Route path="/customers" element={<Customers />} />
            <Route path="/benchmarks" element={<Benchmarks />} />
            <Route path="/pilot" element={<Pilot />} />
            <Route path="/pilot/thanks" element={<PilotThanks />} />
            <Route path="/playground" element={<Playground />} />

            {/* Legacy link target — the product no longer requires signing in */}
            <Route path="/auth" element={<Navigate to="/console" replace />} />

            {/* Dashboard (protected) */}
            <Route
              path="/console"
              element={
                <Protected>
                  <DashboardLayout />
                </Protected>
              }
            >
              <Route index element={<Overview />} />
              <Route path="verify" element={<Verify />} />
              <Route path="billing" element={<Billing />} />
              <Route path="finance" element={<FinanceOverview />} />
              <Route path="finance/pay" element={<MakePayment />} />
              <Route path="finance/merchants" element={<Merchants />} />
              <Route path="finance/governance" element={<PaymentGovernance />} />
              <Route path="finance/transactions" element={<Transactions />} />
              <Route path="finance/invoices" element={<FinanceInvoices />} />
              <Route path="workspace" element={<Workspace />} />
              <Route path="mcp" element={<McpRegistry />} />
              <Route path="approvals" element={<Approvals />} />
              <Route path="alerts" element={<SecurityAlerts />} />
              <Route path="runtime-analytics" element={<RuntimeAnalytics />} />
              <Route path="agents" element={<Agents />} />
              <Route path="policies" element={<Policies />} />
              <Route path="runtime" element={<Runtime />} />
              <Route path="memory" element={<Memory />} />
              <Route path="audit" element={<AuditLogs />} />
              <Route path="analytics" element={<Analytics />} />
              <Route path="escalations" element={<Escalations />} />
              <Route path="keys" element={<ApiKeys />} />
              <Route path="connectors" element={<Connectors />} />
              <Route path="webhooks" element={<Webhooks />} />
              <Route path="members" element={<Members />} />
              <Route path="compliance" element={<Compliance />} />
              <Route path="sdks" element={<SDKs />} />
              <Route path="architecture" element={<Architecture />} />
              <Route path="settings" element={<Settings />} />
            </Route>

            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </div>
  );
}

export default App;
