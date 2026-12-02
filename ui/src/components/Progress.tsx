import { percentDone } from "../format";

/** Bar for a crawl: green = done, red = failed, out of all its URLs. */
export default function Progress({ progress }: { progress: Record<string, number> }) {
  const total = progress.total || 0;
  const done = progress.done ?? 0;
  const failed = progress.failed ?? 0;
  const width = (n: number) => (total ? `${(n / total) * 100}%` : "0%");
  return (
    <div className="progress" title={Object.entries(progress).map(([k, v]) => `${k}: ${v}`).join(", ")}>
      <div className="bar">
        <span className="done" style={{ width: width(done) }} />
        <span className="failed" style={{ width: width(failed) }} />
      </div>
      <span className="small">
        {done + failed}/{total} ({percentDone(progress)}%)
        {failed > 0 && <span className="error-text"> · {failed} failed</span>}
        {(progress.retrying ?? 0) > 0 && <span className="warn-text"> · {progress.retrying} retrying</span>}
      </span>
    </div>
  );
}
