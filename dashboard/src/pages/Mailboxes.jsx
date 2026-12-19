import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, getTenantId } from "../api/client.js";
import { connectGoogle } from "../api/connectGoogle.js";
import useResource from "../api/useResource.js";
import { useAuth } from "../contexts/AuthContext.jsx";
import MailboxCheck from "../components/MailboxCheck.jsx";
import GoogleConsent from "../components/GoogleConsent.jsx";
import ReplyMonitor, { GrantNotice } from "../components/ReplyMonitor.jsx";

function callbackError(code) {
  if (code === "missing_refresh_token") return "Google didn’t return ongoing access. Your existing connection is unchanged. Reconnect and grant offline access.";
  if (code === "permissions_reduced") return "Some earlier permissions were missing. Your existing connection is unchanged. Choose the same account and allow the requested permissions.";
  if (code === "wrong_account") return "Choose the same Google account you selected in Mailboxes. No connection was changed.";
  if (code === "access_denied") return "Google access was declined or blocked. Check your account permissions and try again.";
  if (code === "invalid_or_expired_state") return "The connection expired. Start again in this browser.";
  if (["missing_client_secret", "redirect_uri_mismatch"].includes(code)) return "Ask your workspace administrator to check the Google integration.";
  return "Couldn’t confirm the Gmail connection. Try again and allow access to send mail and read replies.";
}

function accessMessage({ gmail, calendar }) {
  if (gmail === "disabled") return "Ask your administrator to enable the Gmail API in Google Cloud.";
  if (gmail !== "verified") return "Gmail access could not be verified. Retry or reconnect this account. Calendar was not checked.";
  if (calendar === "verified") return "Google Calendar availability verified.";
  if (calendar === "disabled") return "Ask your administrator to enable the Google Calendar API in the Google Cloud project used for Gmail.";
  if (calendar === "permission_required") return "Reconnect Gmail and allow Calendar availability and event access.";
  return "Calendar availability could not be verified. Try again.";
}

function AccessResult({ data }) {
  if (data.error) return <p className="error" role="alert">{data.error}</p>;
  const gmail = data.gmail === "verified";
  const calendar = gmail && data.calendar === "verified";
  return (
    <div className={calendar ? "notice notice-good" : "notice"} role="status">
      {gmail && <strong>Gmail address verified. </strong>}
      {accessMessage(data)}
      <div className="small">Checked {new Date(data.checked_at).toLocaleString()}. No email sent or event created.</div>
    </div>
  );
}

// The Google redirect returns to the mailbox list. Save only the campaign ID
// for this workspace and tab. The return path is always a local route.
function returnCampaign(params) {
  let candidate = params.get("campaign");
  if (!candidate && (params.has("connected") || params.has("error") || params.has("oauth_error"))) {
    try {
      const saved = JSON.parse(sessionStorage.getItem(`review:${getTenantId()}`));
      if (saved?.expires > Date.now()) candidate = saved.id;
    } catch { /* Storage is optional. The campaign list remains available. */ }
  }
  return candidate && /^[\w-]+$/.test(candidate) ? candidate : "";
}

