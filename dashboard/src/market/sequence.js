import { day, preview } from "./data.js";

export const followupOptions = [
  {
    wait_days: 3, subject: "A practical example for {company}",
    message: "Hi {first_name},\n\nWould an example tailored to {company} help you decide whether this is worth exploring?\n\nA quick no is fine, and I’ll leave it there.",
  },
  {
    wait_days: 5, subject: "Closing the loop with {company}",
    message: "Hi {first_name},\n\nI’ll leave this here. If the timing changes, you can reply to this note whenever it suits you.\n\nThanks for your time.",
  },
];

export function openingFor(item, now) {
  const { row, segment } = item;
  // No invented familiarity, job details, inferred need or customer data.
  let line = "";
  if (row.source === "cordis") line = "The CORDIS entry for " + row.title + " lists " + row.name + " as a participant.";
  if (row.source === "technology" && row.topics.includes(segment)) {
    line = "I found " + row.name + " through Wikidata’s " + segment + " listings.";
  }
  if (row.source === "hiring" && row.expires * 1000 > now) {
    line = "I came across " + row.name + " on Himalayas and wanted to ask about your hiring plans.";
  }
  if (row.source === "csv" && row.topics.includes(segment)) {
    line = "Is " + segment + " still an area of focus for " + row.name + "?";
  }
  return line.length <= 180 && !/[@{}<>\x00-\x1f]/.test(line) ? line : "";
}

export function sequenceReview(draft, list, now) {
  const steps = [draft, ...(draft.followups || [])];
  const issues = new Set();
  const errors = new Set();
  let elapsed = 0;
  const schedule = steps.map((step, index) => {
    if (index) {
      const wait = Number(step.wait_days);
      if (!Number.isInteger(wait) || wait < 1 || wait > 90) errors.add("Choose a delay of 1–90 whole days.");
      elapsed += wait;
    }
    if (!step.subject.trim() || !step.message.trim()) errors.add("Every email needs a subject and message.");
    const spare = (step.subject + "\n" + step.message).replace(/\{(first_name|company|offer|icp_fact)\}/g, "");
    if (/[{}<>]/.test(spare)) errors.add("Use only the four listed fields and remove angle brackets.");
    if (step.subject.includes("{offer}") && /[\n\r]/.test(draft.offer)) errors.add("Keep the offer on one line for the subject.");
    for (const item of list) {
      const title = preview(step.subject, item, draft.offer).trim();
      const content = preview(step.message, item, draft.offer).trim();
      if (!title || !content) errors.add("A field leaves an empty subject or message at " + item.row.name + ".");
      if (title.length > 90) issues.add("A subject runs over 90 characters after personalization.");
      if (content.split(/\s+/).length > 130) issues.add("A draft exceeds 130 words. Consider trimming it.");
      if ((content.match(/\?/g) || []).length > 1) issues.add("A draft asks several questions. Choose a single next step.");
    }
    return elapsed;
  });
  if (steps.length > 3) errors.add("Use at most two follow-ups.");
  if (steps.some((step) => step.message.includes("{icp_fact}"))) {
    const blank = list.filter((item) => !item.opening.trim()).length;
    if (blank) issues.add("No opening line for " + blank + " of " + list.length + " companies. Check their previews.");
  }
  if (list.some(({ row }) => row.source === "hiring" && row.expires * 1000 <= now)) {
    issues.add("A listing has expired. Review the opening and any claims about hiring.");
  }
  if (list.some(({ row }) => row.source === "csv" && row.date && row.date > day(now))) {
    issues.add("Your file includes a future signal. Check the timing before making a claim.");
  }
  return { schedule, issues: [...issues], errors: [...errors] };
}
