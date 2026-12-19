// WebKit can read a local file on the page but fails to read File objects
// inside a blob worker. Transfer ownership of raw bytes. Only the worker
// decodes and parses records. Check the entire selection before reading it.
import { MAX_FILES_BYTES, MAX_ROUNDS, requireValue } from "./review.js";

const MiB = 1024 * 1024;

export async function transferInputs(action, fields) {
  const input = { ...fields };
  const selected = [];
  function pick(container, key, small=false) {
    const file = container[key];
    if (file) selected.push({ container, key, file, small });
  }
  pick(input, "file", action === "describe");
  pick(input, "record", true);
  pick(input, "previous", true);
  pick(input, "source");
  pick(input, "destination");
  if (input.exports) {
    requireValue(input.exports.length <= MAX_ROUNDS + 1, "Select up to 13 original exports.");
    input.exports = input.exports.slice();
    input.exports.forEach((_,i)=>pick(input.exports,i));
  }
  let total = 0;
  for (const { file, small } of selected) {
    if (small) requireValue(file.size && file.size <= MiB, "Select a saved JSON file of up to 1 MiB.");
    else {
      requireValue(file.size && file.size <= 32 * MiB, "Select nonempty exports of up to 32 MiB each.");
      total += file.size;
    }
  }
  requireValue(total <= MAX_FILES_BYTES, "The selected exports exceed 128 MiB.");
  const buffers = [];
  for (const { container, key, file } of selected) {
    const buffer = await file.arrayBuffer();
    requireValue(buffer.byteLength === file.size, "A selected file changed. Choose the original again.");
    container[key] = { name:file.name, size:file.size, buffer };
    buffers.push(buffer);
  }
  return { input, buffers };
}
