import { useEffect, useRef, useState } from "react";

export default function GoogleConsent({ mailbox, booking = false, onCancel, onProceed }) {
  const panel = useRef(null);
  const locked = Boolean(booking || mailbox?.calendar_connected);
  const [calendar, setCalendar] = useState(locked);
  useEffect(() => {
    const dialog = panel.current;
    if (!dialog.open) dialog.showModal();
    return () => dialog.close();
  }, []);

  return <dialog className="google-consent" ref={panel} aria-labelledby="google-access-title" onCancel={onCancel}>
    <div className="google-content">
      <div>
        <p className="eyebrow">Connect a mailbox</p>
        <h2 id="google-access-title">Review Google access</h2>
        <p>{mailbox?.email_address ? <>Choose <strong>{mailbox.email_address}</strong> again in Google.</> :
          "Choose a Google account you control."} Google will share your identity and email address.</p>
      </div>
      <p><strong>Gmail.</strong> Google grants access to read all mail and settings and send as you.
        Attainly checks known conversations for replies and stops, stores message IDs, headers and snippets,
        and sends emails you approve. Only contact people who agreed to hear from you.</p>
      <p><strong>Background access.</strong> Attainly saves Google credentials on its server.
        Automatic reply checks are optional and use local rules. Manual AI features can share selected message
        text with the configured AI provider for classification and drafting.</p>
      {!locked && <label className="google-option">
        <input type="checkbox" checked={calendar} onChange={e => setCalendar(e.target.checked)} />
        Include Google Calendar for scheduling
      </label>}
      {calendar ? <p><strong>Calendar.</strong> Google grants access to availability and permission to view or edit events
        on your calendars. Attainly checks free times and uses the event details to create and verify meetings
        you request. Guests receive the invitation details.</p>
        : <p>Skip Calendar now and connect it when you need meeting invitations.</p>}
      <p className="muted small">Disconnect in Mailboxes and remove access in your Google Account.
        {" "}<a href="/app/privacy" target="_blank" rel="noreferrer">How Attainly uses and retains data</a></p>
    </div>
    <div className="google-buttons">
      <button type="button" className="btn" onClick={onCancel}>Cancel</button>
      <button type="button" className="btn primary" onClick={() => onProceed(calendar)}>Continue to Google</button>
    </div>
  </dialog>;
}
