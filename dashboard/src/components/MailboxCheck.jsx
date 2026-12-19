import { useState } from "react";
import { api } from "../api/client.js";

const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
const time = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short", timeZone: zone });
const labels = {
  sending: "Waiting for Gmail confirmation",
  unknown: "Delivery needs review",
  rejected: "Gmail rejected this check",
  sent: "Gmail accepted the email",
  review: "Reply needs review",
  classifying: "Reply found · checking intent",
  replied: "Test reply matched",
  booking: "Verifying the calendar event",
  calendar_unknown: "Calendar needs verification",
  invited: "Test event verified on Google Calendar",
  cancelling: "Checking cancellation",
  cancelled: "Test event removed",
};

function Start({ data, rows, disabled, run }) {
  const available = rows.filter((box) => data.senders.includes(box.id));
  const [sender, setSender] = useState("");
  const [recipient, setRecipient] = useState("");
  const [approval, setApproval] = useState("");
  const from = available.find((box) => box.id === sender) || (available.length === 1 && available[0]);
  const targets = rows.filter((box) => box.id !== from?.id && data.recipients.includes(box.id));
  const to = targets.find((box) => box.id === recipient) || (targets.length === 1 && targets[0]);
  const pair = from && to ? [data.day, from.id, from.email_address, to.id, to.email_address].join("|") : "";
  const confirmed = Boolean(pair) && pair === approval;

  if (!data.live) return <p>Live sending is off. No checks can be sent.</p>;
  if (!available.length) return <p>Connect an active Gmail sender with permission to send and read replies.</p>;
  if (data.recipients.length < 2) return <p>This check needs a second Gmail account you connected. A paused account can receive a test.</p>;

  function send() {
    if (!confirmed || disabled) return;
    setApproval("");
    run("send", { sender_id: from.id, recipient_id: to.id, day: data.day, confirmed: true });
  }

  return <>
    <p>Send one fixed email between two of your own accounts. A paused recipient stays paused. This counts toward today's sending limit.</p>
    <div className="mail-check-pair">
      <label>Send from
        <select disabled={disabled} value={from?.id || ""} onChange={(e) => {
          setApproval(""); setSender(e.target.value); setRecipient("");
        }}>
          <option value="" disabled>Choose a sender</option>
          {available.map((box) => <option key={box.id} value={box.id}>{box.email_address}</option>)}
        </select>
      </label>
      <label>Receive in
        <select disabled={disabled || !from} value={to?.id || ""} onChange={(e) => {
          setApproval(""); setRecipient(e.target.value);
        }}>
          <option value="" disabled>Choose another inbox</option>
          {targets.map((box) => <option key={box.id} value={box.id}>{box.email_address}</option>)}
        </select>
      </label>
    </div>
    <details>
      <summary>Preview the test email</summary>
      <p className="mail-check-copy">{data.body}</p>
    </details>
    {pair && <label className="mail-check-confirm">
      <input type="checkbox" disabled={disabled} checked={confirmed} onChange={(e) => setApproval(e.target.checked ? pair : "")} />
      <span>I control both accounts. Send one test from <strong>{from.email_address}</strong> to <strong>{to.email_address}</strong>.</span>
    </label>}
    <div className="actions">
      <button className="btn primary" disabled={disabled || !confirmed} onClick={send}>Send one test email</button>
      <span className="muted">One check per workspace per UTC day</span>
    </div>
  </>;
}

