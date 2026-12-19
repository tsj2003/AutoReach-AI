import { useState } from "react";
import { Link } from "react-router-dom";
import useResource from "../api/useResource.js";
import { money } from "../api/campaign.js";

export default function Campaigns() {
  const list = useResource("/api/campaigns");
  const [query, setQuery] = useState("");
  const visible = list.data?.filter((campaign) =>
    campaign.customer_name.toLowerCase().includes(query.trim().toLowerCase()));
  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Campaigns {list.data && `(${list.data.length})`}</h1>
          <p className="muted">Open a campaign to check readiness, review drafts or export its records.</p>
        </div>
        <div className="actions">
          <button className="btn" disabled={list.loading} onClick={list.refresh}>Refresh</button>
          <Link className="btn primary" to="/explore">New campaign</Link>
        </div>
      </div>
      {list.error && <p className="error" role="alert">{list.error} <button className="btn" onClick={list.refresh}>Retry</button></p>}
      {list.loading && <p role="status">Loading campaigns…</p>}
      {list.data?.length === 0 && (
        <section className="card empty">
          <h2>No current campaigns</h2>
          <p>Start with a message and add your contacts. Each campaign begins paused.</p>
          <Link to="/explore">Write your first message</Link>
        </section>
      )}
      {list.data?.length > 1 && (
        <label className="filter">Find a campaign
          <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
      )}
      {query && !visible?.length && <p className="card muted">No campaigns match that name.</p>}
      {visible?.map((campaign) => (
        <article className="card campaign-row" key={campaign.id}>
          <div className="section-head">
            <h2><Link to={`/campaigns/${campaign.id}`}>{campaign.customer_name}</Link></h2>
            <span className={`pill ${campaign.linkedin_paused || campaign.status === "paused" ? "pill-paused" : ""}`}>
              {campaign.linkedin_paused ? "Email needed" : campaign.status === "active" ? "Marked active" : campaign.status}
            </span>
          </div>
          <p className="muted">{campaign.icp_description || "Audience not set"}</p>
          <div className="section-head">
            <span>{campaign.pnl?.booked_count ?? "—"} booked · {campaign.pnl?.qualified_count ?? "—"} qualified · {money(campaign.monthly_budget_cents)} budget</span>
            <div className="actions">
              <Link className="btn small" to={`/campaigns/${campaign.id}/contacts`}>Contacts</Link>
              <Link className="btn small" to={`/campaigns/${campaign.id}/inbox`}>Inbox</Link>
              <Link className="btn small" to={`/campaigns/${campaign.id}`}>Review</Link>
            </div>
          </div>
        </article>
      ))}
      <p className="muted small">Cancelled campaigns remain in <Link to="/">Overview</Link>.</p>
    </div>
  );
}
