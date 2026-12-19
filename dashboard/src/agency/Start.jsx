import { useState } from "react";
import { Alert, Check, Field, FileBox, Icon } from "./ui.jsx";

export function Formats() {
  return <details className="formats">
    <summary>Which files can I use?</summary>
    <p>Use complete, independent exports with the same client scope. Keep the original files unchanged for replay. Watch for filters, partial exports and omitted campaigns.</p>
    <ul>
      <li><b>Opt-outs only</b> — use a single column headed <code>email</code>, <code>Email Address</code> or <code>suppressed_email</code>. Every row is treated as blocked.</li>
      <li><b>Smartlead Inbox</b> — include <code>Lead Email</code> and <code>Is Unsubscribed</code>. Use yes/no, true/false or 1/0. Review global and campaign rules separately.</li>
      <li><b>lemlist variables</b> — include exactly <code>_id, value, source, createdAt</code>. Separate domain, phone and profile rules before comparing email addresses.</li>
      <li><b>Attainly</b> — export JSON from a campaign. Use two dated exports of the same campaign for history. Opt-out mode reads only the email withdrawals in each export.</li>
    </ul>
    <p>CSV must use UTF-8 and commas. We trim spaces and ignore letter case. Dots and plus tags stay distinct. Keep non-email restrictions in force and check them manually. A valid checksum alone cannot prove the source is complete.</p>
    <p>32 MiB per file, 128 MiB per review, 250,000 rows per CSV, up to 250,000 distinct email opt-outs and 12 destination checks. Identical files and nonempty lists with no overlap require separate review. The destination campaign must be paused, cancelled or completed. Once you use a destination JSON, keep exporting that same campaign.</p>
  </details>;
}

function NewReview({ busy, run, error, clearError }) {
  const [mode, setMode] = useState("lists");
  const [source, setSource] = useState([]);
  const [destination, setDestination] = useState([]);
  const [permission, authorize] = useState(false);
  const campaign = mode === "campaign";
  const format = campaign ? { accept: ".json", hint: "Attainly JSON" } : {};
  const extra = source.length > 1 || destination.length > 1;
  function change(next) {
    if (next === mode) return;
    authorize(false);
    setMode(next);
    setSource([]);
    setDestination([]);
    clearError();
  }
  function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const config = {
      mode, owner: fields.get("owner"), client: fields.get("client"),
      sourceCount: Number(fields.get("sourceCount")), destinationCount: Number(fields.get("destinationCount")),
      contactCount: campaign ? Number(fields.get("contactCount")) : null,
      authorized: fields.get("permission") === "on",
    };
    run("start", { source: source[0], destination: destination[0], config });
  }
  return <form onSubmit={submit} onInput={clearError}>
    <fieldset disabled={busy}>
      <div className="pair">
        <Field label="Client alias" name="client" placeholder="Project name or code"/>
        <Field label="Review owner" name="owner" placeholder="Name or initials"/>
      </div>
      <fieldset className="scope">
        <legend>What are you checking?</legend>
        {[["lists", "Email opt-outs"], ["campaign", "Campaign history"]].map(([value, label]) =>
          <label key={value}><input type="radio" name="scope" checked={mode === value} onChange={() => change(value)} />{label}</label>)}
      </fieldset>
      <div className="pair" key={mode}>
        <FileBox label="Original export" files={source} {...format} onPick={(f) => { clearError(); setSource(f); authorize(false); }}/>
        <FileBox label="Destination export" files={destination} {...format} onPick={(f) => { clearError(); setDestination(f); authorize(false); }}/>
      </div>
      <div className="pair counts" key={"count" + mode}>
        <Field label="Original opt-outs" numeric name="sourceCount" min={campaign ? 0 : 1} placeholder="Distinct emails"/>
        <Field label="Destination opt-outs" numeric name="destinationCount" placeholder="Distinct emails"/>
        {campaign && <Field label="Original contacts" numeric name="contactCount" placeholder="Total contacts"/>}
      </div>
      <p className="small">Confirm counts in each system before export. Keep every original file for replay.</p>
      <Check name="permission" checked={permission} onChange={(e) => authorize(e.target.checked)}>I’m authorized to review these exports. They cover the same client and scope, and the affected sending is paused.</Check>
      <Alert>{extra ? "Choose one file per field." : error}</Alert>
      <button className="primary wide" disabled={!source.length || !destination.length || extra || busy}>
        {busy ? "Checking local files…" : "Start review"} <Icon name="arrow"/>
      </button>
    </fieldset>
    <Formats/>
  </form>;
}

