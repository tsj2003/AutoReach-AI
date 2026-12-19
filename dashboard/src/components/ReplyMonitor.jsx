import { api } from "../api/client.js";
import { Link } from "react-router-dom";

const when = (text) => new Date(text).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const stamp = (ms) => new Date(ms).toISOString().replace(/[-:]/g, "").split(".")[0] + "Z";

// Download only. No write to Google Calendar, guest data or mailbox identifiers.
function reminder(due, now) {
  const start = Math.max(now + 60000, due - 86400000);
  const text = ["BEGIN:VCALENDAR", "PRODID:-//Attainly//Gmail renewal//EN", "VERSION:2.0", "BEGIN:VEVENT",
    "UID:renew-" + due + "@attainly.local", "DTSTAMP:" + stamp(now), "DTSTART:" + stamp(start),
    "DTEND:" + stamp(start + 600000), "SUMMARY:Review Gmail access in Attainly", "CLASS:PRIVATE",
    "DESCRIPTION:Open Mailboxes in Attainly to review Google access.", "BEGIN:VALARM", "TRIGGER:PT0S",
    "ACTION:DISPLAY", "DESCRIPTION:Review Gmail access", "END:VALARM", "END:VEVENT", "END:VCALENDAR", "",
  ].join("\r\n");
  return "data:text/calendar;charset=utf-8," + encodeURIComponent(text);
}

export function GrantNotice({ grant }) {
  if (!grant) return null;
  const now = Date.now();
  const due = Date.parse(grant.review_by);
  const testing = grant.audience === "testing";
  if (grant.state === "reconnect") return <p role="alert" className="notice">
    Google declined the last renewal. Reconnect Gmail before sending or checking replies.
  </p>;
  if (!Number.isFinite(due) && !testing && !grant.switch_available) return null;
  return <div className="notice small">
    {grant.switch_available && <p><strong>A separate Attainly connection is ready.</strong> Use Reconnect Gmail and choose
      this same account. Your current connection stays in place until Google confirms the replacement.
      {grant.next_audience === "testing" && " The new connection is still in Google Testing."}</p>}
    {(testing || Number.isFinite(due)) && <><strong>{testing ? "Google test connection" : "Time-limited Google access"}</strong>
    {testing && <> · <a href="https://developers.google.com/identity/protocols/oauth2#expiration"
      target="_blank" rel="noreferrer">Seven-day consent window</a></>}
    <div>{Number.isFinite(due)
      ? due <= now ? "Renewal due. Reconnect this account before sending or checking replies."
        : "Reconnect by " + when(due) + " to avoid interrupted checks."
      : "The original consent date is unavailable. Reconnect before relying on automatic checks."}</div>
    {due > now + 600000 && <a href={reminder(due, now)} download="attainly-renewal.ics">Download a private reminder</a>}
    {testing && !Number.isFinite(due) && <a href={reminder(now + 2 * 86400000, now)}
      download="attainly-check-access.ics">Download a reminder to review access tomorrow</a>}</>}
  </div>;
}

export function MailboxAlert({ mailboxes }) {
  const rows = (mailboxes || []).filter(m => m.status === "active" && m.provider === "gmail" && m.monitor?.sender_owned);
  const interrupted = rows.some(m => ["due", "reconnect"].includes(m.grant?.state) ||
    (m.monitor.enabled && (!m.monitor.worker_at || !m.ready_for_campaign || ["incomplete", "reconnect"].includes(m.monitor.outcome))));
  const review = rows.some(m => m.grant?.state === "soon" || m.grant?.switch_available ||
    (m.grant?.audience === "testing" && !m.grant.review_by));
  if (!interrupted && !review) return null;
  return <p className="notice" role="status">
    {interrupted ? "Gmail access or reply checks need attention before you follow up." :
      "Review your Google connection to keep replies and scheduling working."}
    {" "}<Link to="/operations/mailboxes">Review Gmail access</Link>
  </p>;
}

