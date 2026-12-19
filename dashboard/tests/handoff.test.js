import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { inspectFiles, suppressionCSV } from "../src/handoff/check.js";

const stamp = "2026-12-16T10:00:00.000000+00:00";
const before = {
  campaign: [{ id: "C", customer_name: "Café", exported_at: stamp }],
  contacts: [
    { id: "p1", email: "one@example.test", status: "unsubscribed" },
    { id: "p2", email: "two@example.test", status: "replied" },
    { id: "p3", email: "three@example.test", status: "delivery_review" },
  ],
  suppressions: [{ prospect_id: "p1", email: "one@example.test" }],
  jobs: [{ id: "j", prospect_id: "p2", state: "succeeded", provider_outcome: "accepted" }],
  events: [{ id: "e", kind: "email.sent", prospect_id: "p2", job_id: "j" }],
  replies: [
    { id: "r", prospect_id: "p1", status: "pending" },
    { id: "s", prospect_id: "p2", status: "pending" },
  ],
  meetings: [{ id: "m", prospect_id: "p2", status: "booked", scheduled_for: stamp }],
};

function asFile(data, name = "export.json") {
  return new File([typeof data === "string" ? data : JSON.stringify(data)], name);
}

function seal(sections) {
  const manifest = {};
  for (const [name, rows] of Object.entries(sections)) {
    const digest = createHash("sha256");
    for (const r of rows) digest.update(JSON.stringify(r, Object.keys(r).sort()) + "\n");
    manifest[name] = { rows: rows.length, sha256: digest.digest("hex") };
  }
  return { format: "attainly.campaign.v1", ...sections, manifest };
}

const inspect = (a, b) => inspectFiles("campaign", asFile(seal(a)), b && asFile(seal(b)));
const csv = (s) => asFile(s, "stops.csv");
const checkLists = (a, b) => inspectFiles("lists", csv(a), csv(b));
const byKind = (report, kind) => report.actions.filter((a) => a.kind === kind);

test("one file checks all rows, flags holds and never assigns an opted-out reply for follow-up", async () => {
  const r = await inspect(before);
  assert.equal(r.files[0].counts.contacts, 3);
  assert.match(r.files[0].sha256, /^[a-f0-9]{64}$/);
  assert.equal(r.actions.length, 2);
  assert.equal(byKind(r, "open_reply")[0].ref, "s");
  assert.equal(byKind(r, "delivery_review")[0].ref, "p3");
  assert.equal(r.knownStops, 1);
  assert.equal(r.files[0].counts.suppressions, 1);
});

test("a valid later download can still be missing history, even with the same number of rows", async () => {
  const b = structuredClone(before);
  b.campaign[0].exported_at = "2026-12-17T10:00:00Z";
  b.suppressions[0] = { prospect_id: "p2", email: "two@example.test" };
  b.contacts[0].status = "new";
  b.contacts[1].status = "unsubscribed";
  b.replies[1].id = "replacement";
  b.jobs[0].provider_outcome = "unknown";
  b.events[0].id = "later";
  b.meetings[0].id = "different";
  const r = await inspect(before, b);
  assert.deepEqual(r.missingStops, ["one@example.test"]);
  for (const kind of ["missing_stop", "missing_reply", "delivery_unknown", "missing_event", "missing_meeting"])
    assert.equal(byKind(r, kind).length, 1, kind);
  assert.equal(byKind(r, "open_reply").length, 0);
  assert.equal(r.knownStops, 2);
});

test("mismatched campaign, impossible sequence, missing manifest and edits fail before comparison", async () => {
  const b = structuredClone(before);
  b.campaign[0].id = "other";
  await assert.rejects(inspect(before, b), /same campaign/);
  b.campaign[0].id = "C";
  b.campaign[0].exported_at = "2026-12-14T07:01:00Z";
  await assert.rejects(inspect(before, b), /earlier/);
  const data = seal(before);
  delete data.manifest.jobs;
  await assert.rejects(inspectFiles("campaign", asFile(data)), /manifest/);
  const tamper = seal(structuredClone(before));
  tamper.replies.pop();
  await assert.rejects(inspectFiles("campaign", asFile(tamper)), /replies/);
  await assert.rejects(inspectFiles("campaign", asFile("{")), /JSON/);
});

