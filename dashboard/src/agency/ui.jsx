import { useRef, useState } from "react";

const shapes = {
  arrow: "M4 12h16m-7-7 7 7-7 7",
  upload: "M12 15V3m-5 5 5-5 5 5M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5",
  save: "M12 3v12m-5-5 5 5 5-5M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3",
  lock: "M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3M12 15v2",
  ok: "M4 12l5 5L20 6",
  pause: "M8 6v12m8-12v12",
  clock: "M12 7v5l3 2M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0",
  file: "M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h6",
  replay: "M4 10a8 8 0 1 1 1 7M4 4v6h6",
  list: "M8 6h13M8 12h13M8 18h13M3 6h.2M3 12h.2M3 18h.2",
  print: "M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6zM17 11h1",
  alert: "M12 7v6m0 4h.01M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0",
  play: "M7 4v16l13-8z",
  close: "M6 6l12 12M6 18 18 6",
};
export function Icon({ name, size=18 }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" fill="none"
    stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={shapes[name]} /></svg>;
}

export function Logo() {
  return <span className="logo">
    <svg width="31" height="31" viewBox="0 0 30 30" aria-hidden="true">
      <path d="M1 26 9 12h5L6 26zm9 0L23 3h6L16 26zm11 0 5-9 4 9z" fill="#d85416"/>
    </svg>Attainly</span>;
}

export const number = (n) => n.toLocaleString("en-US");
export const date = (iso) => new Date(iso).toLocaleString("en-GB", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC",
}) + " UTC";

export function Alert({ children }) {
  return children ? <div role="alert" className="alert"><Icon name="alert" /><span>{children}</span></div> : null;
}

export function FileBox({ label, accept=".json,.csv", multiple = false, files, onPick, hint="CSV or JSON" }) {
  const [over, setOver] = useState(false);
  const picker = useRef(null);
  const first = files?.[0];
  return <label className="file-field">
    <strong>{label}</strong>
    <span className={"drop" + (over ? " over" : "") + (first ? " filled" : "")}
      onDragOver={(event) => { event.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault();
        setOver(false);
        if (picker.current.matches(":disabled")) return;
        const selected = [...event.dataTransfer.files];
        onPick(selected);
      }}>
      <Icon name={first ? "file" : "upload"} size={22} />
      <span><b>{first ? files.length > 1 ? number(files.length) + " files selected" : first.name :
        multiple ? "Choose exports" : "Choose file"}</b>
      <small>{first ? "Choose again to replace" : hint}</small></span>
      <input type="file" ref={picker} multiple={multiple} accept={accept} aria-label={label}
        onChange={(event) => {
          const selected = [...event.target.files];
          event.target.value = "";
          if (selected.length) onPick(selected);
        }} />
    </span>
  </label>;
}

export function Field({ label, numeric=false, min=0, ...props }) {
  return <label className="field"><strong>{label}</strong>
    <input autoComplete="off" required {...(numeric ?
      { type: "number", min, max: 250000, step: 1, inputMode: "numeric" } :
      { type: "text", minLength: 2, maxLength: 64 })} {...props}/>
  </label>;
}

export function Check({ children, ...props }) {
  return <label className="check"><input type="checkbox" required {...props} /><span>{children}</span></label>;
}

export function Training({ example }) {
  return <span className="training">{example ? "Guided example" : "Test data"} · No client sign-off</span>;
}

export function download({ buffer, type, name }) {
  const url = URL.createObjectURL(new Blob([buffer], { type }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}
