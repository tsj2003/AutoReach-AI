import { AgencyReview, categories, requireValue } from "./review.js";
import { describeRecord, pack, reopen } from "./receipts.js";
import { exampleConfig, exampleCounts, exampleFiles } from "./examples.js";

let active;
function download(text, name, type="application/json") {
  return { buffer:new TextEncoder().encode(text).buffer, type, name };
}

async function exportFile(kind) {
  const tag = (active.training ? "EXAMPLE-" : "") + active.id.slice(0, 8) + "-check-" + active.rounds.length;
  if (kind === "combined" || kind === "missing") {
    const text = kind === "combined" ? active.combined : active.delta;
    requireValue(text && active.latest.known, "There are no opt-outs to export.");
    return download(text, "DO-NOT-CONTACT-" + kind + "-" + tag + ".csv", "text/csv;charset=utf-8");
  }
  if (kind === "queue") {
    const tasks = Object.entries(active.groups).map(([code, rows]) => ({
      code, title: categories[code][0], instruction: categories[code][1], ...active.latest.decisions[code], rows,
    }));
    const record = { format: "attainly.agency.actions.v1", id: active.id, training: active.training,
      round: active.rounds.length, destination: active.latest.file.sha256, tasks };
    return download(JSON.stringify(record), "PRIVATE-actions-" + tag + ".json");
  }
  const privateFile = kind === "progress";
  requireValue(privateFile || kind === "receipt", "Select an export.");
  return download(await pack(active, privateFile),
    (privateFile ? "PRIVATE-progress-" : "client-receipt-") + tag + ".json");
}

async function respond({ action, input }) {
  if (action === "describe") return describeRecord(input.file, input.privateFile);
  if (action === "verify") return reopen(input.record, input.exports, false, input.previous);
  if (action === "resume") active = await reopen(input.record, input.exports, true);
  else if (action === "example") {
    const [source, destination] = exampleFiles();
    active = await AgencyReview.start(exampleConfig, source, destination, true);
  } else if (action === "start") {
    active = await AgencyReview.start(input.config, input.source, input.destination);
  } else {
    requireValue(active && input.id === active.id && input.round === active.rounds.length, "The active review changed. Try again.");
    switch (action) {
      case "page": return active.page(input.kind, input.search, input.offset);
      case "save": return exportFile(input.kind);
      case "decide": active.decide(input.kind, input.owner, input.reference); break;
      case "acknowledge": active.acknowledge(input); break;
      case "append": {
        const next = active.sample ? exampleFiles()[active.rounds.length + 1] : input.file;
        requireValue(next, "Choose a fresh export.");
        const count = active.sample ? exampleCounts[active.rounds.length] : input.destinationCount;
        await active.append(next, active.sample || input.sameClient, count);
        break;
      }
      default: throw Error("Unknown review action.");
    }
  }
  return active.view();
}

// Serialize reads and decisions as well as file processing. A rapid double
// submission cannot append two exports against the same round.
let ready = Promise.resolve();
self.onmessage = ({ data }) => {
  ready = ready.then(async () => {
    try {
      const result = await respond(data);
      self.postMessage({ seq:data.seq, result }, result.buffer ? [result.buffer] : []);
    }
    catch (err) { self.postMessage({ seq: data.seq, error: err.message }); }
  });
};
