import test from "node:test";
import assert from "node:assert/strict";
import { bounds, panelFile, responseURL } from "../src/evidence/panel.js";

test("unanswered observations widen the range and retain each precommitted slot", () => {
  assert.equal(bounds({planned: 0}), "—");
  assert.equal(bounds({planned: 3, inbox_min: 0, inbox_max: 3}), "0–100%");
  assert.equal(bounds({planned: 3, inbox_min: 1, inbox_max: 2}), "33–67%");
  assert.equal(bounds({planned: 3, inbox_min: 2, inbox_max: 2}), "66.7%");
  assert.equal(bounds({planned: 2, inbox_min: 2, inbox_max: 2}), "100%");
  assert.equal(bounds({planned: 2, inbox_min: 0, inbox_max: 0}), "0%");
});

test("response URL carries only a fragment, CSV contains fixed fields including missing observations", () => {
  const panel = {label:"team-1", created_at:"2026-12-19T20:00:00+00:00", expires_at:"2026-12-26T20:00:00+00:00",
    slots:[
      {number:1, provider:"gmail", folder:"missing", reported_at:"2026-12-20T11:00:00+00:00"},
      {number:2, provider:"outlook", link:"f".repeat(32), email:"guest@example.test"},
    ]};
  const url = new URL(responseURL(panel.slots[1],"https://example.test"));
  assert.equal(url.pathname, "/app/observe");
  assert.equal(url.search, "");
  assert.equal(url.hash, "#" + panel.slots[1].link);
  assert.equal(panelFile(panel), [
    "Panel,Created UTC,Closes UTC,Slot,Provider,Reported folder,Reported UTC",
    "team-1,2026-12-19T20:00:00+00:00,2026-12-26T20:00:00+00:00,1,gmail,missing,2026-12-20T11:00:00+00:00",
    "team-1,2026-12-19T20:00:00+00:00,2026-12-26T20:00:00+00:00,2,outlook,unreported,",
    "",
  ].join("\r\n"));
  panel.closed_at = "2026-12-20T12:00:00+00:00";
  assert.ok(!panelFile(panel).includes(panel.expires_at));
});
