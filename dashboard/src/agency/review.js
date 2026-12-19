// One review, one client. Only the worker and offline tests load contact-level records.
import { campaignActions, load, sha256, supportedEmail, suppressionCSV } from "../handoff/check.js";

export const MAX_ROUNDS = 12;
export const MAX_FILES_BYTES = 128 * 1024 * 1024;
const MAX_ADDRESSES = 250000;
const enc = new TextEncoder();
export const fingerprint = (value) => sha256(enc.encode(value));
export function requireValue(value, message) {
  if (!value) throw new Error(message);
}

export const categories = {
  active_campaign: ["Pause the destination", "The campaign file does not confirm a pause. Stop sending in the original system and export it again."],
  missing_stop: ["Missing opt-outs", "Keep these addresses blocked. Add them only to the destination opt-out list, then obtain a fresh export."],
  delivery_unknown: ["Unconfirmed deliveries", "Check the original sending mailbox and provider result. Never retry from a missing record."],
  delivery_review: ["Unmatched delivery reports", "Keep this contact on hold until the original mailbox and the correct recipient have been reconciled."],
  missing_reply: ["Missing replies", "Find the conversation in the original inbox and assign the next action."],
  changed_reply: ["Conflicting replies", "Check the original conversation before assigning a response."],
  open_reply: ["Replies needing an owner", "Confirm ownership in the original inbox. No reply will be sent here."],
  missing_meeting: ["Missing meetings", "Check the original calendar and confirm the meeting status with its owner."],
  changed_meeting: ["Changed meetings", "Confirm the current time and outcome with the calendar owner."],
  missing_contact: ["Missing contacts", "Confirm the removal with the client. Respect deletion requests."],
  changed_address: ["Changed addresses", "Confirm the identity and applicable opt-outs before accepting the change."],
  missing_job: ["Missing jobs", "Reconcile with the original activity history. Do not replay a job."],
  changed_job: ["Conflicting job records", "Confirm the earlier delivery evidence with the original provider."],
  missing_event: ["Missing activity", "Locate the event in the original activity log."],
  changed_event: ["Conflicting activity", "Check the event, time and linked records against the original activity log."],
};
export const locked = (kind) => ["active_campaign", "missing_stop", "delivery_unknown", "delivery_review"].includes(kind);

export function alias(value, label) {
  requireValue(typeof value === "string" && value.trim().length >= 2 && value.length <= 64 &&
    !/[@\u0000-\u001f\u007f]/u.test(value), "Enter " + label + " using 2–64 characters, without email addresses.");
  return value.trim();
}

function count(n, label) {
  requireValue(Number.isSafeInteger(n) && n >= 0 && n <= MAX_ADDRESSES,
    "Enter " + label + " as a whole number from 0 to 250,000.");
  return n;
}

function reserved(address) {
  return /@(?:[^@]*\.)?(?:test|invalid|example|localhost|example\.(?:org|net|com))$/i.test(address);
}

function campaignShape(data) {
  const { maps, campaign } = data;
  requireValue(maps && data.summary.exportedAt && /(?:Z|[+-]\d\d:\d\d)$/.test(data.summary.exportedAt),
    "Use a dated Attainly campaign JSON with a time zone.");
  requireValue(campaign.id && maps.contacts.size <= MAX_ADDRESSES, "Choose one campaign of up to 250,000 contacts.");
  for (const group of ["contacts", "jobs", "replies", "meetings", "events"]) {
    const column = group === "jobs" ? "state" : group === "events" ? "kind" : "status";
    for (const row of maps[group].values()) {
      requireValue(typeof row[column] === "string" && row[column].trim(), "Missing " + column + " in " + group + ".");
    }
  }
}

async function parse(file, mode, label) {
  try {
    requireValue(file && typeof file.name === "string" && /\.(csv|json)$/i.test(file.name), "Select a CSV or JSON export.");
    if (mode === "campaign") requireValue(/\.json$/i.test(file.name), "Use two Attainly campaign JSON exports.");
    const data = await load(file, mode);
    if (data.campaign) campaignShape(data);
    const summary = { ...data.summary, bytes: file.size };
    let training = false;
    for (const email of data.stops) {
      requireValue(supportedEmail(email), "An unsupported address or rule requires separate review.");
      if (reserved(email)) training = true;
    }
    if (data.maps && !training) {
      for (const contact of data.maps.contacts.values()) {
        if (reserved(contact.email)) { training = true; break; }
      }
    }
    // Only normalize the date for summaries. Never forward source strings to a receipt.
    if (summary.exportedAt) summary.exportedAt = new Date(summary.exportedAt).toISOString();
    return { ...data, summary, training };
  } catch (error) {
    throw new Error(label + ". " + error.message);
  }
}

