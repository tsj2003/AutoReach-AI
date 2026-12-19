// Saved cases contain private operator references, never a contact list.
// A client can replay the redacted receipt from their own exports. A matching
// checksum is a consistency check. It provides no evidence of issuer identity.
import { fileBytes, sha256 } from "../handoff/check.js";
import { AgencyReview, fingerprint, MAX_FILES_BYTES, MAX_ROUNDS, requireValue } from "./review.js";
import { exampleFiles } from "./examples.js";

const PUBLIC = "attainly.agency.receipt.v1";
const WORK = "attainly.agency.progress.v1";
const canonical = (input) => JSON.stringify(input, (_, value) =>
  !value || typeof value !== "object" || Array.isArray(value) ? value :
    Object.fromEntries(Object.keys(value).sort().map((k) => [k, value[k]])));
const equal = (a, b) => canonical(a) === canonical(b);

function publicRound({ file, checkedAt, destinationCount, known, newBlocks, missing, lost, restored, counts, decisions, approval }) {
  return {
    file, checkedAt, destinationCount, known, newBlocks, missing, lost, restored, counts,
    documented: Object.keys(decisions).filter((k) => decisions[k].reference).sort(),
    attestation: approval ? {
      at: approval.at, baseline: approval.baseline, minutes: approval.minutes, finding: approval.finding,
    } : null,
  };
}

export function receipt(review) {
  const rounds = review.rounds.map(publicRound);
  return {
    format: PUBLIC, id: review.id, mode: review.config.mode,
    sample: review.sample, training: review.training, source: review.source, rounds,
    expectedOptOuts: review.config.sourceCount, expectedContacts: review.config.contactCount,
    status: review.latest.approval ? "reviewed" : review.blockers.length ? "hold" : "awaiting_review",
  };
}

export async function pack(review, isPrivate) {
  const data = isPrivate ? { format: WORK, ...review.view() } : receipt(review);
  return JSON.stringify({ data, sha256: await fingerprint(canonical(data)) }, null, 2) + "\n";
}

function timestamp(value) {
  requireValue(typeof value === "string" && Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString() === value, "Invalid review timestamp.");
  return value;
}

async function readRecord(file, isPrivate) {
  requireValue(file?.size && file.size <= 1024 * 1024, "Select a saved JSON review of up to 1 MiB.");
  let record;
  try { record = JSON.parse(new TextDecoder("utf-8", { fatal:true }).decode(await fileBytes(file))); }
  catch { throw Error("The saved JSON cannot be read."); }
  requireValue(record?.data?.format === (isPrivate ? WORK : PUBLIC),
    isPrivate ? "Choose a private progress file to resume." : "Choose a client receipt to verify.");
  const data = record.data;
  requireValue(record.sha256 === await fingerprint(canonical(data)), "Saved file checksum mismatch. Use the original download.");
  requireValue(typeof data.id === "string" && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(data.id) &&
    typeof data.sample === "boolean" && typeof data.training === "boolean" &&
    Array.isArray(data.rounds) && data.rounds.length >= 1 && data.rounds.length <= MAX_ROUNDS, "Invalid review history.");
  return data;
}

export async function describeRecord(file, isPrivate) {
  const data = await readRecord(file, isPrivate);
  return { id: data.id, files: data.rounds.length + 1, sample: data.sample, training: data.training };
}

async function orderExports(data, exports) {
  const needed = [data.source, ...data.rounds.map((r) => r.file)];
  const selected = data.sample ? exampleFiles().slice(0, needed.length) : exports;
  requireValue(selected?.length === needed.length, "Choose exactly " + needed.length + " exports including the source and every destination check.");
  requireValue(selected.reduce((n, f) => n + f.size, 0) <= MAX_FILES_BYTES, "The selected exports exceed 128 MiB.");
  const matches = new Map();
  for (const file of selected) {
    requireValue(file.size > 0 && file.size <= 32 * 1024 * 1024, "Use nonempty exports of up to 32 MiB each.");
    const digest = await sha256(await fileBytes(file));
    requireValue(!matches.has(digest), "Duplicate export selected. Choose each source and destination file once.");
    matches.set(digest, file);
  }
  return needed.map((s, i) => {
    const match = matches.get(s.sha256);
    requireValue(match, "Missing or changed " + (i ? "destination export for check " + i : "original source export") + ".");
    return match;
  });
}

