import { describe, expect, it } from "vitest";
import { withQuery } from "./api";
import { formatSeconds, label, percentDone } from "./format";

describe("display helpers", () => {
  it("formats durations", () => {
    expect(formatSeconds(4.25)).toBe("4.3 s");
    expect(formatSeconds(125)).toBe("2 min 5 s");
    expect(formatSeconds(239.6)).toBe("4 min 0 s");
    expect(formatSeconds(59.97)).toBe("1 min 0 s");
    expect(formatSeconds(3725)).toBe("1 h 2 min");
  });

  it("counts done and failed URLs as finished", () => {
    expect(percentDone({ done: 3, failed: 1, pending: 4, total: 8 })).toBe(50);
    expect(percentDone({ total: 0 })).toBe(0);
  });

  it("turns field names into labels", () => {
    expect(label("prep_time")).toBe("Prep time");
    expect(label("ingredients")).toBe("Ingredients");
  });

  it("builds query strings without empty values", () => {
    expect(withQuery("/search", { q: "olive oil", site: "", page: 2, x: undefined })).toBe(
      "/search?q=olive+oil&page=2",
    );
    expect(withQuery("/documents", {})).toBe("/documents");
  });
});
