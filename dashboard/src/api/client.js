// Minimal fetch wrapper with JWT injection + auto-refresh on 401.

const ACCESS_KEY = "autoreach_access_token";
const REFRESH_KEY = "autoreach_refresh_token";

export function getAccessToken() {
  return localStorage.getItem(ACCESS_KEY);
}
export function getRefreshToken() {
  return localStorage.getItem(REFRESH_KEY);
}
export function setTokens({ access_token, refresh_token }) {
  if (access_token) localStorage.setItem(ACCESS_KEY, access_token);
  if (refresh_token) localStorage.setItem(REFRESH_KEY, refresh_token);
}
export function clearTokens() {
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
}

export function getTenantId() {
  const token = getAccessToken();
  if (!token) return "";
  try {
    const [, payload] = token.split(".");
    const normalized = payload.replace(/-/g, "+").replace(/_/g, "/");
    const padded = normalized.padEnd(normalized.length + ((4 - (normalized.length % 4)) % 4), "=");
    const decoded = JSON.parse(window.atob(padded));
    return decoded.tenant_id || "";
  } catch (_) {
    return "";
  }
}

async function refreshAccessToken() {
  const refresh = getRefreshToken();
  if (!refresh) return false;
  const res = await fetch("/api/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refresh }),
  });
  if (res.status === 401 || res.status === 403) return false;
  if (!res.ok) throw new Error("Couldn’t refresh your session. Please try again.");
  const data = await res.json();
  setTokens(data);
  return true;
}

// Several workspace panels may ask for a fresh access token simultaneously.
let refreshing;

function errorDetail(body, fallback) {
  const detail = body?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((e) => e.msg).filter(Boolean).join(". ") || fallback;
  if (Array.isArray(detail?.items)) {
    return detail.items.filter((item) => !item.passed).map((item) => item.detail).join(" ") || fallback;
  }
  return detail?.message || body?.message || fallback;
}

export async function apiFetch(path, options = {}, retry = true) {
  const { asFile, ...requestOptions } = options;
  const headers = { ...(options.headers || {}) };
  if (!(options.body instanceof FormData)) {
    headers["Content-Type"] = headers["Content-Type"] || "application/json";
  }
  const token = getAccessToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(path, { ...requestOptions, headers });

  if (res.status === 401 && retry && token && !path.startsWith("/api/auth/refresh")) {
    if (getAccessToken() !== token && getAccessToken()) return apiFetch(path, options, false);
    refreshing ??= refreshAccessToken().finally(() => { refreshing = null; });
    const refreshed = await refreshing;
    if (refreshed) return apiFetch(path, options, false);
    clearTokens();
    // Keep a public form open if the initial workspace check finishes while
    // someone is typing. Navigating back to the same page discards their work.
    if (!/^\/app\/(login|signup|landing|companies)\/?$/.test(window.location.pathname)) {
      window.location.replace("/app/login");
    }
    const expired = new Error("Session expired");
    expired.status = 401;
    throw expired;
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      detail = errorDetail(body, detail);
    } catch (_) {}
    const error = new Error(detail);
    error.status = res.status;
    throw error;
  }

  if (asFile) {
    if (!res.headers.get("content-type")?.includes("application/json")) {
      throw new Error("No campaign file was returned. Try the export again.");
    }
    return res.blob();
  }
  if (res.status === 204) return null;
  return res.json();
}

// Convenience helpers
export const api = {
  get: (p, options = {}) => apiFetch(p, options),
  post: (p, body) => apiFetch(p, { method: "POST", body: JSON.stringify(body) }),
  patch: (p, body) => apiFetch(p, { method: "PATCH", body: JSON.stringify(body) }),
  download: (p) => apiFetch(p, { asFile: true }),
  del: (p) => apiFetch(p, { method: "DELETE" }),
  upload: (p, formData) => apiFetch(p, { method: "POST", body: formData }),
};
