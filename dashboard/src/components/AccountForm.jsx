import { useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext.jsx";
import { AttainlyLogo } from "./gojiberry/index.js";
import SocialAuth from "./SocialAuth.jsx";

export default function AccountForm({ creating = false, companyFlow = false }) {
  const { user, login, signup, loading } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [show, setShow] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const site = params.get("onboarding_website")?.trim();
  const pilot = !companyFlow && params.get("pilot") === "agency";
  const privacy = !companyFlow && params.get("review") === "privacy";
  const target = companyFlow ? "/companies" : privacy ? "/privacy#remove" : pilot ? "/evidence?view=pilot" :
    site ? `/explore?website=${encodeURIComponent(site)}` : creating ? "/explore" : "/";
  const query = pilot ? "?pilot=agency" : site ? `?onboarding_website=${encodeURIComponent(site)}` : "";

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const email = data.get("email").trim();
      if (creating) await signup(email, data.get("password"), data.get("full_name").trim(), data.get("company_name").trim());
      else await login(email, data.get("password"));
      navigate(target, { replace: true });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (user && !loading) return <Navigate to={target} replace />;
  return (
    <main className="auth">
      <section className="auth-card">
        <Link className="auth-brand" to="/landing" aria-label="Attainly home"><AttainlyLogo size={39} /></Link>
        <h1 className="auth-title">{creating ? "Create your workspace" : "Welcome back"}</h1>
        <p className="auth-sub">{pilot ? "Review the agency pilot after signing in. Joining a workspace won’t place an order." :
          companyFlow ? "Return to your shortlist after signing in. Your file stays in this tab." : site
          ? `Next, choose whether to use ${site} to prepare your first message.`
          : creating ? "Start with a message. Add contacts when you’re ready." : "Sign in to your Attainly workspace."}</p>
        {error && <p className="error" role="alert">{error}</p>}
        <form onSubmit={submit} className="auth-form">
          {creating && (
            <>
              <label className="auth-label">Company name <span className="muted">(optional)</span>
                <input name="company_name" autoComplete="organization" />
              </label>
              <label className="auth-label">Full name <span className="muted">(optional)</span>
                <input name="full_name" autoComplete="name" />
              </label>
            </>
          )}
          <label className="auth-label">{creating ? "Work email" : "Email"}
            <input name="email" type="email" autoComplete="username" placeholder="you@company.com" required />
          </label>
          <div className="auth-label">
            <label htmlFor="account-password">Password</label>
            <div className="auth-pw">
              <input id="account-password" name="password" type={show ? "text" : "password"}
                autoComplete={creating ? "new-password" : "current-password"}
                placeholder={creating ? "At least 8 characters" : ""} required minLength={creating ? 8 : undefined} />
              <button className="auth-pw-toggle" type="button" aria-controls="account-password"
                aria-label={show ? "Hide password" : "Show password"} onClick={() => setShow(!show)}>
                {show ? "Hide" : "Show"}
              </button>
            </div>
          </div>
          <button className="auth-btn" disabled={busy || loading}>
            {busy ? (creating ? "Creating…" : "Signing in…") : creating ? "Start 7-day Pro trial" : "Sign in"}
          </button>
          {creating && <p className="auth-trust">No card required. The free plan applies after the trial unless you upgrade.</p>}
        </form>
        <SocialAuth onError={setError} target={target} />
        <p className="auth-foot"><Link to="/privacy" target="_blank" rel="noreferrer">Privacy and data use</Link></p>
        <p className="auth-foot">{creating ? (
          <>Already have an account? <Link to={companyFlow ? "/companies?account=login" : `/login${query}`}>Sign in</Link></>
        ) : (
          <>No account? <Link to={companyFlow ? "/companies?account=signup" : `/signup${query}`}>Create one</Link></>
        )}</p>
        {companyFlow && <p className="auth-foot"><Link to="/companies">Back to company search</Link></p>}
      </section>
    </main>
  );
}
