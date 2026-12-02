// Small display helpers (tested in format.test.ts).

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "-";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
}

export function formatSeconds(s: number): string {
  if (s < 59.95) return `${s.toFixed(1)} s`;
  const total = Math.round(s);                 // round once, so 239.6 s is "4 min 0 s", not "3 min 60 s"
  const m = Math.floor(total / 60);
  if (m < 60) return `${m} min ${total % 60} s`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** Share of a crawl's URLs that are finished (done or failed), 0-100. */
export function percentDone(progress: Record<string, number>): number {
  const total = progress.total ?? 0;
  if (!total) return 0;
  return Math.round((((progress.done ?? 0) + (progress.failed ?? 0)) / total) * 100);
}

/** "ingredients" -> "Ingredients", "prep_time" -> "Prep time". */
export function label(key: string): string {
  const words = key.replace(/[_-]+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function shortHash(hash: string): string {
  return hash.slice(0, 12);
}
