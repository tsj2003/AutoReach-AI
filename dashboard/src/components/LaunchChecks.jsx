import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client.js";

const labels = {
  budget_guardrail: "Monthly budget",
  contactable_prospects: "Eligible contact",
  dns_preflight: "Sending domain",
  hitl_configured: "Approval required",
  mailbox_ready: "Gmail permissions",
};

function CheckResult({ item }) {
  const detail = item.key === "signal_matrix" && !item.passed
    ? "Add a permitted contact or import your list."
    : item.detail;
  return (
    <li>
      <div>
        <strong>{labels[item.key] || item.label}</strong>
        {!item.passed && <p className="muted small">{detail}</p>}
      </div>
      <span className={item.passed ? "check-pass" : "check-fail"}>
        {!item.passed ? "Action needed" : item.key === "mailbox_ready" ? "On file" : "Ready"}
      </span>
    </li>
  );
}

export default function LaunchChecks({ campaign, mail, checks, run, busy, refresh, ready }) {
  const [permitted, setPermitted] = useState(false);
  const [selection, setSelection] = useState("");
  const id = campaign.id;
  const active = campaign.status === "active";
  const preflight = campaign.deliverability_preflight || {};
  const items = checks.data?.items || [];
  const domains = [...new Set((mail.data || []).filter((row) => row.ready_for_campaign)
    .map((row) => row.email_address?.split("@")[1]?.toLowerCase()).filter(Boolean))];
  const defaultDomain = domains.includes(preflight.domain) ? preflight.domain : domains[0] || "";
  const domain = domains.includes(selection) ? selection : defaultDomain;
  const pendingDomain = Boolean(domain && domain !== preflight.domain);
  const needsConfirmation = !active || !campaign.audience_confirmed;
  const canLaunch = ready && !pendingDomain && (!needsConfirmation || permitted);
  const url = `/api/operations/campaigns/${id}`;
  const check = () => run("dns", async () => {
    const result = await api.post(`${url}/deliverability-preflight`, { domain });
    if (!result.is_safe_to_send) throw new Error(`Domain checks failed. ${(result.failure_reasons || []).join(" ")}`);
    return `Checked SPF and DMARC for ${domain}.`;
  });
  const launch = () => run("launch", async () => {
    if (!canLaunch) return;
    if (needsConfirmation) {
      const result = await api.post(`${url}/activate`, {
        permission_confirmed: permitted, contact_count: campaign.prospect_count,
        audience_revision: checks.data?.audience_revision,
      });
      if (!result.is_launch_ready) throw new Error("The campaign failed its launch checks. Review the checklist below.");
      setPermitted(false);
    }
    try {
      const { result } = await api.post(`/api/campaigns/${id}/tick`, {});
      const count = result?.planned ?? 0;
      return `Campaign active. ${count === 1 ? "One new email planned." : `${count} new emails planned.`} Review individual drafts as they become due.`;
    } catch (e) {
      throw new Error(`The campaign is active. Draft preparation was not confirmed. ${e.message}`);
    }
  });

  return (
    <section className="card input-panel launch-panel" aria-labelledby="launch-heading">
      <div className="section-head">
        <h2 id="launch-heading">Launch checks</h2>
        <button className="btn small" disabled={busy || checks.loading || mail.loading} onClick={refresh}>
          {checks.loading || mail.loading ? "Checking…" : "Refresh checks"}
        </button>
      </div>
      {checks.error && <div className="error" role="alert">Couldn’t confirm launch readiness. {checks.error}</div>}
      {mail.error && <div className="error" role="alert">Couldn’t load mailboxes. {mail.error}</div>}
      {!mail.error && !mail.loading && !domains.length && (
        <div className="mailbox-cta">
          <p>Connect an active Gmail account with permission to send and read replies.</p>
          <Link className="btn" to={`/operations/mailboxes?campaign=${encodeURIComponent(id)}`}>
            {mail.data?.length ? "Review mailboxes" : "Connect Gmail"}
          </Link>
        </div>
      )}
      {Boolean(domains.length) && (
        <>
          <p className="muted small">Saved permissions can expire. <Link to={`/operations/mailboxes?campaign=${encodeURIComponent(id)}`}>Check Google access</Link> before sending.</p>
          <label htmlFor="launch-domain">Sending domain</label>
          <div className="site-input">
            <select id="launch-domain" value={domain} disabled={busy}
              onChange={(e) => { setPermitted(false); setSelection(e.target.value); }}>
              {domains.map((d) => <option key={d}>{d}</option>)}
            </select>
            <button className="btn" disabled={busy || mail.loading} onClick={check}>
              {busy === "dns" ? "Checking…" : "Check domain"}
            </button>
          </div>
          {pendingDomain && <p className="muted small">Run the domain check before launch. Passing checks cannot guarantee inbox placement.</p>}
          {preflight.checked_at && (
            <p className="muted small">Last checked {preflight.domain} · {new Date(preflight.checked_at).toLocaleString()}</p>
          )}
        </>
      )}
      {preflight.warnings?.map((warning) => <p key={warning} className="notice">{warning}</p>)}
      {!checks.error && (
        <ul className="launch-checks">
          {items.map((item) => <CheckResult item={item} key={item.key} />)}
        </ul>
      )}
      {needsConfirmation && (
        <label className="permission">
          <input type="checkbox" checked={permitted} disabled={busy || !campaign.prospect_count}
            onChange={(e) => setPermitted(e.target.checked)} />
          <span>I have permission to email these contacts.</span>
        </label>
      )}
      <button className="btn primary" onClick={launch} disabled={busy || !canLaunch}>
        {busy === "launch" ? "Preparing drafts…" : !active ? "Activate & prepare drafts" : needsConfirmation ? "Confirm & prepare drafts" : "Prepare more drafts"}
      </button>
      <p className="small muted">Each email needs your approval before it can be sent.</p>
    </section>
  );
}
