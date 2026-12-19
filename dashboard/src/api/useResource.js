import { useCallback, useEffect, useState } from "react";
import { api } from "./client.js";

// Keep confirmed data visible during a refresh. Changing URLs never reuses the
// previous campaign's data. Abort obsolete reads and ignore their late results.
export default function useResource(url) {
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState({});
  const refresh = useCallback(() => setRevision((n) => n + 1), []);
  useEffect(() => {
    if (!url) return;
    const request = new AbortController();
    setState((s) => ({ url, loading: true, data: s.url === url ? s.data : undefined }));
    api.get(url, { signal: request.signal }).then(
      (data) => {
        if (!request.signal.aborted) setState({ url, loading: false, data });
      },
      (error) => {
        if (!request.signal.aborted) setState((s) => ({ ...s, loading: false, error: error.message }));
      },
    );
    return () => request.abort();
  }, [url, revision]);
  const current = state.url === url ? state : { loading: Boolean(url) };
  return { ...current, refresh };
}
