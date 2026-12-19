import { api } from "./client.js";

export async function connectGoogle(service, mailboxId, includeCalendar = false) {
  const path = service === "calendar" ? "/api/calendar/connect" : "/api/mailboxes/connect";
  try {
    const result = await api.post(`${path}/start`, {
      ...(mailboxId ? { mailbox_id: mailboxId } : {}),
      ...(service === "calendar" ? {} : { gmail_only: !includeCalendar }),
      redirect_uri: `${window.location.origin}${path}/callback`,
    });
    const target = new URL(result.authorization_url);
    if (target.origin !== "https://accounts.google.com") throw new Error("Invalid connection address.");
    window.location.assign(target.href);
  } catch (e) {
    if (e.status >= 500 || /client[ _-]?(id|secret)|redirect[ _-]?uri|oauth|google-auth/i.test(e.message)) {
      throw new Error("The Google connection is unavailable. Ask your workspace administrator to check the Google integration.");
    }
    if (e instanceof TypeError) throw new Error("Couldn’t open Google. Check your connection and try again.");
    throw e;
  }
}
