import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const button = (page, name) => page.getByRole("button", { name, exact: true });
const field = (page, name) => page.getByLabel(name, { exact:true });
const select = (page, name, file) => field(page, name).setInputFiles(file);
const csv = (name, text) => ({ name, mimeType:"text/csv", buffer:Buffer.from(text) });
const file = (name, buffer) => ({ name, mimeType:"application/json", buffer });
const errors = new WeakMap();

test.beforeEach(async ({ page, baseURL }) => {
  const { origin, hostname } = new URL(baseURL);
  if (!["127.0.0.1", "localhost"].includes(hostname)) throw Error("Use a fresh local test app.");
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    return url.origin === origin || ["blob:", "file:"].includes(url.protocol) ? route.continue() : route.abort();
  });
  errors.set(page, []);
  page.on("pageerror", (e) => errors.get(page).push(e.message));
});
test.afterEach(async ({page}) => expect(errors.get(page)).toEqual([]));

async function getDownload(page, label) {
  const done = page.waitForEvent("download");
  await button(page, label).click();
  const item = await done;
  return { name:item.suggestedFilename(), bytes:await readFile(await item.path()) };
}
async function checkWidths(page) {
  for (const width of [320, 375, 768, 960, 1440]) {
    await page.setViewportSize({ width, height:860 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
}
async function closeReview(page) {
  await button(page, "Close review").click();
  await button(page, "Clear and close").click();
  await expect(button(page, "New review")).toBeVisible();
}
async function startForm(page, original, dest, n, target=n) {
  await field(page, "Client alias").fill("Project Maple");
  await field(page, "Review owner").fill("Operator A");
  await select(page, "Original export", original);
  await select(page, "Destination export", dest);
  await field(page, "Original opt-outs").fill(String(n));
  await field(page, "Destination opt-outs").fill(String(target));
  await page.getByLabel(/I’m authorized/).check();
}
async function recheck(page, next, count=3) {
  await select(page,"Fresh destination export",next);
  await field(page,"New destination opt-outs").fill(String(count));
  await page.getByLabel(/This is a fresh export/).check();
  await button(page,"Run new check").click();
}

test("the hosted checker links to a self-contained agency review that runs and verifies a sample offline", async ({page,context,browserName}) => {
  const home = await mkdtemp(join(tmpdir(),"agency-saved-"));
  try {
    await page.goto("/app/handoff.html");
    await expect(page.getByRole("link",{name:"Agency pilot"})).toBeVisible();
    await page.getByText("Opt-out lists",{exact:true}).click();
    await expect(page.locator("#guide")).toContainText("Earlier files are excluded");
    await checkWidths(page);
    await page.getByRole("link",{name:"Check multiple exports"}).click();
    await checkWidths(page);
    const pending = page.waitForEvent("download");
    await page.getByRole("link",{name:"Save offline copy"}).click();
    const saved = await pending;
    const local = join(home, saved.suggestedFilename());
    await saved.saveAs(local);
    const bytes = await readFile(local);
    expect(bytes.equals(await readFile("../cockpit/static/dashboard/agency.html"))).toBe(true);
    const calls = [];
    // WebKit also blocks navigation to file: when Playwright emulates offline.
    // Deny every HTTP(S) request and count attempts in all browsers.
    await page.route(/^https?:/i, (route) => route.abort());
    if (browserName !== "webkit") await context.setOffline(true);
    context.on("request", (r) => { if (/^https?:/i.test(r.url())) calls.push(r.method()); });
    await page.goto(pathToFileURL(local).href);
    await expect(page.getByText("Offline copy",{exact:true})).toBeVisible();
    await button(page,"Try a sample handoff").click();
    await expect(page.getByText("oak@example.test",{exact:true})).toBeVisible();
    await button(page,"Test the first repair").click();
    await expect(page.getByText("elm@example.test",{exact:true})).toBeVisible();
    await expect(page.getByText(/1 recovered · 1 lost since last check/)).toBeVisible();
    await button(page,"Client receipt").click();
    const earlier = await getDownload(page,"Download client receipt");
    await button(page,"Review").click();
    const progress = await getDownload(page, "Save progress");
    expect(progress.bytes.toString()).not.toContain("@example.test");
    await checkWidths(page);
    await closeReview(page);
    await button(page, "Resume").click();
    await select(page,"Private progress file",file(progress.name,progress.bytes));
    await button(page,"Resume review").click();
    await expect(page.getByText("elm@example.test",{exact:true})).toBeVisible();
    await button(page,"Check the full repair").click();
    await expect(page.getByRole("heading",{name:"Ready for second review"})).toBeVisible();
    await button(page,"Client receipt").click();
    const report=await getDownload(page,"Download client receipt");
    expect(report.name).toContain("EXAMPLE");
    expect(JSON.parse(report.bytes).data.rounds.map((x)=>x.missing)).toEqual([1,1,0]);
    await closeReview(page);
    await button(page,"Verify receipt").click();
    await select(page, "Client receipt",file(report.name,report.bytes));
    await page.getByText("Compare an earlier receipt (optional)").click();
    await select(page,"Earlier client receipt",file(earlier.name,earlier.bytes));
    await button(page,"Verify file evidence").click();
    await expect(page.getByRole("heading",{name:"File evidence matches"})).toBeVisible();
    await expect(page.getByText(/2 prior checks retained · 1 new export/).first()).toBeVisible();
    await expect(page.getByText("Guided example · No client sign-off").first()).toBeVisible();
    await checkWidths(page);
    await button(page,"Finish").click();
    expect(calls).toEqual([]);
  } finally {
    await context.setOffline(false);
    await rm(home,{recursive:true,force:true});
  }
});

test("an operator preserves all opt-outs, reopens from shuffled files and gives a client a redacted replayable receipt", async ({ page }) => {
  const source = csv("original.csv","Lead Email,Is Unsubscribed,Reply Message\nA@example.test,1,private1\nB@example.test,Yes,private2\n");
  const first = csv("first.csv","email\nb@example.test\nc@example.test\n");
  const second = csv("second.csv","email\nb@example.test\na@example.test\n");
  const third = csv("third.csv","email\nb@example.test\na@example.test\nc@example.test\n");
  await page.goto("/app/agency.html");
  const calls = [];
  page.on("request",(r)=>{ if (/^https?:/i.test(r.url())) calls.push(r.url()); });
  await startForm(page,source,first,3);
  await button(page,"Start review").click();
  await expect(page.getByRole("alert")).toContainText("Source count mismatch");
  await field(page,"Original opt-outs").fill("2");
  await button(page,"Start review").click();
  await expect(page.getByRole("alert")).toContainText("Destination count mismatch");
  await field(page,"Destination opt-outs").fill("2");
  await select(page,"Destination export",first);
  await expect(page.getByLabel(/I’m authorized/)).not.toBeChecked();
  await page.getByLabel(/I’m authorized/).check();
  await button(page,"Start review").click();
  await expect(page.getByText("a@example.test",{exact:true})).toBeVisible();
  await expect(field(page,"Second reviewer")).toHaveCount(0);
  await field(page,"Group owner").fill("Shift B");
  await button(page,"Save owner").click();
  await expect(page.getByText("Assigned to Shift B")).toBeVisible();
  const tasks=await getDownload(page,"Save private tasks");
  expect(JSON.parse(tasks.bytes).tasks[0].owner).toBe("Shift B");
  expect(tasks.bytes.toString()).not.toContain("private1");
  const missing=await getDownload(page,"Save missing opt-outs (1)");
  expect(missing.bytes.toString()).toEqual("suppressed_email\r\na@example.test\r\n");
  const combined=await getDownload(page,"Save combined blocklist");
  expect(combined.bytes.toString()).toEqual("suppressed_email\r\na@example.test\r\nb@example.test\r\nc@example.test\r\n");
  await recheck(page, csv(combined.name,combined.bytes.toString()));
  await expect(page.getByRole("alert")).toContainText("matches a repair file");
  await expect(button(page,"Client receipt")).toBeDisabled();
  await expect(button(page,"Save progress")).toBeDisabled();
  await recheck(page,second);
  await expect(page.getByRole("alert")).toContainText("Destination count mismatch");
  await expect(button(page,"Client receipt")).toBeDisabled();
  await field(page,"New destination opt-outs").fill("2");
  await button(page,"Run new check").click();
  await expect(page.getByText("c@example.test",{exact:true})).toBeVisible();
  await expect(field(page,"Group owner")).toHaveValue("Shift B");
  const saved=await getDownload(page,"Save progress");
  await closeReview(page);
  await expect(page.getByText("c@example.test",{exact:true})).toHaveCount(0);
  await button(page,"Resume").click();
  await select(page,"Private progress file",file(saved.name,saved.bytes));
  await select(page,"All original exports",[third,source,first]);
  await button(page,"Resume review").click();
  await expect(page.getByRole("alert")).toContainText("Missing or changed");
  await select(page,"All original exports",[second,source,first]);
  await button(page,"Resume review").click();
  await expect(page.getByText("c@example.test",{exact:true})).toBeVisible();
  await recheck(page,third);
  await field(page,"Second reviewer").fill("Operator A");
  await field(page,"Review reference").fill("TICKET-17");
  await field(page,"Previous process (min)").fill("70");
  await field(page,"Rehearsal time (min)").fill("28");
  await page.getByRole("combobox").selectOption("yes");
  await page.getByLabel(/A second person/).check();
  await button(page,"Record practice review").click();
  await expect(page.getByRole("alert")).toContainText("different");
  await field(page,"Second reviewer").fill("Morgan");
  await button(page,"Record practice review").click();
  await expect(page.getByText(/60.0% time saved/).first()).toBeVisible();
  const report=await getDownload(page,"Download client receipt");
  expect(report.bytes.toString()).not.toMatch(/@|TICKET-|Project Maple|Operator A|Shift B|Morgan|private1|original.csv/);
  const data=JSON.parse(report.bytes).data;
  expect(data.status).toBe("reviewed");
  expect(data.training).toBe(true);
  expect(data.rounds.map((r)=>r.known)).toEqual([3,3,3]);
  await page.emulateMedia({media:"print"});
  expect(await page.locator("body").innerText()).not.toMatch(/@|Project Maple|Operator A|Shift B|TICKET-|Morgan/);
  await page.emulateMedia({media:"screen"});
  await checkWidths(page);
  await closeReview(page);
  await button(page,"Verify receipt").click();
  await select(page,"Client receipt",file(report.name,report.bytes));
  await select(page,"All original exports",[source,third,first,second]);
  await button(page,"Verify file evidence").click();
  await expect(page.getByRole("heading",{name:"File evidence matches"})).toBeVisible();
  expect(await page.evaluate(()=>[localStorage.length,sessionStorage.length])).toEqual([0,0]);
  expect(calls).toEqual([]);
});

test("two actual FastAPI campaign downloads can be reviewed without mailbox permissions", async ({page})=>{
  await page.goto("/app/signup");
  await field(page,"Work email").fill("review-"+randomUUID().slice(0,8)+"@example.test");
  await field(page,"Password").fill(randomUUID());
  await button(page,"Start 7-day Pro trial").click();
  await field(page,"Campaign name").fill("Planning notes");
  await field(page,"Who is this for?").fill("Workshop participants");
  await field(page,"What do you offer?").fill("Examples requested during the workshop.");
  await page.getByLabel("Monthly budget").fill("35");
  await button(page,"Draft from offer").click();
  await button(page,"Save & add contacts").click();
  const rows=Array.from({length:1000},(_,i)=>"example"+i+"@example.test");
  await page.getByLabel("Contact list").setInputFiles(csv("invited.csv","email\n"+rows.join("\n")+"\n"));
  await expect(page.getByText(/Loaded 1000,/)).toBeVisible({timeout:20000});
  await page.getByRole("link",{name:"Review campaign"}).click();
  await expect(page.getByText("Paused",{exact:true})).toBeVisible();
  const a=await getDownload(page,"Export campaign");
  await page.reload();
  const b=await getDownload(page,"Export campaign");
  await page.getByRole("link",{name:"Compare exports and opt-outs"}).click();
  await page.getByRole("link",{name:"Agency pilot"}).click();
  await page.getByLabel("Campaign history").check();
  await startForm(page,file(a.name,a.bytes),file(b.name,b.bytes),0);
  await field(page,"Original contacts").fill("1000");
  await button(page,"Start review").click();
  await expect(page.getByRole("heading",{name:"Ready for second review"})).toBeVisible();
  await button(page,"Client receipt").click();
  const summary=JSON.parse((await getDownload(page,"Download client receipt")).bytes).data;
  expect(summary.source.counts.contacts).toBe(1000);
  expect(summary.rounds[0].file.counts.contacts).toBe(1000);
  expect(summary.rounds[0].file.counts.jobs).toBe(0);
  expect(summary.status).toBe("awaiting_review");
  expect(summary.rounds[0].counts).toEqual({});
});

test("an explicitly unmeasured baseline stays unknown on receipt, replay and print", async ({page})=>{
  const a=csv("first.csv","email\na@example.test\nb@example.test\n");
  const b=csv("other.csv","email\nb@example.test\na@example.test\n");
  await page.goto("/app/agency.html");
  await startForm(page,a,b,2);
  await button(page,"Start review").click();
  const baseline=field(page,"Previous process (min)");
  const choice=page.getByLabel(/No comparable baseline/);
  await expect(baseline).toHaveAttribute("required","");
  await baseline.fill("100");
  await choice.check();
  await expect(baseline).toBeDisabled();
  await expect(baseline).toHaveValue("");
  await choice.uncheck();
  await expect(baseline).toBeEnabled();
  await expect(baseline).toHaveValue("");
  await expect(baseline).toHaveAttribute("required","");
  await choice.check();
  await checkWidths(page);
  await field(page,"Second reviewer").fill("Reviewer B");
  await field(page,"Review reference").fill("CASE-30");
  await field(page,"Rehearsal time (min)").fill("19");
  await page.getByRole("combobox").selectOption("no");
  await page.getByLabel(/A second person/).check();
  await button(page,"Record practice review").click();
  await expect(page.getByText(/Time savings unknown/).first()).toBeVisible();
  const report=await getDownload(page,"Download client receipt");
  const note=JSON.parse(report.bytes).data.rounds.at(-1).attestation;
  expect(note.baseline).toBeNull();
  expect(note.minutes).toBe(19);
  expect(note.finding).toBe(false);
  await closeReview(page);
  await button(page,"Verify receipt").click();
  await select(page,"Client receipt",file(report.name,report.bytes));
  await select(page,"All original exports",[b,a]);
  await button(page,"Verify file evidence").click();
  await expect(page.getByText(/Time savings unknown/).first()).toBeVisible();
  await page.emulateMedia({media:"print"});
  const copy=await page.locator("body").innerText();
  expect(copy).toContain("No baseline measured");
  expect(copy).not.toMatch(/NaN|Infinity|% time saved|CASE-30|Reviewer B|@/);
});
