// Pure, local checks. Vite also embeds this module in the downloadable checker.
// Keep the worker independent of React, accounts, provider clients and telemetry.
const sections = ["campaign", "contacts", "suppressions", "jobs", "events", "replies", "meetings"];
const maxBytes = 32 * 1024 * 1024;
const encoder = new TextEncoder();
const normalize = (s) => typeof s === "string" ? s.trim().toLowerCase() : "";
const record = (v) => v && typeof v === "object" && !Array.isArray(v);
const key = (id) => typeof id === "string" && id.trim().length > 0 && id.length <= 512;
const ensure = (test, message) => { if (!test) throw new Error(message); };

export async function sha256(bytes) {
  const raw = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(raw), (n) => n.toString(16).padStart(2, "0")).join("");
}

async function verifySnapshot(text) {
  let data;
  try { data = JSON.parse(text); } catch { throw new Error("The JSON download is incomplete or unreadable."); }
  ensure(data?.format === "attainly.campaign.v1", "Choose a campaign JSON export from Attainly.");
  ensure(record(data.manifest) && Object.keys(data.manifest).length === sections.length, "Invalid section manifest.");
  const maps = {};
  const counts = {};
  for (const name of sections) {
    const rows = data[name];
    const check = data.manifest[name];
    ensure(Array.isArray(rows) && check?.rows === rows.length, "Row count mismatch in " + name + ".");
    counts[name] = rows.length;
    const index = new Map();
    const serialized = [];
    for (const row of rows) {
      ensure(record(row), "Invalid row in " + name + ".");
      const id = name === "suppressions" ? row.prospect_id : row.id;
      ensure(key(id) && !index.has(id), "Missing or duplicate identifier in " + name + ".");
      index.set(id, row);
      // Attainly v1 exports flat rows with sorted keys, integral numbers and UTF-8.
      ensure(Object.values(row).every((v) => v === null || typeof v === "string" ||
        typeof v === "boolean" || Number.isSafeInteger(v)), "Unsupported row format in " + name + ".");
      serialized.push(JSON.stringify(row, Object.keys(row).sort()) + "\n");
    }
    ensure(await sha256(encoder.encode(serialized.join(""))) === check.sha256, "Checksum mismatch in " + name + ".");
    maps[name] = index;
  }
  ensure(counts.campaign === 1, "Expected a single campaign.");
  const [campaign] = data.campaign;
  if (campaign.exported_at != null) {
    ensure(typeof campaign.exported_at === "string" && Number.isFinite(Date.parse(campaign.exported_at)),
      "The campaign export date could not be read.");
  }
  const stops = new Set();
  for (const name of ["suppressions", "jobs", "replies", "meetings"]) {
    for (const row of data[name]) {
      if (row.prospect_id == null && name === "jobs") continue;
      const person = maps.contacts.get(row.prospect_id);
      ensure(person, "Unlinked contact in " + name + ".");
      if (name === "suppressions") {
        const email = normalize(row.email);
        ensure(email && email === normalize(person.email), "An opt-out does not match its contact.");
        stops.add(email);
      }
    }
  }
  for (const p of data.contacts) {
    ensure(p.email == null || typeof p.email === "string", "An address cannot be read.");
    if (p.status === "unsubscribed") ensure(maps.suppressions.has(p.id), "An unsubscribed contact has no suppression row.");
  }
  return { maps, stops, campaign, summary: { type: "Attainly campaign", counts,
    exportedAt: campaign.exported_at || null, distinctStops: stops.size, duplicates: counts.suppressions - stops.size } };
}

// Comma-delimited CSV with escaped quotes, embedded newlines, and CRLF, CR or LF.
// Read one record at a time. Message bodies and names never enter the result.
export function* records(text) {
  let row = [], value = "", quoted = false, closed = false;
  for (let i = 0; i <= text.length; i++) {
    const c = text[i];
    if (quoted) {
      ensure(c !== undefined, "Unclosed quote in CSV.");
      if (c !== '"') value += c;
      else if (text[i + 1] === '"') { value += '"'; i++; }
      else { quoted = false; closed = true; }
    } else if (c === "," || c === "\r" || c === "\n" || c === undefined) {
      row.push(value);
      ensure(row.length <= 256, "Too many columns. Export a smaller set of fields.");
      value = "";
      const blank = !closed && row.length === 1 && row[0] === "";
      closed = false;
      if (c !== ",") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        if (!blank) yield row;
        row = [];
      }
    } else if (c === '"') {
      ensure(!value && !closed, "Unexpected quote in CSV.");
      quoted = true;
    } else {
      ensure(!closed, "Unexpected text after a closing quote.");
      value += c;
    }
    ensure(value.length <= 512 * 1024, "A CSV field exceeds 512 KiB. Export the address and unsubscribe columns only.");
  }
}

