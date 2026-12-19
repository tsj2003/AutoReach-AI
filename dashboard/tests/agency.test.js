import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { AgencyReview, MAX_ROUNDS } from "../src/agency/review.js";
import { exampleConfig, exampleFiles } from "../src/agency/examples.js";
import { pack, describeRecord, reopen } from "../src/agency/receipts.js";

const csv = (text) => new File([text], "list.csv", { type: "text/csv" });
const list = (...keys) => csv("email\n" + keys.map((s) => s + "@example.test").join("\n") + "\n");
const asJSON = (text) => new File([text], "review.json", { type: "application/json" });
const options = { mode: "lists", client: "Studio", owner: "River", sourceCount: 2, destinationCount: 2, authorized: true };
const start = () => AgencyReview.start(options, list("oak", "pine"), list("pine", "elm"));
const approved = { reviewer: "Cameron", reference: "Desk-74", confirmed: true, finding: true, baseline: 70, minutes: 28 };
const saved = async (r, privateFile) => asJSON(await pack(r, privateFile));

test("regression: a destination-only opt-out can disappear even when all source rows are recovered", async () => {
  const r = await start();
  assert.deepEqual(r.latest.counts, { missing_stop: 1 });
  assert.equal(r.delta, "suppressed_email\r\noak@example.test\r\n");
  await r.append(list("pine", "oak"), true, 2);
  assert.equal(r.delta, "suppressed_email\r\nelm@example.test\r\n");
  assert.equal(r.combined, "suppressed_email\r\nelm@example.test\r\noak@example.test\r\npine@example.test\r\n");
  assert.equal(r.latest.restored, 1);
  assert.equal(r.latest.lost, 1);
  assert.equal(r.latest.known, 3);
  assert.throws(() => r.acknowledge(approved), /holds/);
  assert.throws(() => r.decide("missing_stop", "Ops", "checked"), /fresh export/);
  r.decide("missing_stop", "Ops", "");
  await r.append(list("elm", "oak", "pine"), true, 3);
  assert.equal(r.latest.missing, 0);
  assert.equal(r.delta, null);
  assert.equal(r.latest.restored, 1);
  assert.deepEqual(r.blockers, []);
});

test("source totals, scope, ambiguous fields and supported vendor formats", async () => {
  const source = csv('Lead Email,Is Unsubscribed,Reply Message\nA@example.test,yes,"One, two"\nA@example.test,1,\nb@example.test,no,\nB+desk@example.test,1,\n');
  const dest = csv("_id,value,source,createdAt\nk,a@example.test,import,2026-04-01\n");
  const r = await AgencyReview.start({ ...options, destinationCount: 1 }, source, dest);
  assert.equal(r.source.duplicates, 1);
  assert.equal(r.latest.known, 2);
  assert.equal(r.delta, "suppressed_email\r\nb+desk@example.test\r\n");
  for (const fields of [{ authorized: false }, { sourceCount: -1 }, { sourceCount: 1 }, { sourceCount: 2.5 },
      { sourceCount: null }, { owner: "   " }, { client: "buyer@example.test" }]) {
    await assert.rejects(AgencyReview.start({ ...options, destinationCount: 1, ...fields }, source, dest));
  }
  await assert.rejects(AgencyReview.start(options, source, source), /independent/);
  await assert.rejects(r.append(csv("Lead Email,Is Unsubscribed\nx@example.test,unknown"), true), /flag/);
  await assert.rejects(r.append(csv("email\n@domain.test"), true), /non-email/);
  await assert.rejects(r.append(csv("email\n"), true), /empty/);
  await assert.rejects(r.append(list("a"), false), /scope/);
  assert.equal(r.rounds.length, 1);
});

test("a repair artifact, a duplicate or malformed input cannot replace the latest verified round", async () => {
  const r = await start();
  const snapshot = await pack(r, true);
  for (const bad of [csv(r.combined), csv(r.delta), list("pine", "elm"), list("oak", "pine"),
      { name: "other.csv", size: 128 * 1024 * 1024 }, asJSON("{}")]) {
    await assert.rejects(r.append(bad, true));
    assert.equal(await pack(r, true), snapshot);
  }
  assert.equal(r.page("missing_stop", "OaK").total, 1);
  assert.equal(r.page("missing_stop", "pine").total, 0);
});