const addressOf = (contact) => contact?.email?.trim().toLowerCase() || "";

// A job id is insufficient. Never let a new recipient, an edited address or a
// different attempt provide evidence for an earlier uncertain delivery.
function deliveryHolds(state, current) {
  const holds = new Map(state.holds);
  const deliveryReviews = new Map(state.deliveryReviews);
  const { contacts, jobs } = current.maps;
  for (const [id, job] of jobs) {
    const person = job.prospect_id;
    const email = addressOf(contacts.get(person));
    const key = JSON.stringify([id, person, email, job.kind, job.attempt]);
    const accepted = job.provider_outcome === "accepted";
    const complete = accepted && job.state === "succeeded" && job.reported_sent === true && job.preview === false;
    if (["delivery_unknown", "running"].includes(job.state) || ["unknown", "running"].includes(job.provider_outcome)
        || (accepted && !complete)) {
      holds.set(key, { id, person, email });
    } else if (complete && person && email && job.kind && Number.isSafeInteger(job.attempt)) {
      holds.delete(key);
    }
  }
  for (const [id, person] of contacts) {
    const email = addressOf(person);
    const key = JSON.stringify([id, email]);
    if (person.status === "delivery_review") deliveryReviews.set(key, { id, email });
    else if (email && ["unsubscribed", "dead", "bounced"].includes(person.status)) deliveryReviews.delete(key);
  }
  return { holds, deliveryReviews };
}

// Keep each first observation, including destination-only history. Promote pending
// records when they become terminal so a subsequent loss of evidence stays visible.
function addHistory(state, current) {
  const history = state.history;
  for (const group of ["contacts", "events", "replies", "jobs", "meetings"]) {
    for (const [id, row] of current.maps[group]) {
      const first = history.maps[group].get(id);
      const finalReply = group === "replies" && first && !["sent", "discarded"].includes(first.status)
        && ["sent", "discarded"].includes(row.status);
      const accepted = group === "jobs" && first && row.provider_outcome === "accepted" && first.provider_outcome !== "accepted";
      if (!first || ((accepted || finalReply) && row.prospect_id === first.prospect_id)) {
        history.maps[group].set(id, row);
      }
    }
  }
}

function campaignDiff(state, current, stops, groups) {
  const first = state.history;
  const { holds, deliveryReviews } = deliveryHolds(state, current);
  function add(kind, ref, contactId, previous, heldAddress) {
    const old = first.maps.contacts.get(contactId);
    const now = current.maps.contacts.get(contactId);
    const email = heldAddress ?? ((kind === "changed_address" || kind.startsWith("missing_") ? old : now)?.email || old?.email || "");
    (groups[kind] ||= []).push({ ref, email, previous: previous || "" });
  }
  // A hold that drops out of a file is still a hold. A name change or a note
  // cannot clear it. No value in this workbench can schedule or release a send.
  const waiting = new Set();
  for (const { id, person, email } of holds.values()) {
    add("delivery_unknown", id, person, "", email);
    waiting.add(person);
  }
  for (const { id, email } of deliveryReviews.values()) {
    add("delivery_review", id, id, "", email);
    waiting.add(id);
  }
  campaignActions(first, current, stops, (kind, ref, contact, previous) => {
    if (kind === "delivery_unknown" || kind === "delivery_review") return;
    if (kind === "open_reply" && waiting.has(contact)) return;
    add(kind, ref, contact, previous);
  });
  return { holds, deliveryReviews };
}

