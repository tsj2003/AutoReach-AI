import { useState } from "react";
import useResource from "../api/useResource.js";
import { api } from "../api/client.js";
import { useAuth } from "../contexts/AuthContext.jsx";
const RZP_SRC = "https://checkout.razorpay.com/v1/checkout.js";

function loadRazorpay() {
  return new Promise((resolve) => {
    if (window.Razorpay) return resolve(true);
    const s = document.createElement("script");
    s.src = RZP_SRC;
    s.onload = () => resolve(true);
    s.onerror = () => resolve(false);
    document.body.appendChild(s);
  });
}

function fmtAmount(amount, currency) {
  const major = (amount || 0) / 100;
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(major);
  } catch (_) {
    return `${currency} ${major.toLocaleString()}`;
  }
}

export default function Billing() {
  const { user, refreshUser } = useAuth();
  const config = useResource("/api/billing/config");
  const plans = useResource("/api/billing/plans");
  const usage = useResource("/api/billing/usage");
  const limits = useResource("/api/billing/plan");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  async function buy(planId) {
    setErr("");
    setMsg("");
    setBusy(planId);
    try {
      const ok = await loadRazorpay();
      if (!ok) throw new Error("Could not load the payment library. Check your connection.");

      const order = await api.post("/api/billing/order", { plan: planId });

      await new Promise((resolve, reject) => {
        const rzp = new window.Razorpay({
          key: order.key_id,
          amount: order.amount,
          currency: order.currency,
          name: "Attainly",
          description: `${order.plan_name} plan`,
          order_id: order.order_id,
          prefill: { email: user?.email || "" },
          theme: { color: "#D86B23" },
          handler: async (resp) => {
            try {
              const result = await api.post("/api/billing/verify", {
                razorpay_order_id: resp.razorpay_order_id,
                razorpay_payment_id: resp.razorpay_payment_id,
                razorpay_signature: resp.razorpay_signature,
              });
              if (!result.ok || result.plan !== planId) throw new Error("Plan change was not confirmed. Check billing before trying again.");
              setMsg(`Your ${order.plan_name} plan was verified.`);
              plans.refresh();
              usage.refresh();
              limits.refresh();
              await refreshUser();
              resolve();
            } catch (e) {
              reject(e);
            }
          },
          modal: { ondismiss: () => reject(new Error("Payment cancelled")) },
        });
        rzp.on("payment.failed", (r) =>
          reject(new Error(r?.error?.description || "Payment failed"))
        );
        rzp.open();
      });
    } catch (e) {
      if (e.message !== "Payment cancelled") setErr(e.message);
    } finally {
      setBusy("");
    }
  }

  const stats = usage.data?.usage;
  const caps = limits.data?.limits;
  const active = usage.data?.plan || user?.plan;
  const purchasable = plans.data?.plans ?? [];

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Plan & usage</h1>
          <p className="muted">Current plan · {active}{user?.trial_active && " trial"}</p>
        </div>
      </div>
      {msg && <p className="notice" role="status">{msg}</p>}
      {err && <p className="error" role="alert">{err}</p>}
      {[["checkout", config], ["plans", plans], ["usage", usage], ["limits", limits]].map(([label, resource]) => resource.error && (
        <p key={label} className="error" role="alert">Couldn’t load {label}. {resource.error} <button className="btn" onClick={resource.refresh}>Retry</button></p>
      ))}
      {usage.loading && <p role="status">Loading usage…</p>}
      {stats && (
        <>
          <div className="stat-grid">
            <div className="stat-card"><div className="stat-label">Campaigns used</div>
              <div className="stat-value">{stats.campaigns} / {stats.campaigns_limit}</div></div>
            <div className="stat-card"><div className="stat-label">Contacts used</div>
              <div className="stat-value">{stats.leads_total.toLocaleString()} / {stats.leads_limit.toLocaleString()}</div></div>
            {caps && <div className="stat-card"><div className="stat-label">Mailbox limit</div>
              <div className="stat-value">{caps.max_mailboxes}</div></div>}
            {caps && <div className="stat-card"><div className="stat-label">Daily email limit</div>
              <div className="stat-value">{caps.max_emails_per_day}</div></div>}
          </div>
          <p className="muted small">Cancelling a campaign frees its campaign slot. The retained contacts still count toward your contact limit.</p>
          {stats.campaigns >= stats.campaigns_limit && <p className="notice">You’re at the campaign limit for this plan. Cancel an unused campaign to free a slot.</p>}
        </>
      )}
      {config.data?.enabled === false && <p className="notice">Online checkout is unavailable for this workspace.</p>}
      {config.data?.enabled && plans.data && (
        <section>
          <h2>Buy a plan</h2>
          <p>Checkout creates one Razorpay order for the amount shown. Purchasing ends your trial.</p>
          <div className="plan-grid">
            {purchasable.map((plan) => {
              const current = !user.trial_active && active === plan.id;
              return (
                <div key={plan.id} className={`plan-card ${current ? "current" : ""}`}>
                  <div className="plan-name">{plan.name}</div>
                  <div className="plan-price">{fmtAmount(plan.amount, plans.data.currency)}</div>
                  <div className="plan-blurb">{plan.blurb}</div>
                  <button className="btn primary plan-btn" disabled={current || Boolean(busy) || usage.loading || Boolean(usage.error)}
                    onClick={() => buy(plan.id)}>
                    {current ? "Current plan" : busy === plan.id ? "Opening…" : `Buy ${plan.name}`}
                  </button>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
