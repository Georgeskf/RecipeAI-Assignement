// Load data, and load it again every `intervalMs` (the dashboard's "live" updates: polling, as the
// assignment allows). Polling pauses while the browser tab is hidden.

import { useCallback, useEffect, useRef, useState } from "react";

export interface Poll<T> {
  data: T | undefined;
  error: string | undefined;
  loading: boolean;
  updatedAt: Date | undefined;
  refresh: () => void;
}

export function usePoll<T>(load: () => Promise<T>, intervalMs: number | null, deps: unknown[]): Poll<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [updatedAt, setUpdatedAt] = useState<Date>();
  const loadRef = useRef(load);
  loadRef.current = load;
  const generation = useRef(0);

  const run = useCallback(async () => {
    const mine = ++generation.current;
    try {
      const result = await loadRef.current();
      if (mine !== generation.current) return;        // an older request finishing late
      setData(result);
      setError(undefined);
      setUpdatedAt(new Date());
    } catch (e) {
      if (mine === generation.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mine === generation.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    void run();
    if (!intervalMs) return;
    const timer = setInterval(() => {
      if (!document.hidden) void run();
    }, intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs, run, ...deps]);

  return { data, error, loading, updatedAt, refresh: () => void run() };
}
