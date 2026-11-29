// Honest stand-in for the old looping inbox animation.
// That animation named fake senders and fake replies. This component does not.
export default function InboxDemo() {
  return (
    <div className="lp-demo">
      <div className="lp-demo-bar">
        <span className="lp-dot lp-dot-r" /><span className="lp-dot lp-dot-y" /><span className="lp-dot lp-dot-g" />
        <span className="lp-demo-title">Inbox</span>
      </div>
      <div className="lp-demo-body">
        <div className="lp-demo-from">No sample threads</div>
        <div className="lp-demo-text">
          Replies appear after someone writes back to an email you approved. This preview does not list people or companies.
        </div>
      </div>
    </div>
  );
}