function setup(config, data) {
  const { mode, sourceCount, contactCount, client, owner } = config;
  requireValue(["lists", "campaign"].includes(mode), "Choose opt-outs or campaign history.");
  requireValue(config.authorized === true, "Confirm permission to review this client and pause the affected work.");
  const expected = count(sourceCount, "the independently confirmed opt-out count");
  requireValue(data.stops.size === expected, "Source count mismatch. Expected " + expected +
    (expected === 1 ? " distinct email opt-out, found " : " distinct email opt-outs, found ") + data.stops.size + ". Confirm export scope and filters before starting.");
  if (mode === "campaign") {
    requireValue(count(contactCount, "the client’s contact count") === data.maps.contacts.size,
      "The source contact count differs from the client’s total. Check the complete export.");
  } else {
    requireValue(expected > 0, "The source has no positive opt-out records. Use a nonempty source or review the empty list with the client.");
  }
  return {
    mode, sourceCount: expected, contactCount: mode === "campaign" ? contactCount : null,
    client: alias(client, "a client alias"), owner: alias(owner, "an owner"), authorized: true,
  };
}

export class AgencyReview {
  static async start(config, source, destination, sample = false) {
    const data = await parse(source, config.mode, "Original export");
    const review = new AgencyReview();
    review.config = setup(config, data);
    review.id = crypto.randomUUID();
    review.sample = sample;
    review.training = data.training || sample;
    review.source = data.summary;
    review.known = new Set(data.stops);
    review.last = data.stops;
    review.rounds = [];
    review.seen = new Set([data.summary.sha256]);
    review.repairFiles = new Set();
    review.holds = new Map();
    review.deliveryReviews = new Map();
    if (config.mode === "campaign") {
      review.history = { campaign: { id: data.campaign.id }, maps: data.maps, summary: data.summary };
      Object.assign(review, deliveryHolds(review, data));
    }
    await review.append(destination, config.authorized, config.destinationCount);
    return review;
  }

  get latest() { return this.rounds.at(-1); }

  // Every successful recheck creates a new round. Validation and hashing finish
  // before the prior review is touched, including its client acknowledgment.
  async append(file, sameClient, destinationCount) {
    requireValue(sameClient === true, "Confirm an independent export from the same client and scope.");
    requireValue(this.rounds.length < MAX_ROUNDS, "This review reached 12 checks. Preserve the receipt and all known blocks.");
    const bytes = this.rounds.reduce((n, r) => n + r.file.bytes, this.source.bytes);
    requireValue(file && bytes + file.size <= MAX_FILES_BYTES, "Choose an export within the 128 MiB combined limit.");
    const parsed = await parse(file, this.config.mode, "Destination export");
    const fileInfo = parsed.summary;
    requireValue(!this.seen.has(fileInfo.sha256), "These bytes already appear in this review. Use an independent destination export.");
    requireValue(!this.repairFiles.has(fileInfo.sha256), "This matches a repair file. Re-export the destination after applying the blocks.");
    const destinationId = this.destinationId || this.history?.campaign.id;
    if (destinationId) {
      requireValue(destinationId === parsed.campaign?.id, "Keep using JSON from the same campaign for every destination snapshot.");
      const last = this.latest?.file || this.source;
      requireValue(Date.parse(fileInfo.exportedAt) > Date.parse(last.exportedAt),
        "Use an export dated after the last snapshot of this campaign.");
    }
    if (this.config.mode === "lists" && parsed.stops.size && this.known.size) {
      let overlap = false;
      for (const address of parsed.stops) {
        if (this.known.has(address)) { overlap = true; break; }
      }
      requireValue(overlap, "No overlap with any known opt-out. Confirm the client and scope separately before combining these files.");
    }
    count(destinationCount, "the destination opt-out count");
    requireValue(parsed.stops.size === destinationCount, "Destination count mismatch. Expected " + destinationCount +
      ", found " + parsed.stops.size + ". Confirm filters and scope in the destination. This file has not been added.");
    const known = new Set(this.known);
    for (const value of parsed.stops) known.add(value);
    requireValue(known.size <= MAX_ADDRESSES, "Over 250,000 distinct opt-outs. Review smaller client scopes separately.");
    const missing = [];
    let lost = 0;
    for (const address of known) {
      if (!parsed.stops.has(address)) {
        missing.push(address);
        if (this.last.has(address)) lost++;
      }
    }
    missing.sort();
    const groups = {};
    if (parsed.campaign && !["paused", "completed", "cancelled"].includes(parsed.campaign.status)) {
      groups.active_campaign = [{ ref: parsed.campaign.id, email: "", previous: "Pause unconfirmed" }];
    }
    if (missing.length) groups.missing_stop = missing.map((email) => ({ email, ref: "", previous: "" }));
    const campaign = this.config.mode === "campaign";
    const holds = campaign ? campaignDiff(this, parsed, known, groups) : null;
    const decisions = {};
    const counts = {};
    for (const kind of Object.keys(categories)) {
      if (!groups[kind]) continue;
      counts[kind] = groups[kind].length;
      decisions[kind] = { owner: this.latest?.decisions[kind]?.owner || this.config.owner, priorOwners: [], reference: "" };
    }

    const restored = (this.latest?.missing || 0) - (missing.length - lost);
    const round = {
      file: fileInfo, destinationCount, known: known.size, newBlocks: known.size - this.known.size, checkedAt: new Date().toISOString(),
      missing: missing.length, lost, restored, counts, decisions, approval: null,
    };
    const combined = suppressionCSV([...known].sort());
    const delta = missing.length ? suppressionCSV(missing) : null;
    const repairDigests = await Promise.all([combined, delta].filter(Boolean).map(fingerprint));
    if (campaign) {
      addHistory(this, parsed);
      this.holds = holds.holds;
      this.deliveryReviews = holds.deliveryReviews;
    }
    this.destinationId = parsed.campaign?.id;
    this.groups = groups;
    this.known = known;
    this.last = parsed.stops;
    this.training ||= parsed.training;
    this.seen.add(fileInfo.sha256);
    for (const sha of repairDigests) this.repairFiles.add(sha);
    this.combined = combined;
    this.delta = delta;
    this.rounds.push(round);
  }