export default function Mailboxes() {
  const { user } = useAuth();
  const [params] = useSearchParams();
  const [back] = useState(() => returnCampaign(params));
  const mail = useResource("/api/mailboxes");
  const [busy, setBusy] = useState("");
  const [access, setAccess] = useState(null);
  const [consent, setConsent] = useState(null);
  const code = params.get("error") || params.get("oauth_error");
  const [error, setError] = useState(() => code ? callbackError(code) : "");
  const [notice, setNotice] = useState(() => {
    if (code || params.get("connected") !== "1") return "";
    if (params.get("warning") === "missing_refresh_token") return "Google didn’t grant ongoing access. Reconnect Gmail and approve the requested permissions.";
    return "Back from Google. Review the saved permissions for this account.";
  });
  const rows = mail.data || [];
  const awaitingWorker = rows.some((m) => ["requested", "checking"].includes(m.monitor?.proof_state));
  const monitoring = rows.some((m) => Boolean(m.monitor?.sender_owned));
  useEffect(() => {
    if (!monitoring || mail.loading || busy) return;
    const timer = window.setTimeout(mail.refresh, awaitingWorker ? 10000 : 60000);
    return () => window.clearTimeout(timer);
  }, [monitoring, mail.loading, busy, mail.refresh, awaitingWorker]);
  const showCheck = user?.role === "owner" && rows.length > 0;
  const check = useResource(showCheck ? "/api/mailbox-check" : null);
  const disabled = Boolean(busy) || mail.loading;
  function refresh() {
    setAccess(null);
    mail.refresh();
    check.refresh();
  }

  async function run(action, operation) {
    if (disabled) return;
    setBusy(action);
    setAccess(null);
    setNotice("");
    setError("");
    try {
      const result = await operation();
      if (result) setNotice(result);
      if (action !== "connect") refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  }

  async function verify(m) {
    if (disabled) return;
    setBusy("access-" + m.id);
    setAccess(null);
    setNotice("");
    setError("");
    try {
      const result = await api.post("/api/mailbox-check/access", { sender_id: m.id });
      if (result?.sender_id !== m.id || !Number.isFinite(Date.parse(result.checked_at))) throw new Error();
      setAccess(result);
    } catch (e) {
      setAccess({ sender_id: m.id, error: e.status && e.status < 500 ? e.message : "Couldn’t check Google access. Try again." });
    } finally {
      setBusy("");
    }
  }

  function connect(includeCalendar) {
    const mailboxId = consent?.id;
    setConsent(null);
    run("connect", async () => {
      try {
        const key = `review:${getTenantId()}`;
        if (back) sessionStorage.setItem(key, JSON.stringify({ id: back, expires: Date.now() + 20 * 60000 }));
        else sessionStorage.removeItem(key);
      } catch { /* Connection also works without session storage. */ }
      await connectGoogle("mailboxes", mailboxId, includeCalendar);
      return "Opening Google…";
    });
  }

  function remove(m) {
    if (!window.confirm(`Disconnect ${m.email_address}? This stops sending and checking replies from this mailbox.`)) return;
    run("remove", async () => {
      await api.del(`/api/mailboxes/${m.id}`);
      return `Disconnected ${m.email_address}.`;
    });
  }

  function change(m) {
    const action = m.status === "paused" ? "resume" : "pause";
    run(action, async () => {
      const result = await api.post(`/api/mailboxes/${m.id}/${action}`, {});
      if (!result.ok) throw new Error("Mailbox change was not confirmed. Refresh and try again.");
      return `${m.email_address} is ${result.status}.`;
    });
  }

  return (
    <div>
      {back && <Link className="eyebrow" to={`/campaigns/${back}?setup=1`}>Back to campaign review</Link>}
      <div className="page-head">
        <div>
          <h1>Mailboxes</h1>
          <p className="muted">Give Attainly permission to send approved emails and read replies. Signing in with Google is a separate step.</p>
        </div>
        <div className="actions">
          <button className="btn" onClick={refresh} disabled={disabled}>{mail.loading ? "Checking…" : "Refresh"}</button>
          <button className="btn primary" disabled={disabled} onClick={() => setConsent({})}>
            {busy === "connect" ? "Connecting…" : "Connect Gmail"}
          </button>
        </div>
      </div>
      {consent && <GoogleConsent mailbox={consent} onCancel={() => setConsent(null)} onProceed={connect} />}
      {(error || mail.error) && <p className="error" role="alert">{error || mail.error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}
      {mail.data?.length === 0 && (
        <section className="card empty">
          <h2>No mailboxes connected</h2>
          <p>You can save a message and import contacts now. Connect a Gmail account before activating a campaign.</p>
          <Link to={back ? `/campaigns/${back}?setup=1` : "/campaigns"}>{back ? "Review campaign" : "View campaigns"}</Link>
        </section>
      )}
      {showCheck && <MailboxCheck resource={check} rows={rows} disabled={disabled || Boolean(mail.error)}
        setBusy={setBusy} refresh={refresh} />}
      {showCheck && <p className="small muted">A mailbox test checks one conversation. For a wider check,
        {" "}<Link to="/evidence?view=placement">set up an inbox placement panel</Link>.</p>}
      {rows.map((m) => (
        <article className="card mailbox" key={m.id}>
          <div className="section-head">
            <h2>{m.email_address}</h2>
            <span className={m.ready_for_campaign ? "muted" : "check-fail"}>
              {m.ready_for_campaign ? "Gmail permissions saved" : m.status === "paused" ? "Paused" : "Reconnect required"}
            </span>
          </div>
          <p>{m.provider} · {m.status} · {m.emails_sent_today ?? "—"} of {m.max_emails_per_day ?? "—"} sent today</p>
          {m.provider === "gmail" && m.status !== "paused" && <GrantNotice grant={m.grant} />}
          <ReplyMonitor mailbox={m} run={run} disabled={disabled || Boolean(mail.error)} />
          {!m.ready_for_campaign && m.status !== "paused" && (
            <p className="notice">Reconnect this account and grant permission to send messages and read replies.</p>
          )}
          {check.data?.live && check.data.senders.includes(m.id) && !check.error && !mail.error && (
            <div className="mailbox-access">
              <div className="actions">
                <button className="btn" disabled={disabled || check.loading} onClick={() => verify(m)}
                  aria-label={`Check Google access for ${m.email_address}`}>
                  {busy === "access-" + m.id ? "Checking Google…" : "Check Google access"}
                </button>
                <span className="muted small">Verify the Gmail address and Calendar availability without sending anything.</span>
              </div>
              {access?.sender_id === m.id && <AccessResult data={access} />}
            </div>
          )}
          <div className="actions">
            {m.provider === "gmail" && (
              <button className="btn" disabled={disabled} onClick={() => setConsent(m)}
                aria-label={`Reconnect Gmail for ${m.email_address}`}>Reconnect Gmail</button>
            )}
            {["paused", "active"].includes(m.status) && (
              <button className="btn" disabled={disabled} onClick={() => change(m)}>{m.status === "paused" ? "Resume" : "Pause"}</button>
            )}
            <button className="btn danger" disabled={disabled} onClick={() => remove(m)}>Disconnect</button>
          </div>
        </article>
      ))}
      <p className="small muted"><Link to="/privacy">Google access, retention and removal</Link></p>
    </div>
  );
}
