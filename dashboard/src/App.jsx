import { Component, lazy, Suspense, useEffect } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./contexts/AuthContext.jsx";
import Layout from "./components/Layout.jsx";
import Login from "./pages/Login.jsx";
import Signup from "./pages/Signup.jsx";
import Landing from "./pages/Landing.jsx";
import Privacy from "./pages/Privacy.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import Campaigns from "./pages/Campaigns.jsx";
import Explore from "./pages/Explore.jsx";
import CampaignDetail from "./pages/CampaignDetail.jsx";
import Contacts from "./pages/Contacts.jsx";
import Inbox from "./pages/Inbox.jsx";
import Billing from "./pages/Billing.jsx";
import OperationsOnboarding from "./pages/OperationsOnboarding.jsx";
import Operations from "./pages/Operations.jsx";
import Mailboxes from "./pages/Mailboxes.jsx";
import Evidence from "./evidence/Evidence.jsx";
import Observe from "./evidence/Observe.jsx";

const Market = lazy(() => import("./market/Market.jsx"));

class MarketBoundary extends Component {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (!this.state.failed) return this.props.children;
    return <main className="center"><section className="card" role="alert">
      <h1>Company search couldn’t open.</h1>
      <p>Reload to get the latest version. Unsaved selections will be lost.</p>
      <button className="btn primary" onClick={() => window.location.reload()}>Reload search</button>
      <Link className="btn" to="/">Back to Attainly</Link>
    </section></main>;
  }
}

function Protected({ children }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="center muted" role="status">Opening your workspace…</div>;
  if (!user) return <Navigate to="/landing" replace />;
  return children;
}

function Unavailable() {
  const { user } = useAuth();
  return (
    <main className="center">
      <section className="card">
        <h1>This page isn’t available.</h1>
        <p>Find your messages, contacts and replies inside each campaign.</p>
        <Link className="btn primary" to={user ? "/campaigns" : "/landing"}>
          {user ? "Open campaigns" : "Back to Attainly"}
        </Link>
      </section>
    </main>
  );
}

export default function App() {
  const { pathname, hash } = useLocation();
  useEffect(() => {
    if (!hash) window.scrollTo(0, 0);
  }, [pathname, hash]);
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<Signup />} />
      <Route path="/landing" element={<Landing />} />
      <Route path="/privacy" element={<Privacy />} />
      <Route path="/observe" element={<Observe key={hash} />} />
      <Route path="/companies" element={<MarketBoundary>
        <Suspense fallback={<main className="center" role="status">Opening company search…</main>}><Market /></Suspense>
      </MarketBoundary>} />
      <Route path="/" element={<Protected><Layout /></Protected>}>
        <Route index element={<Dashboard />} />
        <Route path="evidence" element={<Evidence />} />
        <Route path="explore" element={<Explore />} />
        <Route path="campaigns" element={<Campaigns />} />
        <Route path="campaigns/:id" element={<CampaignDetail />} />
        <Route path="campaigns/:id/edit" element={<Explore />} />
        <Route path="campaigns/:id/contacts" element={<Contacts />} />
        <Route path="campaigns/:id/inbox" element={<Inbox />} />
        <Route path="onboarding" element={<Navigate to="/explore" replace />} />
        <Route path="operations/onboarding" element={<OperationsOnboarding />} />
        <Route path="operations" element={<Operations />} />
        <Route path="operations/mailboxes" element={<Mailboxes />} />
        <Route path="integrations" element={<Navigate to="/operations/mailboxes" replace />} />
        <Route path="analytics" element={<Navigate to="/" replace />} />
        <Route path="billing" element={<Billing />} />
      </Route>
      <Route path="*" element={<Unavailable />} />
    </Routes>
  );
}