test("client statement requires a separate reviewer, actual minutes and evidence and is superseded on recheck", async () => {
  const r = await start();
  await r.append(list("pine", "elm", "oak"), true, 3);
  for (const v of [{ reviewer: " RiVeR " }, { reviewer: "Ｒｉｖｅｒ" }, { baseline: 0 }, { minutes: -1 },
      { minutes: "" }, { reference: "" }, { confirmed: false }, { finding: undefined }]) {
    assert.throws(() => r.acknowledge({ ...approved, ...v }));
  }
  r.acknowledge(approved);
  assert.throws(() => r.acknowledge(approved));
  await r.append(list("pine","oak"), true, 2);
  assert.equal(r.latest.approval, null);
  assert.equal(r.rounds[1].approval.reference, "Desk-74");
  assert.equal(r.latest.missing, 1);
  assert.throws(() => r.acknowledge(approved));
});

test("both reviewers reconstruct every check in order from a shuffled folder and detect a missing or changed export", async () => {
  const [a,b,c,d] = exampleFiles();
  const r = await AgencyReview.start(exampleConfig, a, b);
  r.decide("missing_stop", "Shift owner", "");
  await r.append(c, true, 4);
  await r.append(d, true, 5);
  r.acknowledge(approved);
  for (const isPrivate of [true, false]) {
    const file = await saved(r, isPrivate);
    const text = await file.text();
    assert(!text.includes("@example.test"));
    for (const term of ["Shift owner", "Woodland Studio", "Casey", "Desk-74", "Cameron"]) {
      assert.equal(text.includes(term), isPrivate);
    }
    assert.equal((await describeRecord(file, isPrivate)).files, 4);
    const copy = await reopen(file, [d,c,a,b], isPrivate);
    assert.equal(copy.id, r.id);
    assert.equal(copy.training, true);
    if (isPrivate) assert.equal(await pack(copy, true), text);
    else assert.equal(copy.status, "reviewed");
    await assert.rejects(reopen(file, [a,b,d], isPrivate), /exactly/);
    await assert.rejects(reopen(file, [a,b,c,c], isPrivate), /Duplicate/);
    await assert.rejects(reopen(file, [a,b,c,list("other")], isPrivate), /changed/);
    await assert.rejects(reopen(file, [a,b,c,d], !isPrivate), /progress|receipt/);
    await assert.rejects(reopen(asJSON(text.replace('"known": 5', '"known": 4')), [a,b,c,d], isPrivate), /checksum/);
  }
});

test("valid file hashes alone cannot turn an unresolved receipt into a verified review", async () => {
  const r = await start();
  const obj = JSON.parse(await pack(r, false));
  obj.data.rounds[0].known = 999;
  const canonical = JSON.stringify(obj.data, (_, v) => !v || typeof v !== "object" || Array.isArray(v) ? v :
    Object.fromEntries(Object.keys(v).sort().map((k) => [k, v[k]])));
  obj.sha256 = createHash("sha256").update(canonical).digest("hex");
  await assert.rejects(reopen(asJSON(JSON.stringify(obj)), [list("pine", "elm"),list("oak","pine")], false), /Evidence mismatch/);
});

test("sample only replays against embedded fictional exports and stays labeled after reopening", async () => {
  const files = exampleFiles();
  const r = await AgencyReview.start(exampleConfig, ...files.slice(0,2), true);
  await r.append(files[2], true, 4);
  assert.equal(r.latest.lost, 1);
  const restored = await reopen(await saved(r, true), [], true);
  assert.equal(restored.delta, "suppressed_email\r\nelm@example.test\r\n");
  await restored.append(files[3], true, 5);
  restored.acknowledge(approved);
  const verified = await reopen(await saved(restored, false), [], false);
  assert.equal(verified.training, true);
  assert.equal(verified.sample, true);
});

