import { api } from "./client.js";

export function money(cents) {
  return cents == null ? "—" : (cents / 100).toLocaleString(undefined, { style: "currency", currency: "USD" });
}

export async function exportCampaign(id) {
  if (!id) throw new Error("Select a saved campaign to export.");
  const file = await api.download(`/api/campaigns/${encodeURIComponent(id)}/export`);
  if (!file?.size) throw new Error("The export was empty. Please try again.");
  const url = URL.createObjectURL(file);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `attainly-${id}.json`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  return "Campaign export prepared. Keep this file private because it contains contact details.";
}

export async function checkReplies(id) {
  let response;
  try {
    response = await api.post(`/api/campaigns/${id}/poll-replies`, {});
  } catch (error) {
    if (error.message.includes("detector not configured")) {
      throw new Error("Reply sync is unavailable. Check your Gmail connection or ask your workspace administrator to enable sync.");
    }
    throw error;
  }
  const count = response.replies_recorded ?? 0;
  if (response.token_invalid) throw new Error("Reconnect Gmail to continue checking replies.");
  if (!response.ok || response.errors?.length) {
    throw new Error(`Sync incomplete. ${count} new replies recorded. Check your mailbox connection and retry.`);
  }
  return `Checked ${response.threads_polled ?? 0} threads. ${count} new replies, ${response.bounces_detected ?? 0} bounces.`;
}
