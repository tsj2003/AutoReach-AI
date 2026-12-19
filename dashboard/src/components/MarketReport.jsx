import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client.js";

function SavedAccount({ company, campaign, refresh }) {
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function add(event) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await api.post("/api/market/campaigns/" + campaign.id + "/contacts", {
        key: company.key, permission_source: data.get("permission"),
        contact: { email: data.get("email"), name: data.get("name").trim() || null },
      });
      if (result?.added !== 1) throw new Error("Contact save unconfirmed. Check Contacts before retrying.");
      setNotice(result.opted_out ? "This address is opted out and remains blocked." : "Contact added. Review before activation.");
      setShow(false);
      refresh();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <li>
    <div className="section-head">
      <strong>{company.name}</strong>
      <span className="muted small">{company.contacts ? company.contacts + " linked · " + company.opt_outs + " opted out" : "Research only"}</span>
    </div>
    <p>{company.segment} · {company.evidence} {company.url && <a href={company.url} target="_blank" rel="noreferrer">
      {company.source === "cordis" ? "CORDIS" : company.source === "technology" ? "Wikidata" : "Himalayas"}</a>}</p>
    {company.opening && <p className="muted small">Opening line · {company.opening}</p>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {campaign.status === "paused" && (show ? <form className="input-panel" onSubmit={add}>
      <label>Contact email<input type="email" required name="email" maxLength={254} /></label>
      <label>Contact name (optional)<input name="name" maxLength={180} /></label>
      <label>Permission source<input required name="permission" maxLength={180} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions">
        <button className="btn primary" disabled={busy}>{busy ? "Saving…" : "Add contact"}</button>
        <button className="btn" type="button" disabled={busy} onClick={() => setShow(false)}>Cancel</button>
      </div>
    </form> : <button className="btn small" onClick={() => setShow(true)}>Link a contact</button>)}
  </li>;
}

export default function MarketReport({ campaign, refresh }) {
  const { accounts, segments } = campaign.market;
  const excluded = campaign.prospect_count - segments.reduce((n, s) => n + s.contacts, 0);
  return <section className="card market-outcomes">
    <div className="section-head"><h2>Segment results</h2><Link to="/companies" className="btn small">Find more companies</Link></div>
    <p className="muted small">Each stage counts distinct linked contacts. Accepted means the mailbox accepted an outbound email.
      Replies exclude automatic messages and opt-outs. Interest is a reply classification. Meetings include booked and qualified records.</p>
    <div className="scroll-table" role="region" aria-label="Segment results" tabIndex={0}>
      <table className="data">
        <thead><tr>{["Segment", "Companies", "Contacts", "Opted out", "Accepted", "Replies", "Interested", "Meetings"].map((c) =>
          <th key={c} scope="col">{c}</th>)}</tr></thead>
        <tbody>{segments.map((s) => <tr key={s.name}><th scope="row">{s.name}</th>
          {[s.companies, s.contacts, s.opt_outs, s.accepted, s.replies, s.interested, s.meetings].map((n, i) => <td key={i}>{n}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
    <p className="muted small">{excluded > 0 && excluded + " contacts added outside the shortlist are excluded. "}
      Each company belongs to its selected segment. Use the shortlist below to link contacts while paused.</p>
    <details open={campaign.prospect_count === 0}>
      <summary>Company shortlist ({accounts.length})</summary>
      <ul>{accounts.map((account) => <SavedAccount key={account.key} company={account} campaign={campaign} refresh={refresh} />)}</ul>
      {accounts.some((a) => a.source === "cordis") && <p className="muted small">Selected facts from © European Union, CORDIS · <a
        href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a></p>}
    </details>
  </section>;
}
