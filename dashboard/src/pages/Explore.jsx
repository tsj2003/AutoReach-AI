import { Link, useParams, useSearchParams } from "react-router-dom";
import CampaignSteps from "../components/CampaignSteps.jsx";
import OnboardingWizard from "../components/OnboardingWizard.jsx";
import useResource from "../api/useResource.js";

export default function Explore() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const campaign = useResource(id ? `/api/campaigns/${id}` : null);
  const { data } = useResource(!id ? "/api/billing/usage" : null);
  const atLimit = data?.usage && data.usage.campaigns >= data.usage.campaigns_limit;
  const editing = Boolean(id);

  return (
    <div className="campaign-setup">
      <CampaignSteps current={1} id={id} />
      <div className="page-head">
        <div>
          <h1>{editing ? "Edit campaign" : "New campaign"}</h1>
          <p className="muted">{editing
            ? "Changes apply to future drafts. Review any existing drafts separately."
            : "Start with your message. You’ll add contacts next and review every send."}</p>
        </div>
        <Link className="btn" to={editing ? `/campaigns/${id}` : "/campaigns"}>Cancel</Link>
      </div>
      {campaign.error ? (
        <div role="alert" className="error">
          {campaign.error} <button className="btn" onClick={campaign.refresh}>Retry</button>
        </div>
      ) : campaign.loading ? (
        <p role="status">Loading campaign…</p>
      ) : atLimit ? (
        <p className="notice">Your {data.plan} plan allows {data.usage.campaigns_limit} campaigns.
          {" "}<Link to="/campaigns">Cancel a campaign</Link> or <Link to="/billing">view your plan</Link> to make room.</p>
      ) : campaign.data?.status === "cancelled" ? (
        <p className="notice">This campaign was cancelled. Its history is still available.</p>
      ) : (
        <OnboardingWizard campaign={campaign.data} website={params.get("website") || ""} />
      )}
    </div>
  );
}
