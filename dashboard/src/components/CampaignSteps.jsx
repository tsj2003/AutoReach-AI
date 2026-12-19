import { Link } from "react-router-dom";

export default function CampaignSteps({ current, id }) {
  const steps = [
    { title: "Message", to: id ? `/campaigns/${id}/edit` : "/explore" },
    { title: "Contacts", to: `/campaigns/${id}/contacts?setup=1` },
    { title: "Review", to: `/campaigns/${id}?setup=1` },
  ];
  return (
    <nav className="campaign-steps" aria-label="Campaign setup">
      {steps.map(({ title, to }, index) => {
        const number = index + 1;
        const content = <><span aria-hidden="true">0{number}</span>{title}</>;
        return number < current ? (
          <Link to={to} key={title}>{content}</Link>
        ) : (
          <span key={title} aria-current={number === current ? "step" : undefined}>{content}</span>
        );
      })}
    </nav>
  );
}
