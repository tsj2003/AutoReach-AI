import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client.js";

export default function OperationsOnboarding() {
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (saving) return;
    const payload = Object.fromEntries(new FormData(event.currentTarget));
    setSaving(true);
    setError("");
    setResult(null);
    try {
      setResult(await api.post("/api/operations/pilot-onboarding", payload));
    } catch (e) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <Link className="eyebrow" to="/operations">Back to operations</Link>
      <div className="page-head">
        <div>
          <h1>Register a pilot</h1>
          <p className="muted">Create a separate pilot registration and check its sending domain. For a campaign in your workspace, <Link to="/explore">start here</Link>.</p>
        </div>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="setup-grid">
        <form className="card input-panel" onSubmit={submit}>
          <label>Company name<input name="company_name" autoComplete="organization" required /></label>
          <label>Sending domain<input name="domain" placeholder="example.com" required /></label>
          <label>Budget limit (USD)<input name="budget_limit" type="number" min="0.01" step="0.01" required /></label>
          <label>Meeting price (USD)<input name="meeting_price" type="number" min="0" step="0.01" required /></label>
          <button className="btn primary" disabled={saving}>{saving ? "Registering…" : "Check domain & register"}</button>
        </form>
        <section className="card input-panel" aria-live="polite">
          <h2>Domain checks</h2>
          {!result ? (
            <p>Domain checks can flag configuration problems. They cannot guarantee inbox placement.</p>
          ) : (
            <>
              <p><strong>{result.company_name}</strong> · {result.domain}</p>
              <p className={result.is_safe_to_send ? "check-pass" : "check-fail"}>
                {result.is_safe_to_send ? "Required checks passed" : "Domain needs attention"}
              </p>
              {result.failure_reasons?.map((reason) => <p className="error" key={reason}>{reason}</p>)}
              {result.warnings?.map((reason) => <p className="notice" key={reason}>{reason}</p>)}
              <p className="muted small">Registration {result.tenant_id} · {result.status}</p>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
