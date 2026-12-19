import { createContext, useContext, useEffect, useState } from "react";
import { api, clearTokens, getAccessToken, getRefreshToken, setTokens } from "../api/client.js";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    if (!getAccessToken()) {
      setLoading(false);
      return;
    }
    const request = new AbortController();
    api.get("/api/auth/me", { signal: request.signal })
      .then((me) => { if (!request.signal.aborted) setUser(me); })
      .catch((error) => {
        if (request.signal.aborted) return;
        if (error.status === 401 || error.status === 403) clearTokens();
        else setUnavailable(true);
      })
      .finally(() => { if (!request.signal.aborted) setLoading(false); });
    return () => request.abort();
  }, []);

  async function login(email, password) {
    const data = await api.post("/api/auth/login", { email, password });
    setTokens(data);
    const me = await api.get("/api/auth/me");
    setUser(me);
    return me;
  }

  async function signup(email, password, full_name, company_name) {
    const data = await api.post("/api/auth/signup", {
      email,
      password,
      full_name,
      company_name,
    });
    setTokens(data);
    const me = await api.get("/api/auth/me");
    setUser(me);
    return me;
  }

  async function googleLogin(credential) {
    const data = await api.post("/api/auth/google", { credential });
    setTokens(data);
    const me = await api.get("/api/auth/me");
    setUser(me);
    return me;
  }

  async function refreshUser() {
    // The plan lives in the JWT, so after an upgrade we mint a fresh token
    // (refresh re-reads the tenant's current plan) before reloading the user.
    try {
      const refresh = getRefreshToken();
      if (refresh) {
        const data = await api.post("/api/auth/refresh", { refresh_token: refresh });
        setTokens(data);
      }
    } catch (_) {
      // fall through — we'll still try /me with the existing token
    }
    const me = await api.get("/api/auth/me");
    setUser(me);
    return me;
  }

  function expireSession() {
    clearTokens();
    setUser(null);
    setUnavailable(false);
  }

  function logout() {
    expireSession();
    window.location.href = "/app/login";
  }

  if (unavailable) {
    return (
      <main className="center">
        <section className="card" role="alert">
          <h1>Workspace unavailable</h1>
          <p>We couldn’t confirm your session. Check your connection and try again.</p>
          <div className="actions">
            <button className="btn primary" onClick={() => window.location.reload()}>Retry</button>
            <button className="btn" onClick={logout}>Sign out</button>
          </div>
        </section>
      </main>
    );
  }

  return (
    <AuthContext.Provider value={{ user, loading, login, signup, googleLogin, refreshUser, logout, expireSession }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
