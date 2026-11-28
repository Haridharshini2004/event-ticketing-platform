import { useCallback, useEffect, useState } from "react";
import { useLocation } from "react-router-dom";

/** Loads data on mount (and when deps change); `reload` refetches. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const run = useCallback(load, deps);
  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    return run()
      .then(setData)
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, [run]);

  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload, setData };
}

/** A one-time value passed via navigation state (e.g. "payment succeeded").
 *  Shown once; cleared from history so a refresh doesn't show it again. */
export function useFlash<T = unknown>(key: string): T | undefined {
  const state = useLocation().state as Record<string, T> | null;
  const [value] = useState(() => state?.[key]);
  useEffect(() => {
    if (value !== undefined) window.history.replaceState({ ...window.history.state, usr: null }, "");
  }, [value]);
  return value;
}