function base(day) {
  return {
    campaign: [{ id: "c", status: "paused", exported_at: "2026-12-" + String(day).padStart(2,"0") + "T12:30:00.123456+00:00" }],
    contacts: [
      { id: "p1", status: "unsubscribed", email: "p1@example.test" },
      { id: "p2", status: "replied", email: "p2@example.test" },
      { id: "p3", status: "replied", email: "p3@example.test" },
    ],
    suppressions: [{ prospect_id: "p1", email: "p1@example.test" }],
    replies: [{ id: "r1", prospect_id: "p1", status: "pending" }, { id: "r2", prospect_id: "p2", status: "pending" }],
    events: [{ id: "e", kind: "sent", prospect_id: "p2" }],
    meetings: [{ id: "m", prospect_id: "p2", status: "booked" }],
    jobs: [{ id: "j", prospect_id: "p2", state: "succeeded", provider_outcome: "accepted",
      kind: "email.send", reported_sent: true, preview: false, attempt: 1 }],
  };
}
function snapshot(parts) {
  const manifest = {};
  for (const [section, rows] of Object.entries(parts)) {
    const hash = createHash("sha256");
    for (const row of rows) hash.update(JSON.stringify(row, Object.keys(row).sort()) + "\n");
    manifest[section] = { rows: rows.length, sha256: hash.digest("hex") };
  }
  return asJSON(JSON.stringify({ format: "attainly.campaign.v1", ...parts, manifest }));
}
const campaign = { ...options, mode: "campaign", contactCount: 3, sourceCount: 1, destinationCount: 1 };

test("unknown sends and unmatched reports survive missing rows. A note cannot clear either", async () => {
  const b = base(11);
  b.jobs[0].state = "delivery_unknown";
  b.jobs[0].provider_outcome = "unknown";
  b.contacts[2].status = "delivery_review";
  const r = await AgencyReview.start(campaign, snapshot(base(10)), snapshot(b));
  assert.deepEqual(r.latest.counts, {delivery_unknown: 1, delivery_review: 1, changed_job: 1});
  assert.throws(() => r.decide("delivery_unknown", "Ops", "done"));
  const c = base(12);
  c.jobs = [];
  c.contacts.pop();
  await r.append(snapshot(c), true, 1);
  assert.equal(r.latest.counts.delivery_unknown, 1);
  assert.equal(r.latest.counts.delivery_review, 1);
  assert(!r.latest.counts.open_reply);
  const d = base(13);
  d.contacts[2].status = "bounced";
  await r.append(snapshot(d), true, 1);
  assert.deepEqual(r.latest.counts, {open_reply: 1});
  assert.equal(r.page("open_reply").rows[0].email, "p2@example.test");
});

test("campaign history tracks later records and requires fresh human documentation for each new check", async () => {
  const a = base(10), b = base(11), c = base(12), d = base(13);
  b.meetings[0].status = "cancelled";
  b.events.push({ id: "later", kind: "received", prospect_id: "p2" });
  b.replies[1].status = "sent";
  const r = await AgencyReview.start(campaign, snapshot(a), snapshot(b));
  assert.deepEqual(r.latest.counts, {changed_meeting: 1});
  r.decide("changed_meeting","Ops","calendar-42");
  r.acknowledge(approved);
  await r.append(snapshot(c), true, 1);
  assert.deepEqual(r.latest.counts, {changed_reply: 1, missing_event: 1});
  assert.equal(r.page("missing_event").rows[0].ref, "later");
  r.decide("missing_event","Archive","ticket-20");
  r.decide("changed_reply","Ops","crm-5");
  assert.throws(() => r.acknowledge({ ...approved, reviewer: "archive" }), /different/);
  r.acknowledge(approved);
  const restored = await reopen(await saved(r, true), [snapshot(b),snapshot(c),snapshot(a)], true);
  await restored.append(snapshot(d), true, 1);
  assert.equal(restored.latest.decisions.missing_event.owner,"Archive");
  assert.equal(restored.latest.decisions.missing_event.reference,"");
  assert.equal(restored.latest.approval, null);
  assert.throws(() => restored.acknowledge(approved));
});