function restoreDecision(review, saved, privateProgress) {
  review.latest.checkedAt = timestamp(saved.checkedAt);
  if (privateProgress) {
    for (const [kind, item] of Object.entries(saved.decisions)) {
      for (const owner of item.priorOwners) review.decide(kind, owner, "");
      review.decide(kind, item.owner, item.reference);
    }
  } else {
    // Reconstruct only the declaration that documentation existed. Proof of
    // who reviewed or what was documented lives outside the client receipt.
    for (const kind of saved.documented) review.decide(kind, "Operator", "Declared");
  }
  const approval = privateProgress ? saved.approval : saved.attestation;
  if (!approval) return;
  review.acknowledge(privateProgress ? approval : {
    ...approval, reviewer: "Reviewer", confirmed: true, reference: "Declared",
  });
  review.latest.approval.at = timestamp(approval.at);
}

async function rebuild(data, ordered, privateProgress) {
  const [source, ...later] = ordered;
  const config = privateProgress ? data.config : {
    mode: data.mode, sourceCount: data.expectedOptOuts, contactCount: data.expectedContacts,
    authorized: true, client: "Client", owner: "Operator",
  };
  const review = await AgencyReview.start({ ...config, destinationCount: data.rounds[0].destinationCount },
    source, later[0], data.sample);
  review.id = data.id;
  for (let i = 0; i < data.rounds.length; i++) {
    if (i) await review.append(later[i], true, data.rounds[i].destinationCount);
    restoreDecision(review, data.rounds[i], privateProgress);
  }
  // Check the complete derived history. Never accept stored totals, holds or
  // completion state just because the JSON was checksummed successfully.
  const computed = privateProgress ? { format: WORK, ...review.view() } : receipt(review);
  requireValue(equal(computed, data), "Evidence mismatch. The saved history differs from the selected exports.");
  return privateProgress ? review : computed;
}

// A receipt on its own cannot establish that the operator kept every earlier
// destination. The client may pin that history with a copy they already hold.
// Recalculate each receipt independently before comparing the review statements.
export async function reopen(file, exports, privateProgress, previous = null) {
  const data = await readRecord(file, privateProgress);
  const ordered = await orderExports(data, exports);
  if (!previous) return rebuild(data, ordered, privateProgress);
  requireValue(!privateProgress, "Use Verify receipt to compare earlier client evidence.");
  const earlier = await readRecord(previous, false);
  requireValue(earlier.id === data.id && earlier.mode === data.mode && earlier.sample === data.sample,
    "These receipts belong to a different review. Ask for the original review with its full history.");
  const n = earlier.rounds.length;
  requireValue(data.rounds.length >= n, "This receipt has fewer checks than your earlier copy. Request the full history.");
  requireValue(earlier.source.sha256 === data.source.sha256 && earlier.rounds.every((r,i) =>
    r.file.sha256 === data.rounds[i].file.sha256 && r.checkedAt === data.rounds[i].checkedAt),
    "The file history differs from your earlier receipt. Keep both copies and reconcile the original exports.");
  await rebuild(earlier, ordered.slice(0, n + 1), false);
  const latest = await rebuild(data, ordered, false);
  for (const [i, prior] of earlier.rounds.entries()) {
    const current = latest.rounds[i];
    requireValue(!prior.attestation || equal(prior.attestation, current.attestation),
      "An earlier review statement changed or disappeared. Check with the original reviewer.");
    requireValue(prior.documented.every(k => current.documented.includes(k)),
      "Previously declared documentation is missing. Confirm the records with the assigned operator.");
  }
  // priorChecks describes this local verification only. Never add it to the saved receipt.
  return { ...latest, priorChecks: n };
}
