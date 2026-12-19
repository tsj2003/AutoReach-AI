import { useMemo, useRef, useState } from "react";
import { api } from "../api/client.js";
import { profileSearches } from "./recommend.js";

export default function BusinessBrief({ rows, filters, sheet, now, pick, draft, setDraft, source }) {
  const [url, setUrl] = useState("");
  const [about, setAbout] = useState("");
  const [profile, setProfile] = useState(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const ongoing = useRef(false);
  const choices = useMemo(() => profileSearches(profile, rows, now, filters, sheet),
    [profile, rows, now, filters, sheet]);
  const offer = profile?.offer?.trim() || "";
  const audience = profile?.icp_description?.trim() || "";
  const valid = (text, limit) => !!text && text.length <= limit && !/[<>{}]/.test(text);
  const useOffer = !draft.offer.trim() && valid(offer, 750);
  const useAudience = !draft.audience.trim() && valid(audience, 180);
  const reset = () => { setMessage(""); setProfile(null); };
  async function review(event) {
    event.preventDefault();
    if (ongoing.current) return;
    reset();
    const site = url.trim();
    if (!site && !about.trim()) return setMessage("Enter a website or describe your buyers.");
    let page = "";
    if (site) {
      try {
        const link = new URL(site.includes("://") ? site : "https://" + site);
        if (link.protocol !== "https:" || link.username || link.password || link.search || link.hash ||
            !link.hostname.includes(".")) throw new Error();
        page = link.toString();
      } catch { return setMessage("Enter a public HTTPS website without a query, password or fragment."); }
    }
    setBusy(true); ongoing.current = true;
    try {
      const data = await api.post("/api/onboarding/analyze-website", {
        url: page, product_blurb: about.trim(), evidence_only: true,
      });
      if (data.source !== "evidence" || data.status !== "ok") {
        setMessage("Too little evidence to suggest a buyer. Describe what you sell and who would use it.");
      } else setProfile(data);
    } catch (error) { setMessage(error.message || "Couldn’t read the site. Try a description instead."); }
    finally { ongoing.current = false; setBusy(false); }
  }
  return <details className="mk-saved mk-profile">
    <summary>Start with your website</summary>
    <p className="muted small">Read public pages on your site or use a short description. Attainly processes this on its server
      without a paid AI model. Leave out personal or confidential information.</p>
    <form onSubmit={review} aria-busy={busy}>
      <fieldset disabled={busy} className="mk-profile-fields">
        <label>Company website
          <input autoComplete="off" inputMode="url" placeholder="example.com" maxLength={900} value={url}
            onChange={e => { setUrl(e.target.value); reset(); }} />
        </label>
        <label>What do you sell and who buys it?
          <textarea rows={2} maxLength={800} value={about} placeholder="We help fintech teams reconcile payments."
            onChange={e => { setAbout(e.target.value); reset(); }} />
        </label>
        <button className="btn" disabled={!url.trim() && !about.trim()}>{busy ? "Reading…" : "Suggest searches"}</button>
      </fieldset>
    </form>
    {message && <p role="status">{message}</p>}
    {profile && <div className="mk-profile-report">
      <div>
        <strong>Review these suggestions</strong>
        {offer && <p>{offer}</p>}
        {audience && <p>{audience}</p>}
        {!!profile.target_job_titles?.length && <p className="muted small">Possible buyers · {profile.target_job_titles.slice(0, 4).join(", ")}</p>}
        {(useOffer || useAudience) && <button className="mk-text" onClick={() => {
          setDraft(old => ({ ...old, offer: useOffer && !old.offer.trim() ? offer : old.offer,
            audience: useAudience && !old.audience.trim() ? audience : old.audience }));
          setMessage("Filled empty fields in your campaign draft. Review them in step 3.");
        }}>Use {useOffer && useAudience ? "offer and audience" : useAudience ? "audience" : "offer"} in draft</button>}
      </div>
      <div>
        <strong>{source === "technology" ? "Tech directory" : "EU project"} searches</strong>
        {choices.length ? <>
          <p className="muted small">Pick a suggestion to replace keywords and segment. Other filters stay in place.</p>
          <div className="mk-actions">{choices.map(({ label, count, query }) =>
            <button className="btn small" key={query.terms} onClick={() => pick(query)}>
              {label} · {count.toLocaleString("en-US")}
            </button>)}</div>
        </> : <p>No matching search with these filters. Try another directory or search for a specific industry.</p>}
      </div>
    </div>}
  </details>;
}
