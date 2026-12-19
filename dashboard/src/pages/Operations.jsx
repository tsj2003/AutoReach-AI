import { useState } from "react";
import { Link } from "react-router-dom";
import useResource from "../api/useResource.js";

export default function Operations() {
  const summary = useResource("/api/operations/mission-control");
  const [checking, setChecking] = useState(false);
  const checks = useResource(checking ? "/api/operations/readiness?deep=true" : null);
  const data = summary.data;
  const stats = data && [
    ["Blocked launches", data.blocked_launch_count],
    ["Pending approvals", data.pending_approval_count],
    ["Meetings booked", data.booked_meeting_count],
    ["Over budget", data.budget_risk_count],
  ];

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Operations</h1>
          <p className="muted">Review campaign blockers and check service availability.</p>
        </div>
        <div className="actions">
          <button className="btn" onClick={summary.refresh} disabled={summary.loading}>Refresh</button>
          <Link className="btn" to="/operations/mailboxes">Mailboxes</Link>
          <Link className="btn" to="/operations/onboarding">Register a pilot</Link>
        </div>
      </div>
      {summary.loading && <p role="status">Loading operations…</p>}
      {summary.error && <p className="error" role="alert">{summary.error}</p>}
      {data && (
        <>
          <div className="stat-grid">
            {stats.map(([label, value]) => (
              <div className="stat-card" key={label}>
                <div className="stat-label">{label}</div>
                <div className="stat-value">{value}</div>
              </div>
            ))}
          </div>
          <section className="card">
            <h2>Blocked launches</h2>
            {!data.blocked_launches.length && <p className="muted">No blocked campaigns recorded.</p>}
            <ul className="event-list">
              {data.blocked_launches.map((campaign) => (
                <li key={campaign.campaign_id}>
                  <Link to={`/campaigns/${campaign.campaign_id}`}>{campaign.customer_name}</Link>
                  <span>{campaign.failed_keys.length} failed checks</span>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
      <section className="card">
        <div className="section-head">
          <h2>Service availability</h2>
          <button className="btn" disabled={checks.loading} onClick={() => checking ? checks.refresh() : setChecking(true)}>
            {checks.loading ? "Checking…" : "Run service checks"}
          </button>
        </div>
        {checks.error && <p className="error" role="alert">Service checks failed. {checks.error}</p>}
        {checks.data && !checks.error && (
          <>
            <p role="status">{checks.data.is_production_ready
              ? "All required service checks passed."
              : `${checks.data.missing_required?.length ?? "Some"} required checks failed.`}</p>
            <ul className="launch-checks">
              {checks.data.checks.map((check) => (
                <li key={check.key}><div><strong>{check.label}</strong><p className="muted small">{check.detail}</p></div><span>{check.status}</span></li>
              ))}
            </ul>
          </>
        )}
      </section>
    </div>
  );
}
