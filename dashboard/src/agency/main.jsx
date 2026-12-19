import { createRoot } from "react-dom/client";
import { useState, useRef, useCallback, useEffect, useMemo } from "react";
import Start from "./Start.jsx";
import Workspace from "./Workspace.jsx";
import { Report } from "./Report.jsx";
import { Logo, Icon, download } from "./ui.jsx";
import { receipt } from "./receipts.js";
import { transferInputs } from "./transfer.js";

const hosted = ["https:", "http:"].includes(window.location.protocol);
function workerSession() {
  if (!globalThis.crypto?.subtle || !crypto.randomUUID || !window.Worker) {
    throw Error("Open the saved file in a current browser that supports offline checks.");
  }
  const url = URL.createObjectURL(new Blob([document.getElementById("processor").textContent], { type:"text/javascript" }));
  const worker = new Worker(url);
  const awaiting = new Map();
  let seq = 0, unavailable = false;
  function stop() {
    worker.terminate();
    URL.revokeObjectURL(url);
    unavailable = true;
    for (const { reject } of awaiting.values()) reject(new Error("The local review stopped. Start again from your saved progress and source files."));
    awaiting.clear();
  }
  worker.onmessage = ({ data }) => {
    const pair = awaiting.get(data.seq);
    if (!pair) return;
    awaiting.delete(data.seq);
    if (data.error) pair.reject(new Error(data.error));
    else pair.resolve(data.result);
  };
  worker.onerror = stop;
  return {
    async send(action, fields) {
      const { input, buffers } = await transferInputs(action, fields);
      return new Promise((resolve, reject) => {
        if (unavailable) return reject(new Error("The comparison worker stopped. Reopen the page to recover from saved progress."));
        awaiting.set(++seq, { resolve, reject });
        try { worker.postMessage({ seq, action, input }, buffers); }
        catch (error) { awaiting.delete(seq); reject(error); }
      });
    },
    stop,
  };
}