// Intentionally conservative, including for values written to a spreadsheet.
// Names, wildcards, phone numbers and domain-wide rules need a separate review.
export function supportedEmail(s) {
  if (s.length > 254 || s.includes("..") || !/^[a-z0-9_][a-z0-9_.+%'!-]{0,63}@[a-z0-9.-]+$/i.test(s)) return false;
  const [local, domain] = s.split("@");
  return !local.endsWith(".") && domain.includes(".") &&
    domain.split(".").every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label));
}

export function suppressionCSV(addresses) {
  ensure(addresses.every(supportedEmail), "Unsupported address for spreadsheet export.");
  return ["suppressed_email", ...addresses].join("\r\n") + "\r\n";
}

function readList(text) {
  const lines = records(text);
  const header = lines.next().value?.map(normalize);
  ensure(header && new Set(header).size === header.length, "Missing or duplicate CSV headings.");
  const single = header.length === 1 && ["email", "email address", "suppressed_email"].includes(header[0]);
  const smart = header.includes("lead email") && header.includes("is unsubscribed");
  const lemlist = header.length === 4 && ["_id", "value", "source", "createdat"].every((n) => header.includes(n));
  ensure(single || smart || lemlist, "Unsupported CSV headings. Use the documented format or a single email column of opt-outs.");
  const emailIndex = single ? 0 : header.indexOf(smart ? "lead email" : "value");
  const flagIndex = header.indexOf("is unsubscribed");
  const stops = new Set();
  let rows = 0, total = 0;
  for (const row of lines) {
    rows++;
    const pos = " at CSV record " + (rows + 1) + ".";
    ensure(rows <= 250000, "The list exceeds 250,000 rows. Split it into matching sets.");
    ensure(row.length === header.length, "Wrong column count" + pos);
    if (smart) {
      const flag = normalize(row[flagIndex]);
      if (["no", "0", "false"].includes(flag)) continue;
      ensure(["yes", "1", "true"].includes(flag), "Unknown unsubscribe flag" + pos);
    }
    const email = normalize(row[emailIndex]);
    ensure(supportedEmail(email), "Unsupported email or non-email rule" + pos + " Review these rules separately.");
    stops.add(email);
    total++;
  }
  ensure(rows, "The CSV is empty. Export the complete list before comparing.");
  const type = single ? "Email opt-outs" : smart ? "Smartlead unsubscribe flags" : "lemlist email variables";
  return { stops, summary: { type, counts: { rows, suppressions: total }, distinctStops: stops.size,
    duplicates: total - stops.size } };
}

// Locally selected exports arrive as transferred bytes. Node callers and
// previews can also pass a File. No File reads are required inside WebKit workers.
export async function fileBytes(file) {
  const data = file.buffer instanceof ArrayBuffer ? file.buffer : await file.arrayBuffer();
  ensure(data.byteLength === file.size, "A selected file changed. Choose the original again.");
  return data;
}

