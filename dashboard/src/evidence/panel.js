export const providers = {
  gmail: "Personal Gmail",
  workspace: "Google Workspace",
  outlook: "Personal Outlook",
  microsoft365: "Microsoft 365",
  other: "Other provider",
};
export const folders = {
  inbox: "Main inbox",
  secondary: "Other inbox tab",
  spam: "Spam or junk",
  elsewhere: "Other folder or quarantine",
  missing: "Couldn’t find it",
};
export const shortDate = stamp => new Date(stamp).toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"});

export function bounds(row) {
  if (!row.planned) return "—";
  const min = row.inbox_min * 100 / row.planned;
  const max = row.inbox_max * 100 / row.planned;
  return min === max ? Number(min.toFixed(1)) + "%" : Math.floor(min) + "–" + Math.ceil(max) + "%";
}

export function responseURL(slot, origin) {
  return origin + "/app/observe#" + slot.link;
}

export function panelFile(panel) {
  // No contact information, response links or survey codes in a client report.
  return [["Panel", "Created UTC", "Closes UTC", "Slot", "Provider", "Reported folder", "Reported UTC"],
    ...panel.slots.map(row => [panel.label, panel.created_at, panel.closed_at || panel.expires_at, row.number,
      row.provider, row.folder || "unreported", row.reported_at || ""])].map(row => row.join(",")).join("\r\n") + "\r\n";
}