test("campaign checks reject bad times, wrong totals, altered rows and another campaign", async () => {
  const a = snapshot(base(10)), b = snapshot(base(11));
  await assert.rejects(AgencyReview.start({ ...campaign, contactCount: 4 },a,b), /contact count/);
  const r = await AgencyReview.start(campaign,a,b);
  const other = base(12);
  other.campaign[0].id = "another";
  await assert.rejects(r.append(snapshot(other), true, 1), /same campaign/);
  await assert.rejects(r.append(snapshot(base(9)), true, 1), /dated after/);
  await assert.rejects(r.append(asJSON((await (snapshot(base(13))).text()).replace("p2@", "new@")), true), /Checksum/);
  const missingDate = base(13);
  delete missingDate.campaign[0].exported_at;
  await assert.rejects(r.append(snapshot(missingDate), true, 1), /dated/);
  assert.equal(r.rounds.length, 1);
});

test("review capacity stops before discarding earlier opt-outs", async () => {
  const r = await start();
  for (let n = 2; n <= MAX_ROUNDS; n++) await r.append(list("elm", "address" + n), true, 2);
  assert.equal(r.latest.known, MAX_ROUNDS + 2);
  await assert.rejects(r.append(list("next"), true), /12 checks/);
  assert.equal(r.latest.known, MAX_ROUNDS + 2);
});

test("an export marked active prevents completion even if the operator checked the permission box", async () => {
  const b = base(11);
  b.campaign[0].status = "active";
  const r = await AgencyReview.start(campaign, snapshot(base(10)), snapshot(b));
  assert.equal(r.latest.counts.active_campaign, 1);
  assert.throws(() => r.decide("active_campaign", "Ops", "paused"));
  const c = base(12);
  c.campaign[0].status = "paused";
  await r.append(snapshot(c), true, 1);
  assert(!r.latest.counts.active_campaign);
});

test("a disjoint opt-out list stays separate instead of merging records from another client", async () => {
  const r = await start();
  await assert.rejects(r.append(list("a","b"), true), /overlap/);
  assert.equal(r.latest.known, 3);
  assert(!r.combined.includes("a@example.test"));
});

test("second reviewer must differ from every operator, even after a reassignment and private replay", async () => {
  const a = list("oak", "pine"), b = list("pine", "elm"), c = list("pine", "elm", "oak");
  const r = await AgencyReview.start(options, a, b);
  r.decide("missing_stop", "First shift", "");
  r.decide("missing_stop", "Second shift", "");
  await r.append(c, true, 3);
  const copy = await reopen(await saved(r, true), [c, a, b], true);
  for (const reviewer of [" FIRST  SHIFT ", "Second shift"]) {
    assert.throws(() => copy.acknowledge({ ...approved, reviewer }), /different/);
  }
  copy.acknowledge(approved);
  const report = await saved(copy, false);
  assert.doesNotMatch(await report.text(), /shift/i);
  assert.equal((await reopen(report, [b,a,c], false)).status, "reviewed");
});

test("a successful job for a replacement address never releases the original delivery hold", async () => {
  const a = base(10), b = base(11);
  Object.assign(a.jobs[0], { state: "delivery_unknown", provider_outcome: "unknown" });
  b.contacts[1].email = "replacement@example.test";
  const r = await AgencyReview.start(campaign,snapshot(a),snapshot(b));
  assert.equal(r.latest.counts.delivery_unknown, 1);
  assert.equal(r.page("delivery_unknown").rows[0].email, "p2@example.test");
  r.decide("changed_address", "Ops", "ticket-4");
  assert.throws(() => r.acknowledge(approved), /holds/);
  await r.append(snapshot(base(12)), true, 1);
  assert(!r.latest.counts.delivery_unknown);
});

test("one job ID reassigned during an unknown outcome cannot erase the original recipient", async () => {
  const a = base(10), b = base(11), c = base(12);
  for (const s of [a,b]) Object.assign(s.jobs[0], { state: "delivery_unknown", provider_outcome: "unknown" });
  for (const s of [b,c]) s.jobs[0].prospect_id = "p3";
  const r = await AgencyReview.start(campaign,snapshot(a),snapshot(b));
  assert.equal(r.latest.counts.delivery_unknown, 2);
  await r.append(snapshot(c), true, 1);
  assert.equal(r.latest.counts.delivery_unknown, 1);
  assert.equal(r.page("delivery_unknown").rows[0].email, "p2@example.test");
  assert(!r.latest.counts.open_reply);
});