test("duplicate keys, mismatched opt-outs, unmatched contacts and missing stop rows never pass", async () => {
  await assert.rejects(inspect({ ...before, jobs: [...before.jobs, ...before.jobs] }), /duplicate/i);
  await assert.rejects(inspect({ ...before, suppressions: [{ prospect_id: "p1", email: "two@example.test" }] }), /match/);
  await assert.rejects(inspect({ ...before, contacts: before.contacts.slice(0, 1) }), /contact/);
  await assert.rejects(inspect({ ...before, suppressions: [] }), /suppression/);
});

test("changed contact, final meeting status and missing accepted records stay visible", async () => {
  const b = structuredClone(before);
  b.contacts[1].email = "corrected@example.test";
  b.jobs = [];
  b.meetings[0].status = "cancelled";
  const r = await inspect(before, b);
  for (const kind of ["changed_address", "missing_job", "changed_meeting"])
    assert.equal(byKind(r, kind).length, 1);
  assert.equal(byKind(r, "open_reply").length, 0);
});

test("equivalent addresses compare across opt-out sources without collapsing plus aliases", async () => {
  const r = await checkLists('\uFEFF"Email Address"\r\n"Lee+test@EXAMPLE.test"\r\nlee+test@example.test\r\nlee@example.test\r\n',
    'email\nLee@example.test\n');
  assert.deepEqual(r.missingStops, ["lee+test@example.test"]);
  assert.equal(r.files[0].duplicates, 1);
  assert.equal(r.knownStops, 2);
  assert.equal(suppressionCSV(r.missingStops), "suppressed_email\r\nlee+test@example.test\r\n");
  const after = await inspectFiles("lists", csv("email\nlee+test@example.test"), csv(suppressionCSV(r.missingStops)));
  assert.equal(after.missingStops.length, 0);
});

test("address-only comparison also accepts a real campaign-shaped source", async () => {
  const result = await inspectFiles("lists", asFile(seal(before)), csv("email\nother@example.test"));
  assert.equal(result.knownStops, 2);
  assert.deepEqual(result.missingStops, ["one@example.test"]);
  assert.equal(result.actions.length, 1);
});

test("no silent omission of malformed, ambiguous or unsupported list rows", async () => {
  for (const bad of ["email,name\nlee@example.test,Lee", "email\n@domain.test", "email\n=1+1@example.test",
    "email\n*.example.test", "name\nlee@example.test", "email\nlee@example.test\nnot-an-address",
    "email\n\u0000a@example.test", "email\n\"noend@example.test", "email\nbad..dots@example.test"]) {
    await assert.rejects(checkLists(bad, "email\nb@example.test"));
  }
  await assert.rejects(checkLists("email\n", "email\nb@example.test"), /empty/);
  assert.throws(() => suppressionCSV(["+bad@example.test"]), /address/);
  await assert.rejects(inspectFiles("lists", csv("email\na@example.test")), /both/);
});

test("identical snapshots never imply independent verification", async () => {
  const r = await inspect(before, before);
  assert.equal(r.sameFile, true);
  assert.equal(r.missingStops.length, 0);
  assert.equal(byKind(r, "open_reply").length, 1);
});

test("Smartlead Inbox columns handle quoted bodies and flags without copying conversation content", async () => {
  const smart = 'Lead Name,Lead Email,Reply Message,Is Unsubscribed\r\n"Lee, Jo",jo@example.test,"My private\r\nreply ""STOP""",true\r\n'
    + 'Bert,b@example.test,"Thank you",No\r\nLea,l@example.test,"",1\r\nLee,jo@example.test,"",0\r\n';
  const result = await checkLists(smart, 'email\nl@example.test\n');
  assert.deepEqual(result.missingStops, ["jo@example.test"]);
  assert.equal(result.files[0].counts.rows, 4);
  assert.equal(JSON.stringify(result).includes("private"), false);
  assert.equal(JSON.stringify(result).includes("b@example.test"), false);
  await assert.rejects(checkLists(smart.replace(",true", ",?"), 'email\nb@example.test'), /flag/);
});

test("lemlist email variables compare, mixed domain rules stop for review", async () => {
  const fields = '_id,value,source,createdAt\nA,j@example.test,user,2026-01-01\n';
  assert.equal((await checkLists(fields, 'email\nj@example.test')).missingStops.length, 0);
  await assert.rejects(checkLists(fields + 'B,@hold.test,api,2026-01-01', 'email\nj@example.test'), /non-email/);
});

test("the checker refuses invalid encoding and large files before any comparison", async () => {
  await assert.rejects(inspectFiles("campaign", new File([Uint8Array.from([255, 250])], "bad.json")), /UTF-8/);
  await assert.rejects(inspectFiles("campaign", { size: 32 * 1024 * 1024 + 1 }), /32 MiB/);
});
