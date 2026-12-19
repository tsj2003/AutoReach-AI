"use strict";

const el = (id) => document.getElementById(id);
const mode = () => document.querySelector('input[name="mode"]:checked').value;
const format = (n) => n.toLocaleString("en-US");
const make = (tag, value) => {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  return node;
};
const titles = {
  missing_stop: "Opt-outs missing from the destination",
  delivery_unknown: "Delivery unconfirmed",
  delivery_review: "Unmatched delivery reports",
  missing_reply: "Missing replies",
  changed_reply: "Conflicting reply records",
  missing_meeting: "Missing meetings",
  changed_meeting: "Changed meetings",
  changed_address: "Changed addresses",
  missing_contact: "Missing contacts",
  missing_job: "Missing jobs",
  changed_job: "Conflicting job history",
  missing_event: "Missing activity",
  changed_event: "Conflicting events",
  open_reply: "Replies awaiting review",
};

let worker, workerURL, downloads;
const online = location.protocol === "https:" || location.protocol === "http:";
el("online").hidden = !online;
el("offline").hidden = online;
const limit = "Earlier files are excluded. Keep all exports together for a multi-step review.";

function stopWorker() {
  worker?.terminate();
  if (workerURL) URL.revokeObjectURL(workerURL);
  workerURL = worker = null;
}

function reset(clearFiles) {
  stopWorker();
  downloads = null;
  const lists = mode() === "lists";
  for (const input of [el("original"), el("newer")]) {
    if (clearFiles) input.value = "";
    input.accept = lists ? ".csv,.json" : ".json";
  }
  el("first-title").textContent = lists ? "Original opt-outs" : "Original campaign export";
  el("second-title").textContent = lists ? "Destination opt-outs" : "Newer export (optional)";
  el("guide").textContent = lists
    ? "Compare two opt-out lists for one client. Every row in a single-column file counts as blocked. " + limit
    : "Check up to two exports of one campaign for pending work. " + limit;
  el("series").hidden = !online;
  el("formats").textContent = (lists
    ? "Opt-out CSV, Smartlead Inbox CSV, lemlist email variable CSV or Attainly campaign JSON."
    : "Attainly campaign JSON only.") + " Up to 32 MiB per file.";
  el("history-guide").hidden = lists;
  el("lists-guide").hidden = !lists;
  if (clearFiles) el("help").open = false;
  el("results").hidden = true;
  for (const id of ["numbers", "groups", "sources", "error", "progress"]) el(id).replaceChildren();
  el("error").hidden = true;
  el("evidence").open = false;
  el("run").textContent = lists ? "Compare opt-outs" : "Check records";
  el("run").disabled = !el("original").files.length || (lists && !el("newer").files.length);
}

function metric(label, value, urgent = false) {
  const box = make("div");
  box.className = "metric" + (urgent ? " urgent" : "");
  box.append(make("span", label), make("b", value === null ? "—" : format(value)));
  el("numbers").append(box);
}