test("unmatched reports track the contact and the original address across edits", async () => {
  const a = base(10), b = base(11), c = base(12);
  for (const s of [a,b]) s.contacts[2].status = "delivery_review";
  for (const s of [b,c]) s.contacts[2].email = "replacement@example.test";
  c.contacts[2].status = "dead";
  const r = await AgencyReview.start(campaign,snapshot(a),snapshot(b));
  await r.append(snapshot(c), true, 1);
  assert.equal(r.latest.counts.delivery_review, 1);
  assert.equal(r.page("delivery_review").rows[0].email, "p3@example.test");
  const d = base(13);
  d.contacts[2].status = "bounced";
  await r.append(snapshot(d), true, 1);
  assert(!r.latest.counts.delivery_review);
});

test("ambiguous delivery flags never resolve an existing unknown outcome", async () => {
  const a = base(10);
  Object.assign(a.jobs[0], { state: "delivery_unknown", provider_outcome: "unknown", reported_sent: null });
  for (const update of [{ preview: true }, { reported_sent: false }, { reported_sent: null }, { attempt: 2 }]) {
    const b = base(11);
    Object.assign(b.jobs[0], update);
    const r = await AgencyReview.start(campaign,snapshot(a),snapshot(b));
    assert.equal(r.latest.counts.delivery_unknown, 1);
  }
});

test("an active Attainly destination cannot be cleared by switching to a flat CSV in opt-out mode", async () => {
  const a = base(10), b = base(11);
  b.campaign[0].status = "active";
  const r = await AgencyReview.start({ ...options, sourceCount:1, destinationCount:1 },snapshot(a),snapshot(b));
  assert.equal(r.latest.counts.active_campaign, 1);
  await assert.rejects(r.append(list("p1"),true), /campaign/);
  const other = base(12);
  other.campaign[0].id = "other";
  await assert.rejects(r.append(snapshot(other), true, 1), /campaign/);
  await r.append(snapshot(base(13)), true, 1);
  assert(!r.latest.counts.active_campaign);
});

test("independent destination totals are required for each check and a mismatch cannot change history", async () => {
  const a = list("oak", "pine"), b = list("pine", "elm"), c = list("pine", "elm", "oak");
  for (const destinationCount of [undefined, -1, null, 2.1, 5]) {
    await assert.rejects(AgencyReview.start({ ...options, destinationCount }, a, b), /destination/i);
  }
  const r = await start();
  const before = await pack(r,true);
  for (const value of [undefined, -1, 2, 3.5, "3"]) {
    await assert.rejects(r.append(c,true,value), /destination/i);
    assert.equal(await pack(r,true), before);
  }
  await r.append(c,true,3);
  const report = await reopen(await saved(r,false), [a,b,c],false);
  assert.deepEqual(report.rounds.map(x => x.destinationCount), [2,3]);
});

test("the client's earlier receipt exposes a restarted case even if the two latest lists match", async () => {
  const a = list("oak","pine"), b = list("pine","elm"), c = list("pine","oak");
  const original = await AgencyReview.start(options, a,b);
  const previous = await saved(original, false);
  const restarted = await AgencyReview.start(options, a,c);
  const report = await saved(restarted, false);
  const alone = await reopen(report, [c,a], false);
  assert.equal(alone.rounds[0].missing, 0);
  assert.equal(alone.rounds[0].known, 2);
  await assert.rejects(reopen(report,[a,c],false,previous), /different review/);
});

test("earlier client receipt checks preserve the full prefix, declared evidence and reviewed rounds", async () => {
  const [a,b,c,d] = exampleFiles();
  const r = await AgencyReview.start(exampleConfig,a,b);
  const one = await saved(r,false);
  const branch = await reopen(await saved(r,true),[a,b],true);
  await r.append(c,true,4);
  const two = await saved(r,false);
  await r.append(d,true,5);
  const pending = await saved(r,false);
  r.acknowledge(approved);
  const reviewed = await saved(r,false);
  const files = [d,c,b,a];
  assert.equal((await reopen(reviewed,files,false,two)).priorChecks,2);
  assert.equal((await reopen(reviewed,files,false,pending)).priorChecks,3);
  await assert.rejects(reopen(two,[c,b,a],false,reviewed),/fewer checks/);
  await assert.rejects(reopen(pending,files,false,reviewed),/review statement/);
  await assert.rejects(reopen(reviewed,files,false,await saved(r,true)),/client receipt/);
  await branch.append(d,true,5);
  const divergent = await saved(branch,false);
  await assert.rejects(reopen(divergent,[a,d,b],false,two),/history differs/);
  assert.equal((await reopen(divergent,[b,a,d],false,one)).priorChecks,1);
});

