import { useEffect, useState } from "react";
import type { Site } from "../api";
import { useAuth } from "../auth";

/** Drop-down of the configured sites ("" = all sites). */
export default function SiteSelect({ value, onChange }: { value: string; onChange: (site: string) => void }) {
  const { get } = useAuth();
  const [sites, setSites] = useState<Site[]>([]);
  useEffect(() => {
    get<Site[]>("/sites").then(setSites).catch(() => setSites([]));
  }, [get]);
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Site">
      <option value="">All sites</option>
      {sites.map((s) => (
        <option key={s.id} value={s.id}>{s.name} ({s.documents})</option>
      ))}
    </select>
  );
}