function render(payload) {
  const { result, csv } = payload;
  const { files, mode, actions, counts, knownStops, missingStops, descriptions, sameFile } = result;
  const comparing = files.length === 2;
  const current = files.at(-1);
  const summary = {
    format: "attainly.handoff.summary.v1", checkedAt: new Date().toISOString(), mode,
    files, sameFile, knownStops, counts, reviewItems: actions.length,
    comparison: comparing ? "original_to_destination" : "single_snapshot",
    limitation: limit + " File checks only. No proof of source completeness, permission or delivery.",
  };
  downloads = { summary, private: { ...summary, format: "attainly.handoff.review.v1", descriptions, actions }, csv };
  const n = actions.length;
  const title = n ? format(n) + (n === 1 ? " item needs review" : " items need review")
    : comparing ? "No gaps detected in these records" : "No pending items detected";
  el("verdict").textContent = sameFile ? "Both files are identical" : title;
  const notes = [limit];
  const destinationOnly = comparing ? knownStops - files[0].distinctStops : 0;
  if (destinationOnly) {
    notes.unshift(format(destinationOnly) + (destinationOnly === 1 ? " opt-out appears" : " opt-outs appear") +
      " only at the destination. Preserve " + (destinationOnly === 1 ? "it" : "them") + " during any repair.");
  }
  if (sameFile) notes.push("Select an independent destination export to check the handoff.");
  else if (mode === "campaign" && comparing && files.some((f) => !f.exportedAt)) {
    notes.push("An export date is unavailable. Confirm the file order yourself.");
  }
  if (mode === "campaign") {
    notes.push(comparing ? "Both manifests matched. Changes may be intentional."
      : "Manifest matched. Add a second file to check for lost records.");
  } else notes.push("Only email opt-outs were compared. Check domain rules and wider contact restrictions separately.");
  notes.push("This result never authorizes sending.");
  el("caution").textContent = notes.join(" ");
  if (mode === "lists") {
    metric("Original opt-outs", files[0].distinctStops);
    metric("Destination opt-outs", current.distinctStops);
    metric("Missing opt-outs", missingStops.length, missingStops.length > 0);
    metric("Repeated rows", files[0].duplicates + current.duplicates);
  } else {
    metric("Contacts", current.counts.contacts);
    metric("Known opt-outs", knownStops);
    metric("Missing opt-outs", comparing ? missingStops.length : null, missingStops.length > 0);
    metric("Open replies", counts.open_reply || 0, Boolean(counts.open_reply));
  }
  el("queue").hidden = n === 0;
  el("restore").hidden = missingStops.length === 0;
  el("manual").hidden = Boolean(csv);
  el("csv").hidden = !csv;
  for (const [kind, label] of Object.entries(titles)) {
    if (!counts[kind]) continue;
    const details = make("details");
    details.open = el("groups").childElementCount === 0;
    details.append(make("summary", label + " (" + format(counts[kind]) + ")"), make("p", descriptions[kind]));
    const list = make("ul");
    let visible = 0;
    for (const row of actions) {
      if (row.kind !== kind) continue;
      const ref = [row.email, row.ref, !row.email && row.contactId !== row.ref && row.contactId, row.previous].filter(Boolean).join(" · ");
      list.append(make("li", ref));
      if (++visible === 10) break;
    }
    details.append(list);
    if (counts[kind] > visible) details.append(make("p", "First 10 shown. Save the private list for all items."));
    el("groups").append(details);
  }
  files.forEach((source, index) => {
    const section = make("section");
    section.append(make("strong", (index ? "Second" : "First") + " file · " + source.type));
    if (source.exportedAt) section.append(make("p", "Exported " + new Date(source.exportedAt).toLocaleString()));
    section.append(make("p", Object.entries(source.counts).map(([name, n]) => format(n) + " " + name).join(" · ")));
    section.append(make("code", "SHA-256 " + source.sha256));
    el("sources").append(section);
  });
  el("progress").textContent = "";
  el("results").hidden = false;
  el("verdict").focus({ preventScroll: true });
  el("results").scrollIntoView({ block: "start" });
}

function fail(message) {
  reset(false);
  el("error").textContent = message;
  el("error").hidden = false;
}

async function check() {
  reset(false);
  if (el("run").disabled) return;
  el("run").disabled = true;
  el("progress").textContent = "Checking files on this device…";
  try {
    const source = new Blob([el("processor").textContent], { type: "text/javascript" });
    workerURL = URL.createObjectURL(source);
    const current = worker = new Worker(workerURL);
    current.onmessage = ({ data }) => {
      if (worker !== current) return;
      stopWorker();
      if (data.error) { fail(data.error); return; }
      try { render(data); }
      catch { fail("Couldn’t display all results. Check the exports and try again."); }
      el("run").disabled = false;
    };
    current.onerror = () => {
      if (worker === current) fail("The local checker stopped. Try a current browser or a smaller export.");
    };
    const files = [el("original").files[0], el("newer").files[0]].filter(Boolean);
    if (files.some(f => !f.size || f.size > 32 * 1024 * 1024)) {
      fail("Use nonempty files up to 32 MiB each.");
      return;
    }
    let selected;
    try {
      selected = await Promise.all(files.map(async f => ({ name:f.name, size:f.size, buffer:await f.arrayBuffer() })));
    } catch {
      if (current === worker) fail("Could not read the selected files. Choose them again.");
      return;
    }
    if (current !== worker) return;
    const [before, after] = selected;
    current.postMessage({ mode: mode(), before, after }, selected.map(f => f.buffer));
  } catch { fail("The checker needs a browser that supports local workers. No data was uploaded."); }
}

function save(kind) {
  if (!downloads?.[kind]) return;
  const csv = kind === "csv";
  const file = new Blob([csv ? downloads[kind] : JSON.stringify(downloads[kind], null, 2)], {
    type: csv ? "text/csv;charset=utf-8" : "application/json",
  });
  const link = make("a");
  link.download = csv ? "DO-NOT-CONTACT-missing-opt-outs.csv" : "attainly-handoff-" + kind + ".json";
  const url = URL.createObjectURL(file);
  link.href = url;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

for (const input of document.querySelectorAll('input[name="mode"]')) input.onchange = () => reset(true);
el("original").onchange = el("newer").onchange = () => reset(false);
el("clear").onclick = () => { reset(true); el("original").focus(); };
el("run").onclick = check;
el("summary").onclick = () => save("summary");
el("download").onclick = () => save("private");
el("csv").onclick = () => save("csv");
window.addEventListener("pagehide", () => reset(true));
reset(true);
