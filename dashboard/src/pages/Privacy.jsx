import { useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext.jsx";
import { api } from "../api/client.js";
import useResource from "../api/useResource.js";
import { AttainlyLogo } from "../components/gojiberry/index.js";

function Removal() {
  const { user } = useAuth();
  const status = useResource(user ? "/api/evidence/removal" : null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const requested = saved || status.data?.requested_at;
  async function submit(event) {
    event.preventDefault();
    if (busy || requested) return;
    setBusy(true); setError("");
    try {
      const data = await api.post("/api/evidence/removal", {confirmed: true});
      if (!data?.requested_at) throw new Error("Refresh to confirm your request.");
      setSaved(data.requested_at);
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <section className="card" id="remove">
    <h2>Request removal of your data</h2>
    <p>This places your account and workspace references in a private queue for the Attainly operator.
      The operator may use your account email to confirm identity and scope. A request alone does not delete
      records, stop a campaign or cancel a subscription.</p>
    {!user ? <Link className="btn" to="/login?review=privacy">Sign in to request removal</Link>
      : requested ? <p role="status" className="notice">Removal request recorded on {new Date(requested).toLocaleString()}.
        The request requires human review.</p>
      : status.error ? <p role="alert">{status.error} <button className="btn" onClick={status.refresh}>Retry</button></p>
      : status.loading ? <p role="status">Checking requests…</p>
      : <form onSubmit={submit}>
        <label className="google-option"><input type="checkbox" required />I want a review of the data held for {user.email}.</label>
        {error && <p role="alert" className="error">{error}</p>}
        <button className="btn" disabled={busy}>{busy ? "Recording…" : "Request removal review"}</button>
      </form>}
  </section>;
}

export default function Privacy() {
  const { user } = useAuth();
  return <main className="data-use">
    <Link to="/landing" aria-label="Attainly home"><AttainlyLogo size={40} /></Link>
    <header><p className="eyebrow">Agency pilot · 20 December 2026</p>
      <h1>Privacy and data use</h1>
      <p>Attainly helps teams research companies and manage messages for people who requested them.
        You can explore public directories and use the offline handoff tools without connecting Google.</p>
      <a href="#remove">Request a removal review</a>
    </header>
    <section><h2>Google connections</h2>
      <p>Signing in with Google identifies you by your account and profile. You authorize mailbox access separately.
        Google’s Gmail permissions allow reading all mail and settings and sending as you. Attainly uses the
        account address, sends you approve and conversations linked to those sends to track replies, handle
        opt-outs, check earlier messages and help you draft responses.</p>
      <p>Optional automatic checks read known campaign threads. They use local rules and do not send messages.
        A background diagnostic rechecks only message IDs on your previous test thread. Manual AI assistance,
        when enabled, may send excerpts, a subject, a booking link and proposed free times to the configured
        AI service for classification and drafting. Review drafts before sending.</p>
      <p>Calendar access lets Attainly read availability and view or change events on your calendars. It checks
        free times and can create invitations you request. Guests receive event details through Google. A temporary
        test meeting can be cancelled from its check. Account access continues between sessions until it expires,
        you disconnect, or you revoke access.</p>
      <p>Review the <a href="https://developers.google.com/workspace/workspace-api-user-data-developer-policy"
        rel="noreferrer">Google Workspace API User Data and Limited Use requirements</a>. Gmail access may only
        be used here for permission-based messages. Public listings do not grant consent.</p>
    </section>
    <section><h2>Workspace and research records</h2>
      <p>Attainly stores account details, selected contacts, permission notes, campaign copy, message identifiers,
        reply details including snippets, drafts, meetings, opt-outs and activity records in its hosted workspace.
        Workspace members may see campaign data. Google credentials are stored server-side to keep the connection working.</p>
      <p>Company filters run in your browser. Saved searches stay in this browser until cleared. The hiring feed uses a
        public role query with Himalayas. A watch stores its role and review progress. Website analysis sends your
        submitted URL or description to Attainly and can fetch the public site. The directory suggestion tool uses local
        rules. Separate AI writing features may share submitted text with the configured model provider.</p>
      <p>Company search reads your CSV in this tab. Saving a shortlist shares your selected data with the workspace.
        Campaign imports upload contacts for processing. The standalone handoff checkers process files locally.
        Placement reports store the slot number, provider, folder and time. An organizer may associate your slot with you.
        Registering pilot interest links your account with the offer until you withdraw it.</p>
    </section>
    <section><h2>Control access and retention</h2>
      <ol>
        <li>Stop automatic checks or pause the mailbox in {user ? <Link to="/operations/mailboxes">Mailboxes</Link> : "Mailboxes"}.
          Disconnect removes its stored Google authorization from the live mailbox record.</li>
        <li>Remove access in <a href="https://myaccount.google.com/connections" rel="noreferrer">Google Account connections</a>.
          Check which app Google lists. A shared Google project can affect other connections.</li>
        <li>Clear local searches in Find companies. Withdraw pilot interest in Evidence.
          Keep exports private and delete copies from your devices when no longer needed.</li>
      </ol>
      <p>Disconnecting does not erase campaign history, opt-outs, delivered mail, events in Google or existing exports.
        There is no fixed automatic purge period for this pilot’s workspace records. Some records may remain in
        backups or be needed to honor opt-outs. Ask the workspace operator for help if you cannot access your account.</p>
    </section>
    <Removal key={user?.email || "guest"} />
    <Link to={user ? "/" : "/landing"}>Back to Attainly</Link>
  </main>;
}