export async function load(file, mode) {
  ensure(file?.size && file.size <= maxBytes, "Use a non-empty file up to 32 MiB.");
  const bytes = await fileBytes(file);
  let text;
  try { text = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch { throw new Error("Choose an export encoded as UTF-8."); }
  const parsed = mode === "lists" && /\.csv$/i.test(file.name) ? readList(text) : await verifySnapshot(text);
  parsed.summary.sha256 = await sha256(bytes);
  return parsed;
}

const labels = {
  missing_stop: "Keep blocked. Reconcile this address with the destination opt-out list.",
  delivery_unknown: "Check the original mailbox and provider receipt before any retry.",
  delivery_review: "Review the unmatched delivery report in the original mailbox.",
  missing_reply: "Locate the reply in the original mailbox and assign an owner.",
  changed_reply: "Check the reply history before treating this conversation as open.",
  missing_meeting: "Reconcile the missing meeting with the calendar owner.",
  changed_meeting: "Confirm the meeting time and outcome with the calendar owner.",
  changed_address: "Check the changed address and its permissions with the record owner.",
  missing_contact: "Confirm the removal or deletion with the account owner.",
  missing_job: "Check the missing job against the original activity. Do not replay it.",
  changed_job: "Reconcile earlier delivery evidence with the provider before a retry.",
  missing_event: "Check the original activity log for this missing event.",
  changed_event: "Review the conflicting history with the original account owner.",
  open_reply: "Assign a reviewer to check the original conversation and permission.",
};

export function campaignActions(earlier, later, stops, add) {
  const current = (later || earlier).maps;
  const source = earlier.maps;
  const changed = new Set();
  const unresolved = new Set();
  if (later) {
    ensure(earlier.campaign.id === later.campaign.id, "Use two exports of the same campaign. Compare opt-out lists for a move between campaigns.");
    const a = earlier.summary.exportedAt, b = later.summary.exportedAt;
    if (a && b) ensure(Date.parse(b) >= Date.parse(a), "The second file was exported earlier. Switch the files.");
    for (const [id, person] of source.contacts) {
      const now = current.contacts.get(id);
      if (!now) add("missing_contact", id, id);
      else if (normalize(person.email) !== normalize(now.email)) { changed.add(id); add("changed_address", id, id); }
    }
    for (const name of ["replies", "meetings", "jobs", "events"]) {
      const kind = name === "replies" ? "reply" : name.slice(0, -1);
      for (const [id, row] of source[name]) {
        const next = current[name].get(id);
        const oldContact = row.prospect_id;
        if (!next) { add("missing_" + kind, id, oldContact, row.status || row.state || row.kind); continue; }
        const changedLink = next.prospect_id !== oldContact;
        const changedReply = name === "replies" && ["sent", "discarded"].includes(row.status) && row.status !== next.status;
        const changedMeeting = name === "meetings" && (row.status !== next.status || row.scheduled_for !== next.scheduled_for);
        const changedJob = name === "jobs" && ((row.provider_outcome === "accepted" && next.provider_outcome !== "accepted") ||
          (row.reported_sent === true && next.reported_sent !== true));
        const changedEvent = name === "events" && (row.kind !== next.kind || row.job_id !== next.job_id || row.occurred_at !== next.occurred_at);
        if (changedLink || changedReply || changedMeeting || changedJob || changedEvent) {
          add("changed_" + kind, id, oldContact, row.status || row.state || row.kind);
          if (name === "replies" || name === "jobs") unresolved.add(next.prospect_id);
        }
      }
    }
  }
  for (const [id, job] of current.jobs) {
    if (["running", "delivery_unknown"].includes(job.state) || ["running", "unknown"].includes(job.provider_outcome)) {
      add("delivery_unknown", id, job.prospect_id);
      unresolved.add(job.prospect_id);
    }
  }
  for (const [id, p] of current.contacts) if (p.status === "delivery_review") add("delivery_review", id, id);
  for (const [id, reply] of current.replies) {
    const p = current.contacts.get(reply.prospect_id);
    if (["pending", "approved"].includes(reply.status) && !stops.has(normalize(p.email)) &&
        !changed.has(p.id) && !unresolved.has(p.id) &&
        !["unsubscribed", "dead", "bounced", "delivery_review"].includes(p.status)) {
      add("open_reply", id, p.id, reply.received_at);
    }
  }
}

export async function inspectFiles(mode, before, after) {
  ensure(globalThis.crypto?.subtle, "This browser cannot verify files here. Use a supported secure browser or the saved offline checker.");
  ensure(mode === "campaign" || mode === "lists", "Choose a check.");
  if (mode === "lists") ensure(before && after, "Choose both opt-out exports.");
  const files = [];
  for (const file of [before, after].filter(Boolean)) {
    try { files.push(await load(file, mode)); }
    catch (err) { throw new Error((files.length ? "Second file. " : "First file. ") + err.message); }
  }
  const [a, b] = files;
  ensure(a, "Choose an original export.");
  const known = new Set([...a.stops, ...(b?.stops || [])]);
  const missingStops = b ? [...a.stops].filter((v) => !b.stops.has(v)).sort() : [];
  const actions = [];
  const add = (kind, ref, contactId, previous) => {
    const current = (b || a).maps?.contacts.get(contactId);
    const original = a.maps?.contacts.get(contactId);
    const recipient = kind.startsWith("missing_") || kind === "changed_address" ? original : current;
    actions.push({ kind, ref, contactId: contactId || null, email: recipient?.email || null, previous: previous || null });
  };
  for (const address of missingStops) add("missing_stop", address);
  if (mode === "campaign") campaignActions(a, b, known, add);
  const counts = {};
  for (const { kind } of actions) counts[kind] = (counts[kind] || 0) + 1;
  return { mode, sameFile: Boolean(b && a.summary.sha256 === b.summary.sha256),
    files: files.map((item) => item.summary), counts, actions, missingStops, knownStops: known.size,
    descriptions: Object.fromEntries(Object.keys(counts).map((kind) => [kind, labels[kind]])),
    canExportStops: missingStops.length > 0 && missingStops.every(supportedEmail) };
}
