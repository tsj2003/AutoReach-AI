import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { AttainlyLogo } from "../components/gojiberry/index.js";
import { folders, providers } from "./panel.js";
import "./evidence.css";

export default function Observe() {
  const { hash } = useLocation();
  const code = hash.slice(1);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  async function respond(event) {
    event.preventDefault();
    if (busy || saved) return;
    setBusy(true); setError("");
    const data = new FormData(event.currentTarget);
    try {
      const response = await fetch("/api/evidence/observe", {
        method: "POST", headers: { "Content-Type": "application/json" },
        cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer",
        body: JSON.stringify({ code, provider: data.get("provider"), folder: data.get("folder"), observed: true }),
      });
      if (response.status === 409) {
        setError("Check the selected provider. This link may have been used, closed or expired.");
      } else if (!response.ok || (await response.json()).recorded !== true) throw new Error();
      else setSaved(true);
    } catch { setError("Couldn’t confirm this report. You can retry without creating a second response."); }
    finally { setBusy(false); }
  }
  return <main className="ev-public">
    <Link to="/landing" aria-label="Attainly home"><AttainlyLogo size={40} /></Link>
    <section className="card ev-form">
      <div>
        <p className="eyebrow">Recipient report</p>
        <h1>{saved ? "Report recorded" : "Where did the test email land?"}</h1>
      </div>
      {saved ? <p role="status">Your response is saved. This link can’t record another report. You can close this tab.</p>
        : !/^[a-f0-9]{32}$/.test(code) ? <p role="alert">Open the complete report link from the person who arranged the test.</p>
        : <form onSubmit={respond} className="ev-form">
          <p>Use this form only if you arranged a test with the sender. Check the original folder before moving the message.
            If nothing arrived, wait for the agreed observation window to end.</p>
          <label>Your mailbox provider
            <select name="provider" required defaultValue=""><option value="">Select provider</option>
              {Object.entries(providers).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
          </label>
          <fieldset><legend>Original location</legend>
            {Object.entries(folders).map(([value, label]) => <label className="ev-choice" key={value}>
              <input type="radio" name="folder" required value={value} />{label}
            </label>)}
          </fieldset>
          <p className="muted small">The organizer sees the slot number, provider, result and time. They may know which slot they
            shared with you. No sign-in, mailbox access, message content or email address is required.</p>
          <label className="ev-choice"><input type="checkbox" required />
            I checked this mailbox myself and agree to share this one report.</label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="btn primary" disabled={busy}>{busy ? "Recording…" : "Submit once"}</button>
        </form>}
    </section>
  </main>;
}