function App() {
  const session = useRef();
  const closeDialog = useRef();
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [review, setReview] = useState(null);
  const [checked, setChecked] = useState(null);
  const [tab, setTab] = useState("work");
  const [pending, setPending] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [iteration, setIteration] = useState(0);
  const id = review?.id;
  const round = review?.rounds.length;
  const view = useMemo(() => review && { ...review, latest: review.rounds.at(-1) }, [review]);
  const report = useMemo(() => view ? receipt(view) : checked, [view, checked]);

  function clearError() { setError(""); setNotice(""); }
  function close() {
    session.current?.stop();
    session.current = null;
    setReview(null);
    setChecked(null);
    setDirty(false);
    setPending(null);
    setIteration((i) => i + 1);
    setTab("work");
    clearError();
    closeDialog.current?.close();
  }
  useEffect(() => {
    const hide = () => {
      session.current?.stop();
      session.current = null;
    };
    const back = (event) => { if (event.persisted) window.location.reload(); };
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", back);
    return () => {
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", back);
      hide();
    };
  }, []);
  useEffect(() => {
    if (!dirty || review?.sample) return;
    const confirmLeave = (event) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", confirmLeave);
    return () => window.removeEventListener("beforeunload", confirmLeave);
  }, [dirty, review?.sample]);
  useEffect(() => {
    window.scrollTo(0,0);
    document.querySelector("main h1")?.focus({ preventScroll: true });
  }, [id, round, checked, iteration]);
  useEffect(() => {
    if (error) document.querySelector("[role=alert]")?.scrollIntoView({ block:"nearest" });
  }, [error]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 4600);
    return () => clearTimeout(timer);
  }, [notice]);

  const query = useCallback(async (filter) => {
    try { return await session.current?.send("page", { ...filter, id, round }); }
    catch (err) { if (session.current) setError(err.message); return null; }
  }, [id, round]);

  async function run(action, input={}) {
    if (inFlight.current || (pending && action !== "append")) return;
    inFlight.current = true;
    clearError();
    setBusy(true);
    try {
      session.current ||= workerSession();
      const result = await session.current.send(action, { ...input, id, round });
      if (action === "describe") return result;
      if (action === "save") {
        download(result);
        if (input.kind === "progress") setDirty(false);
        setNotice(input.kind === "progress"
          ? "Progress download requested. Keep it with the unchanged source and all destination exports."
          : "Download requested. Check the saved file before closing this review.");
      } else if (action === "verify") {
        setChecked(result);
      } else {
        setPending(null);
        setReview(result);
        setDirty(action !== "resume");
        if (action === "decide") setNotice("Group saved in memory. Download progress to keep this change.");
        if (action === "acknowledge") {
          setTab("report");
          window.scrollTo(0,0);
        }
      }
    } catch (err) {
      setError(err.message || "Unable to finish this check.");
      return null;
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }
  const save = (kind) => run("save", { kind });
  const describe = (file, privateFile) => run("describe", { file, privateFile });
  const active = Boolean(review || checked);
  return <>
    <div className="screen">
      <header>
        <div className="frame row spread">
          <div className="row brand"><Logo/><span className="divider"/>Client handoff</div>
          <div className="row actions">
            {!active && hosted && <>
              <a href="./handoff.html" className="back">Quick comparison</a>
              <a href="./agency.html" download="Attainly-agency.html" className="button"><Icon name="save"/> Save offline copy</a>
            </>}
            {!active && !hosted && <span className="local"><Icon name="lock" size={15}/> Offline copy</span>}
            {view && <button disabled={busy || !!pending} onClick={() => save("progress")}><Icon name="save"/> Save progress</button>}
            {active && <button disabled={busy} className="text-button" onClick={() => review ? closeDialog.current.showModal() : close()}>
              {checked ? "Finish" : "Close review"} <Icon name="close" size={16}/></button>}
          </div>
        </div>
      </header>
      <div className="frame">
        <div className="privacy row spread">
          <span className="local"><i/> On this device · No uploads or sends</span>
          {view && <span className="small">{pending ? "New file pending" : dirty ? "Unsaved changes" : "Keep your files for replay"}</span>}
        </div>
        <div role="status" aria-live="polite" className={notice || busy ? "toast" : ""}>
          {busy ? "Working on this device…" : notice}
        </div>
        {checked ? <main className="verification">
          <div className="verification-heading"><Icon name="ok" size={25}/><h1 tabIndex="-1">File evidence matches</h1></div>
          <p className="muted">This verifies calculations, including any gaps below. It does not independently confirm an operator’s statements.</p>
          <div className="panel"><Report data={checked} verified/></div>
        </main> : view ?
          <Workspace {...{review:view,report,run,busy,save,query,pending,setPending,clearError,error,tab,setTab}}/> :
          <Start key={iteration} {...{busy,run,error,clearError,describe}}/>}
        <footer className="row spread">
          <span>Attainly · Agency pilot</span>
          <span>Files stay in memory until you close the review. Downloads remain on your device.</span>
        </footer>
      </div>
      <dialog ref={closeDialog} aria-labelledby="close-title">
        <h2 id="close-title">Close this review?</h2>
        <p>{dirty ? "Changes are still in memory. Save progress before closing to keep your work." :
          "Check that you have saved progress if you need to resume."} Keep the unchanged source and all destination files.</p>
        <p>Closing clears this session. It leaves downloaded files on the device.</p>
        <div className="row">
          <button onClick={() => closeDialog.current.close()}>Keep working</button>
          <button className="primary" onClick={close}>Clear and close</button>
        </div>
      </dialog>
    </div>
    <div className="print-only">
      {report && !pending && !busy ? <Report data={report} printing verified={!!checked}/> :
        <p>Finish the current check to print a client receipt.</p>}
    </div>
  </>;
}

createRoot(document.getElementById("root")).render(<App/>);
