import { Link, Navigate, useSearchParams } from "react-router-dom";
import { money } from "../api/campaign.js";
import useResource from "../api/useResource.js";
import { MailboxAlert } from "../components/ReplyMonitor.jsx";

export default function Dashboard() {
  const [params] = useSearchParams();
  const summary = useResource("/api/analytics/dashboard");
  const mail = useResource("/api/mailboxes");
  const usage = useResource("/api/billing/usage");
  const site = params.get("onboarding_website");
  if (site) return <Navigate to={`/explore?website=${encodeURIComponent(site)}`} replace />;

  const totals = summary.data?.totals;
  const history = summary.data?.campaigns || [];
  const limits = usage.data?.usage;
  const current = history.filter((c) => c.status !== "cancelled");
  const cancelled = history.filter((c) => c.status === "cancelled");
  const ready = mail.data?.filter((m) => m.ready_for_campaign).length;
  const atLimit = limits && limits.campaigns >= limits.campaigns_limit;
  const cards = totals && [
    ["Meetings booked", totals.total_booked],
    ["Qualified", totals.total_qualified],
    ["Qualified value", money(totals.total_revenue_cents)],
    ["Estimated cost", money(totals.total_cost_cents)],
  ];

  return (
    <div className="overview">
      <div className="page-head">
        <div>
          <h1>Overview</h1>
          <p className="muted">Review campaign activity and recorded outcomes.</p>
        </div>
        <Link className="btn primary" to={atLimit ? "/billing" : "/explore"}>{atLimit ? "View plan" : "New campaign"}</Link>
      </div>
      {[[summary, "campaigns"], [mail, "mailboxes"], [usage, "usage"]].map(([resource, label]) => resource.error && (
        <p key={label} className="error" role="alert">Couldn’t load {label}. {resource.error} <button className="btn" onClick={resource.refresh}>Retry</button></p>
      ))}
      {summary.loading && <p role="status">Loading campaign activity…</p>}
      {!mail.error && <MailboxAlert mailboxes={mail.data} />}
      {totals && (
        <>
          <section className="card overview-next">
            <div>
              <p className="eyebrow">{current.length ? "Campaigns" : "Getting started"}</p>
              <h2>{current.length ? `${current.length} current · ${totals.active_campaigns} marked active` : "Prepare your first message"}</h2>
              <p className="muted">{current.length
                ? "Open a campaign to review checks, approve drafts and follow up on replies."
                : "Write your offer, add contacts and review the launch checks. Connect Gmail when you’re ready."}</p>
            </div>
            <Link className="btn" to={current.length ? "/campaigns" : "/explore"}>{current.length ? "View campaigns" : "Write a message"}</Link>
          </section>
          {ready === 0 && <p className="notice">No Gmail mailbox is ready for campaigns. <Link to="/operations/mailboxes">Review mailboxes</Link></p>}
          {atLimit && <p className="notice">You’re using all {limits.campaigns_limit} campaign slots. <Link to="/billing">Review usage</Link></p>}
          <div className="section-head"><h2>All-time outcomes</h2><Link to="/evidence">Compare segments</Link></div>
          <div className="stat-grid">
            {cards.map(([label, value]) => (
              <div key={label} className="stat-card">
                <div className="stat-label">{label}</div>
                <div className="stat-value">{value ?? "—"}</div>
              </div>
            ))}
          </div>
          <p className="muted small">Includes cancelled campaigns. Estimated costs exclude mailbox subscriptions.</p>
          {current.length > 0 && (
            <section className="card">
              <div className="section-head"><h2>Campaigns</h2><Link to="/campaigns">View all</Link></div>
              <ul className="event-list">
                {current.slice(0, 6).map((c) => (
                  <li key={c.id}><Link to={`/campaigns/${c.id}`}>{c.name}</Link><span>{c.qualified} qualified</span></li>
                ))}
              </ul>
            </section>
          )}
          {Boolean(cancelled.length) && (
            <details className="card">
              <summary>Cancelled campaigns ({cancelled.length})</summary>
              <ul className="event-list">
                {cancelled.map((c) => (
                  <li key={c.id}><Link to={`/campaigns/${c.id}`}>{c.name}</Link><span>{c.qualified} qualified</span></li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}