export default function MailboxCheck({ resource, rows, disabled, setBusy, refresh }) {
  const { data, error, loading } = resource;
  const [notice, setNotice] = useState("");
  const [issue, setIssue] = useState("");
  const [slots, setSlots] = useState(null);
  const [chosen, setChosen] = useState("");
  const check = data?.check;
  const state = check?.state;
  const address = (id) => rows.find((r) => r.id === id)?.email_address || "Disconnected mailbox";
  const locked = disabled || loading || Boolean(error);
  const offered = slots?.id === check?.id ? slots?.items : null;
  const picked = offered?.find((s) => s.start_iso === chosen);

  async function run(action, body = {}) {
    if (locked) return;
    setIssue(""); setNotice(""); setBusy(action);
    setChosen(""); setSlots(null);
    const path = action === "send" ? "send" : `${check.id}/${action}`;
    try {
      const result = await api.post(`/api/mailbox-check/${path}`, body);
      if (action === "times") {
        if (!Array.isArray(result?.slots)) throw new Error("Calendar did not return available times.");
        setSlots({ id: check.id, items: result.slots });
      } else if (!result?.check?.state) {
        throw new Error("Action unconfirmed. Check the saved result before continuing.");
      } else {
        setNotice(result.notice || "");
      }
    } catch (e) {
      if (e.status && e.status < 500) setIssue(e.message);
      else if (action === "times") setIssue("Calendar availability could not be checked. No invitation was requested. Try again.");
      else setIssue("Connection interrupted. Check the saved result below and verify Gmail or Calendar before taking another action.");
    } finally {
      if (action !== "times") refresh();
      setBusy("");
    }
  }

  return <section className="card mail-check" aria-labelledby="mail-check-title" aria-busy={disabled || loading}>
    <div className="section-head">
      <h2 id="mail-check-title">Test email, replies and Calendar</h2>
      <button className="btn small" disabled={disabled || loading} onClick={() => {
        setIssue(""); setNotice(""); setChosen(""); setSlots(null); refresh();
      }}>Refresh result</button>
    </div>
    <p className="muted">Private mailbox check. No contacts, campaign changes or automatic follow-ups.</p>
    {(issue || error) && <p className="error" role="alert">{issue || error}</p>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {(loading || disabled) && <p role="status">Checking the latest result…</p>}
    {check && <div className="mail-check-result">
      <h3 role="status">{labels[state] || "Check the saved result"}</h3>
      <p className="muted">{address(check.sender_id)} → {address(check.recipient_id)} · {time(check.updated_at)} ({zone})</p>
      <p><strong>{check.subject}</strong></p>
      {["sending", "unknown"].includes(state) && <p>Check the sender's Sent folder for this subject. Another send is blocked while the result is unresolved.</p>}
      {state === "rejected" && <p>Review the sender's Gmail connection. No delivery was confirmed.</p>}
      {state === "sent" && <>
        <p>Open the receiving inbox to confirm delivery. Reply in the same Gmail thread with just this sentence.</p>
        <p className="mail-check-copy">{data.reply}</p>
        <p className="muted">Attainly checks only this thread. If reply AI is enabled, it can classify the example sentence and create an unsent draft.</p>
        <button className="btn primary" disabled={locked} onClick={() => run("reply")}>Check for test reply</button>
      </>}
      {check.replied && <p className="check-pass">Reply found in the original thread</p>}
      {check.triage && <p>
        {check.triage === "model" ? "AI classification" : check.triage === "fallback" ? "AI unavailable · local review" : "Local review"}
        {" · "}{check.classification?.replaceAll("_", " ")}{check.draft_ready ? " · Draft generated for this test only" : ""} · No reply sent
      </p>}
      {state === "review" && <p>The reply did not match the requested line. No invitation will be sent.</p>}
      {state === "replied" && <>
        <p>Optionally invite {address(check.recipient_id)} to a temporary 30-minute event. Remove it here after verifying the invitation.</p>
        <div className="actions">
          <button className="btn" disabled={locked || !data.live} onClick={() => run("times", {timezone: zone})}>
            {offered ? "Refresh available times" : "Find available times"}
          </button>
        </div>
        {offered && (offered.length ? <>
          <h3>Choose a time ({zone})</h3>
          <div className="actions">{offered.map((slot) => <button className="btn" key={slot.start_iso}
            aria-pressed={chosen === slot.start_iso} disabled={locked} onClick={() => setChosen(slot.start_iso)}>{time(slot.start_iso)}</button>)}</div>
          {picked && <>
            <p>Google will invite <strong>{address(check.recipient_id)}</strong> for {time(chosen)} ({zone}).</p>
            <button className="btn primary" disabled={locked || !data.live} onClick={() => run("invite", {
              confirmed: true, start_iso: chosen, timezone: zone,
            })}>Send temporary invite</button>
          </>}
        </> : <p>No half-hour slots were available this week.</p>)}
      </>}
      {check.calendar_start && <p>Test meeting · {time(check.calendar_start)} ({zone})</p>}
      {["booking", "calendar_unknown", "invited", "cancelling"].includes(state) && <>
        <p>{state === "invited" ? "Verify the invitation in the receiving inbox. Removing this event sends a cancellation to the same address."
          : "Check Google's event status before taking another action."}</p>
        <div className="actions">
          <button className="btn" disabled={locked} onClick={() => run("verify")}>Check event status</button>
          {state === "invited" && <button className="btn danger" disabled={locked}
            onClick={() => run("cancel", { confirmed: true })}>Cancel test event</button>}
        </div>
      </>}
      {state === "cancelled" && <p>Google Calendar no longer shows an active test meeting. No campaign booking was counted.</p>}
    </div>}
    {data?.can_start && <Start data={data} rows={rows} disabled={locked} run={run} />}
  </section>;
}