  get blockers() {
    return Object.keys(this.latest.counts).filter((k) => locked(k) || !this.latest.decisions[k].reference);
  }

  decide(kind, owner, reference) {
    requireValue(!this.latest.approval, "A recorded review is read-only. Recheck a new export to open the next round.");
    requireValue(Object.hasOwn(this.latest.decisions, kind), "Select an existing group.");
    requireValue(!locked(kind) || !reference, "A protected hold requires a fresh export. A note cannot clear it.");
    const previous = this.latest.decisions[kind];
    const name = alias(owner, "an owner");
    const priorOwners = previous.priorOwners.slice();
    if (previous.owner !== name && !priorOwners.includes(previous.owner)) priorOwners.push(previous.owner);
    requireValue(priorOwners.length <= 12, "Too many different owners for this group. Check the assignment with the client.");
    this.latest.decisions[kind] = {
      owner: name, priorOwners, reference: reference ? alias(reference, "an external evidence reference") : "",
    };
  }

  acknowledge(input) {
    const { reference, reviewer, baseline, minutes, finding, confirmed } = input;
    requireValue(!this.latest.approval && !this.blockers.length, "Resolve all holds and document every open group first.");
    requireValue(confirmed === true, "Confirm that a second reviewer checked the scope and the external records.");
    const who = alias(reviewer, "a second reviewer");
    const owners = [this.config.owner, ...this.rounds.flatMap((round) =>
      Object.values(round.decisions).flatMap((d) => [d.owner, ...d.priorOwners]))];
    const identity = (name) => name.normalize("NFKC").toLowerCase().replace(/\s+/gu, " ");
    requireValue(owners.every((owner) => identity(who) !== identity(owner)), "Use a reviewer different from the assigned operators.");
    const measured = value => Number.isSafeInteger(value) && value > 0 && value <= 20160;
    requireValue(measured(minutes), "Enter the measured rehearsal time in whole minutes from 1 to 20,160.");
    requireValue(baseline === null || measured(baseline), "Enter a measured previous time or explicitly mark it unavailable.");
    requireValue(typeof finding === "boolean", "Record whether the client confirmed a material discrepancy.");
    this.latest.approval = {
      reviewer: who, reference: alias(reference, "the client’s review reference"),
      baseline, minutes, finding, confirmed: true, at: new Date().toISOString(),
    };
  }

  view() {
    return {
      id: this.id, source: this.source, config: this.config, rounds: this.rounds,
      sample: this.sample, training: this.training, blockers: this.blockers,
    };
  }

  page(kind, search = "", offset = 0, limit = 20) {
    requireValue(Object.hasOwn(this.groups, kind), "Choose a current review group.");
    const query = search.trim().toLowerCase();
    const rows = query ? this.groups[kind].filter((r) =>
      r.ref.toLowerCase().includes(query) || r.email.toLowerCase().includes(query)) : this.groups[kind];
    return { total: rows.length, rows: rows.slice(offset, offset + limit) };
  }
}