test("a previously documented group cannot vanish from a continuity check", async () => {
  const a=snapshot(base(10)), b=snapshot(base(11));
  const r=await AgencyReview.start(campaign,a,b);
  r.decide("open_reply","Responder","case-9");
  const documented=await saved(r,false);
  r.decide("open_reply","Responder","");
  await assert.rejects(reopen(await saved(r,false),[a,b],false,documented),/documentation/);
});

test("only bounded local bytes cross into the worker and remain replayable after ownership transfer", async () => {
  const {transferInputs} = await import("../src/agency/transfer.js");
  const a=list("oak","pine"), b=list("pine","elm");
  const moved = await transferInputs("start",{source:a,destination:b});
  assert.equal(moved.buffers.length,2);
  const input=structuredClone(moved.input,{transfer:moved.buffers});
  assert.equal(moved.buffers[0].byteLength,0);
  assert(input.source.buffer instanceof ArrayBuffer);
  const r=await AgencyReview.start(options,input.source,input.destination);
  assert.equal(r.latest.missing,1);
  const record=await saved(r,false);
  const files = await transferInputs("verify",{record,exports:[b,a]});
  const sent = structuredClone(files.input,{transfer:files.buffers});
  assert.equal((await reopen(sent.record,sent.exports,false)).status,"hold");
  assert.equal((await a.arrayBuffer()).byteLength,a.size);
});

test("size and count checks run before any oversized selection is read",async()=>{
  const {transferInputs} = await import("../src/agency/transfer.js");
  let reads=0;
  const candidate=size=>({size,name:"synthetic.csv",arrayBuffer:async()=>{reads++;return new ArrayBuffer(1);}});
  const full=candidate(32*1024*1024);
  for (const [action,fields] of [
    ["start",{source:full,destination:candidate(full.size+1)}],
    ["describe",{file:candidate(1024*1024+1)}],
    ["verify",{record:candidate(1),exports:Array(5).fill(full)}],
    ["verify",{record:candidate(1),exports:Array(14).fill(candidate(1))}],
    ["append",{file:candidate(0)}],
  ]) await assert.rejects(transferInputs(action,fields),/MiB|13 original/);
  assert.equal(reads,0);
  await assert.rejects(transferInputs("append",{file:candidate(2)}), /changed/);
  assert.equal(reads,1);
});

test("a first handoff can be recorded without inventing an earlier time", async () => {
  const a = list("oak", "pine"), b = list("pine", "elm"), c = list("pine", "elm", "oak");
  const r = await AgencyReview.start(options, a, b);
  const earlier = await saved(r, false);
  assert.throws(() => r.acknowledge({ ...approved, baseline: null }), /holds/);
  await r.append(c, true, 3);
  for (const fields of [{ baseline: undefined }, { baseline:"" }, { baseline:0 }, { baseline:-1 },
      { minutes:null }, { minutes:0 }, { confirmed:false }, { reviewer:options.owner }]) {
    assert.throws(() => r.acknowledge({ ...approved, baseline:null, ...fields }));
  }
  r.acknowledge({ ...approved, baseline:null, finding:false });
  const receipt = await saved(r, false);
  const checked = await reopen(receipt, [b,c,a], false, earlier);
  assert.equal(checked.status, "reviewed");
  assert.equal(checked.rounds.at(-1).attestation.baseline, null);
  assert.equal(checked.rounds.at(-1).attestation.minutes, 28);
  assert.equal(checked.rounds.at(-1).attestation.finding, false);
  const resumed = await reopen(await saved(r, true), [c,a,b], true);
  assert.equal(await pack(resumed, false), await receipt.text());
});