function Reopen({ privateFile, run, error, busy, describe, clearError }) {
  const [file, setFile] = useState([]);
  const [exports, setExports] = useState([]);
  const [info, setInfo] = useState(null);
  const [previous, setPrevious] = useState([]);
  const ok = info && previous.length <= 1 && (info.sample || exports.length === info.files);
  async function pick(files) {
    setInfo(null);
    setFile(files);
    setExports([]);
    clearError();
    if (files.length === 1) setInfo(await describe(files[0], privateFile));
  }
  return <form onSubmit={(e) => {
    e.preventDefault();
    run(privateFile ? "resume" : "verify", { record: file[0], exports, previous: previous[0] });
  }}>
    <fieldset disabled={busy}>
      <h2>{privateFile ? "Pick up a saved review" : "Check a client receipt"}</h2>
      <p className="muted">{privateFile
        ? "Use the private progress file and all the original exports. The review is rebuilt locally."
        : "Recalculate the counts and holds from your own copies. No account or subscription is required."}</p>
      <FileBox label={privateFile ? "Private progress file" : "Client receipt"} accept=".json" hint="Attainly JSON" files={file} onPick={pick}/>
      {info && <div className="notice"><b>Review {info.id.slice(0,8)}</b><p>{info.sample ?
        "This example uses the built-in fictional exports." :
        "Choose all " + info.files + " unchanged exports, including the original and every destination check. Order doesn’t matter."}</p></div>}
      {info && !info.sample && <FileBox label="All original exports" multiple files={exports} onPick={(f) => { setExports(f); clearError(); }}/>
      }
      {info && !info.sample && exports.length > 0 && !ok &&
        <p className="small">Select exactly {info.files} exports together.</p>}
      {!privateFile && info && <details className="compare-prior">
        <summary>{previous.length ? "Earlier receipt selected" : "Compare an earlier receipt (optional)"}</summary>
        <p className="small">Use a receipt you kept after an earlier check. This can reveal a restarted case or an omitted destination export.</p>
        <FileBox label="Earlier client receipt" accept=".json" hint="Client JSON" files={previous}
          onPick={(files) => { setPrevious(files); clearError(); }}/>
        {previous.length > 0 && <button type="button" onClick={() => { setPrevious([]); clearError(); }}>Remove earlier receipt</button>}
      </details>}
      <Alert>{file.length > 1 || previous.length > 1 ? "Choose one receipt per field." : error}</Alert>
      <button className="primary wide" disabled={!ok || busy}>
        {busy ? "Reading files…" : privateFile ? "Resume review" : "Verify file evidence"} <Icon name="arrow"/>
      </button>
    </fieldset>
    <p className="small">A match confirms the selected files and calculations. People must confirm the source, reviewer identities, external corrections and permission separately.</p>
  </form>;
}

export default function Start(props) {
  const [tab, setTab] = useState("start");
  const { busy, run, clearError } = props;
  return <main className="welcome">
    <div className="intro">
      <p className="kicker">Agency pilot</p>
      <h1 tabIndex="-1">A client handoff you can <em>check.</em></h1>
      <p className="lede">Find lost opt-outs and missing history. Keep every known block across corrections and give the client a receipt they can replay.</p>
      <aside className="practice">
        <p className="kicker">Try it without files</p>
        <h2>One fix hides another loss</h2>
        <p>Two lists have the same count. Follow a fictional transfer through three checks to see what changes.</p>
        <button type="button" className="subtle" onClick={() => run("example")} disabled={busy}>
          <Icon name="play" size={16}/> Try a sample handoff
        </button>
      </aside>
    </div>
    <section className="panel setup">
      <nav className="segmented" aria-label="Review options">
        {[["start","New review"], ["resume","Resume"], ["verify","Verify receipt"]].map(([value,label]) =>
          <button key={value} aria-pressed={tab === value} disabled={busy}
            onClick={() => { clearError(); setTab(value); }}>{label}</button>)}
      </nav>
      {tab === "start" ? <NewReview {...props} /> : <Reopen key={tab} {...props} privateFile={tab === "resume"}/>}
    </section>
  </main>;
}
