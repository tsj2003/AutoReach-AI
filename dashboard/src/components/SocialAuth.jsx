import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client.js";
import { useAuth } from "../contexts/AuthContext.jsx";

const GSI_SRC = "https://accounts.google.com/gsi/client";

export default function SocialAuth({ onError, target = "/" }) {
  const { googleLogin } = useAuth();
  const nav = useNavigate();
  const btnRef = useRef(null);
  const [config, setConfig] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .get("/api/auth/social-config")
      .then((c) => alive && setConfig(c))
      .catch(() => alive && setConfig({ google_enabled: false }));
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (!config?.google_enabled || !config.google_client_id) return;

    function render() {
      if (!window.google || !btnRef.current) return;
      window.google.accounts.id.initialize({
        client_id: config.google_client_id,
        callback: async (resp) => {
          setBusy(true);
          try {
            await googleLogin(resp.credential);
            nav(target, { replace: true });
          } catch (e) {
            onError?.(e.message || "Google sign-in failed");
          } finally {
            setBusy(false);
          }
        },
      });
      window.google.accounts.id.renderButton(btnRef.current, {
        theme: "outline",
        size: "large",
        width: Math.min(320, btnRef.current.parentElement.clientWidth),
        text: "continue_with",
        shape: "pill",
      });
    }

    if (window.google) {
      render();
      return;
    }
    let script = document.querySelector(`script[src="${GSI_SRC}"]`);
    if (!script) {
      script = document.createElement("script");
      script.src = GSI_SRC;
      script.async = true;
      script.defer = true;
      document.head.appendChild(script);
    }
    const unavailable = () => onError?.("Google sign-in is unavailable. You can continue with email.");
    script.addEventListener("load", render);
    script.addEventListener("error", unavailable);
    return () => {
      script.removeEventListener("load", render);
      script.removeEventListener("error", unavailable);
    };
  }, [config, googleLogin, nav, onError, target]);

  if (!config?.google_enabled) return null;

  return (
    <div className="social-auth">
      <div className="social-divider"><span>or continue with</span></div>
      <div className="social-btns">
        <div ref={btnRef} className={busy ? "social-google busy" : "social-google"} />
      </div>
    </div>
  );
}
