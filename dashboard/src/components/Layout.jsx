import { useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext.jsx";
import { AttainlyLogo } from "./gojiberry/index.js";

export default function Layout() {
  const { user, logout } = useAuth();
  const { pathname } = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const nav = [
    { to: "/", label: "Overview" },
    { to: "/companies", label: "Find companies" },
    { to: "/campaigns", label: "Campaigns" },
    { to: "/evidence", label: "Evidence" },
    { to: "/operations/mailboxes", label: "Mailboxes" },
    ...(["owner", "admin"].includes(user?.role) ? [{ to: "/operations", label: "Operations" }] : []),
    { to: "/billing", label: "Plan & usage" },
  ];
  return (
    <div className="shell">
      <a className="skip-link" href="#workspace">Skip to workspace</a>
      <aside className="sidebar">
        <div className="brand">
          <Link to="/" onClick={() => setMenuOpen(false)} aria-label="Attainly overview">
            <AttainlyLogo size={38} />
          </Link>
          <button className="btn menu-toggle" type="button" aria-controls="workspace-menu"
            aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}>
            {menuOpen ? "Close" : "Menu"}
          </button>
        </div>
        <div className="workspace-menu" data-open={menuOpen} id="workspace-menu">
          <Link to="/explore" className="btn primary new-campaign" onClick={() => setMenuOpen(false)}>
            <span aria-hidden="true">+</span> New campaign
          </Link>
          <nav aria-label="Workspace">
            {nav.map(({ to, label }) => (
              <NavLink key={to} to={to} end={to !== "/campaigns"} onClick={() => setMenuOpen(false)}>
                {label}
              </NavLink>
            ))}
            <a href="/app/handoff.html">Handoff check</a>
          </nav>
          <div className="sidebar-foot">
            <strong>{user?.tenant_name}</strong>
            <span className="muted small">{user?.email}</span>
            <button className="btn" onClick={logout}>Sign out</button>
          </div>
        </div>
      </aside>
      <main className="main" id="workspace" tabIndex={-1}>
        {user?.trial_active && (
          <div className="trial-banner">
            <span>Pro trial · {user.trial_days_left} day{user.trial_days_left === 1 ? "" : "s"} left</span>
            <Link to="/billing">View plan</Link>
          </div>
        )}
        <Outlet key={pathname} />
      </main>
    </div>
  );
}
