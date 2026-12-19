if (typeof WorkerGlobalScope !== "undefined") {
  self.onmessage = async ({ data }) => {
    try {
      const result = await inspectFiles(data.mode, data.before, data.after);
      self.postMessage({ result, csv: result.canExportStops ? suppressionCSV(result.missingStops) : null });
    } catch (error) {
      self.postMessage({ error: error.message });
    }
  };
}
