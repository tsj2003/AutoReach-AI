import { followupOptions } from "./sequence.js";

export function Followups({ draft, edit, show }) {
  const steps = draft.followups;
  const publish = (next) => edit({ ...draft, followups: next });
  const field = (index, key) => ({
    value: steps[index][key],
    onChange: (e) => publish(steps.map((s, i) => i === index ? { ...s, [key]: e.target.value } : s)),
  });
  return <section className="mk-inputs mk-sequence">
    <div className="mk-line"><h2>Follow-ups</h2><span className="muted small">Optional · {steps.length} of 2</span></div>
    <p className="muted small">Delays start when Gmail accepts the previous email. Each step is a separate draft for approval.
      A reply stops the sequence. If an earlier Gmail conversation changes or can’t be checked, sending is held.</p>
    {steps.map((s, i) => <div key={i} className="mk-touch mk-inputs" onFocus={() => show(i + 1)}>
      <div className="mk-line">
        <strong>Follow-up {i + 1}</strong>
        <button type="button" className="mk-text" aria-label={"Remove follow-up " + (i + 1)} onClick={() => {
          publish(steps.filter((_, j) => j !== i)); show(0);
        }}>Remove</button>
      </div>
      <label>Wait after previous email (days)
        <input type="number" min="1" max="90" step="1" required {...field(i, "wait_days")} />
      </label>
      <label>Follow-up {i + 1} subject<input required maxLength={200} {...field(i, "subject")} /></label>
      <label>Follow-up {i + 1} message<textarea required rows={5} maxLength={4000} {...field(i, "message")} /></label>
    </div>)}
    {steps.length < 2 && <button type="button" className="btn" onClick={() => {
      publish([...steps, { ...followupOptions[steps.length] }]); show(steps.length + 1);
    }}>Add follow-up</button>}
  </section>;
}

export function Timeline({ report, selected, show }) {
  return <>
    {report.schedule.length > 1 && <div className="mk-timeline" role="group" aria-label="Preview email">
      {report.schedule.map((days, i) => <button type="button" key={i} aria-pressed={selected === i}
        onClick={() => show(i)}><b>{i ? "Follow-up " + i : "First email"}</b>
        <span>{i ? "Day " + (days + 1) + " or later" : "Day 1"}</span>
      </button>)}
    </div>}
    {report.errors.length > 0 && <p role="alert" className="error">{report.errors[0]}</p>}
    {report.issues.length > 0 && <details className="mk-feedback">
      <summary>Review notes ({report.issues.length})</summary>
      <ul>{report.issues.map((issue) => <li key={issue}>{issue}</li>)}</ul>
    </details>}
  </>;
}