function Progress({ status: s }) {
  if (s.outcome === "reconnect") return <>Reconnect Gmail. The last automatic check failed.</>;
  if (s.outcome === "incomplete") return <>Check incomplete. Review Gmail before following up.</>;
  if (!s.threads) return <>Waiting for a sent thread in an active campaign.</>;
  if (!s.last_success) return <>Waiting for the first successful Gmail read.</>;
  return <>Last pass read {s.reads} {s.reads === 1 ? "thread" : "threads"} and recorded {s.replies} new {s.replies === 1 ? "reply" : "replies"}.</>;
}

function Proof({ status: s, disabled, request }) {
  const pending = ["requested", "checking"].includes(s.proof_state);
  const recent = Date.now() - Date.parse(s.proof_at) < 300000;
  const matched = s.proof_state === "matched";
  return <div className="monitor-proof">
    <div>
      <strong>Test the background worker</strong>
      <p>Check only the message IDs in your last replied mailbox test. No message content, new email or invite.</p>
      {pending && <p role="status">Waiting for the background check…</p>}
      {matched && <p role="status" className="check-pass">Test thread and reply matched · {when(s.proof_at)}. Excluded from campaign results.</p>}
      {["unverified", "expired"].includes(s.proof_state) &&
        <p role="alert">Couldn’t confirm the test thread. Check your connection and retry after five minutes.</p>}
    </div>
    <button className="btn small" disabled={disabled || pending || !s.worker_at || recent} onClick={request}>
      Check test thread
    </button>
  </div>;
}

export default function ReplyMonitor({ mailbox, run, disabled }) {
  const s = mailbox.monitor;
  if (!s?.sender_owned || (mailbox.status === "paused" && !s.enabled)) return null;
  const path = "/api/mailboxes/" + encodeURIComponent(mailbox.id) + "/monitor";
  const ready = Boolean(s.worker_at && mailbox.ready_for_campaign && mailbox.has_refresh_token);
  const interrupted = !ready || s.outcome === "reconnect" || s.outcome === "incomplete";
  const toggle = () => run("monitor", async () => {
    const result = await api.post(path, { enabled: !s.enabled });
    if (result?.enabled !== !s.enabled) throw new Error("Change unconfirmed. Refresh this page.");
    return s.enabled ? "Automatic checks stopped." : "Automatic checks enabled for " + mailbox.email_address + ".";
  });
  const request = () => run("monitor-check", async () => {
    const result = await api.post(path + "/check", { confirmed: true });
    if (result?.state !== "requested") throw new Error("Check unconfirmed. Refresh before retrying.");
    return "";
  });
  return <section className="reply-monitor" aria-label={"Reply monitoring for " + mailbox.email_address}>
    <div className="section-head">
      <strong>Automatic reply checks · {s.enabled ? interrupted ? "Interrupted" : "On" : "Off"}</strong>
      <button className="btn small" onClick={toggle} disabled={disabled || (!s.enabled && !ready)}>
        {s.enabled ? "Stop automatic checks" : "Turn on automatic checks"}
      </button>
    </div>
    <p>Only threads sent by this mailbox in active Attainly campaigns. Up to 10 per pass, rotating through campaigns every five minutes.
      New replies go to your inbox for review. Background checks use local rules and never send email.</p>
    {!s.worker_at ? <p className="notice">Background worker unavailable. Use the manual check in your campaign.</p>
      : <div className="monitor-stats">
        <span><b>{s.threads}</b> eligible {s.threads === 1 ? "thread" : "threads"}</span>
        <span>Worker seen {when(s.worker_at)}</span>
        {s.enabled && s.last_success && <span>Gmail read {when(s.last_success)}</span>}
      </div>}
    {s.enabled && ready && <p role="status"><Progress status={s} /></p>}
    {s.enabled && s.can_check && <Proof status={s} disabled={disabled || !ready} request={request} />}
  </section>;
}
