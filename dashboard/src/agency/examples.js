// Named, deterministic training records only. Production comparisons use selected files.
export function exampleFiles() {
  const source = [
    "Lead Email,Is Unsubscribed",
    "oak@example.test,1",
    "cedar@example.test,yes",
    "maple@example.test,true",
    "pine@example.test,1",
    "OAK@example.test,yes",
    "birch@example.test,no",
  ].join("\n") + "\n";
  const destination = (names) => "email\n" + names.map((s) => s + "@example.test\n").join("");
  return [
    source,
    destination(["pine", "maple", "cedar", "elm"]),
    destination(["oak", "pine", "maple", "cedar"]),
    destination(["oak", "pine", "maple", "cedar", "elm"]),
  ].map((value, i) => {
    const buffer = new TextEncoder().encode(value).buffer;
    return { name:i ? "example-check-" + i + ".csv" : "example-source.csv", size:buffer.byteLength, buffer };
  });
}
export const exampleCounts = [4, 4, 5];
export const exampleConfig = {
  mode: "lists", client: "Woodland Studio", owner: "Casey", sourceCount: 4, destinationCount: exampleCounts[0], authorized: true,
};
