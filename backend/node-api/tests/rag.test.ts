import { describe, expect, it } from "vitest";
import {
  applyRerankOrder,
  mapWithConcurrency,
  CitationMarkerSanitizer,
  evaluateRetrieval,
  sanitizeCitationMarkers,
  reciprocalRankFusion,
  resolveOrderedColumnNames,
  splitTextIntoChunks,
  type RankedChunk,
} from "../src/modules/ai/rag.js";

function chunk(id: string, similarity: number | null = null, lexical_score: number | null = null): RankedChunk {
  return {
    id,
    document_id: "document-1",
    filename: "guide.md",
    chunk_index: Number(id.replace(/\D/g, "")) || 0,
    content: "Evidence for " + id,
    page_number: null,
    section_heading: "Data quality",
    similarity,
    lexical_score,
  };
}

describe("bounded async concurrency", () => {
  it("limits in-flight work and preserves input result order", async () => {
    let active = 0;
    let maximumActive = 0;
    const results = await mapWithConcurrency([0, 1, 2, 3, 4, 5], 2, async value => {
      active += 1;
      maximumActive = Math.max(maximumActive, active);
      await new Promise(resolve => setTimeout(resolve, 5));
      active -= 1;
      return value * 10;
    });

    expect(maximumActive).toBe(2);
    expect(results).toEqual([0, 10, 20, 30, 40, 50]);
  });

  it("stops scheduling new work after the first failure and waits for in-flight work", async () => {
    const started: number[] = [];
    const completed: number[] = [];
    const pending = mapWithConcurrency([0, 1, 2, 3], 2, async value => {
      started.push(value);
      if (value === 0) throw new Error("provider failed");
      await new Promise(resolve => setTimeout(resolve, 5));
      completed.push(value);
      return value;
    });

    await expect(pending).rejects.toThrow("provider failed");
    expect(started).toEqual([0, 1]);
    expect(completed).toEqual([1]);
  });

  it("rejects invalid concurrency values", async () => {
    await expect(mapWithConcurrency([1], 0, async value => value)).rejects.toThrow();
  });
});

describe("RAG chunking", () => {
  it("preserves markdown section headings and creates overlapping chunks", () => {
    const input = "# Customers\n" + "customer identifier and profile fields. ".repeat(12) +
      "\n\n## Orders\n" + "order amount and customer identifier. ".repeat(12);
    const chunks = splitTextIntoChunks(input, 240, 40);

    expect(chunks.length).toBeGreaterThan(2);
    expect(chunks[0]?.sectionHeading).toBe("Customers");
    expect(chunks.some(item => item.sectionHeading === "Orders")).toBe(true);
    expect(chunks.every(item => item.content.length > 0)).toBe(true);
    expect(chunks.map(item => item.chunkIndex)).toEqual(chunks.map((_, index) => index));
  });

  it("returns no chunks for empty input and rejects invalid overlap", () => {
    expect(splitTextIntoChunks("  \n ")).toEqual([]);
    expect(() => splitTextIntoChunks("text", 120, 120)).toThrow();
  });
});

describe("hybrid rank fusion", () => {
  it("promotes candidates found by both vector and keyword retrieval", () => {
    const vector = [chunk("a", 0.91), chunk("b", 0.84)];
    const keyword = [chunk("b", null, 0.7), chunk("c", null, 0.4)];
    const result = reciprocalRankFusion(vector, keyword, 10);

    expect(result[0]?.id).toBe("b");
    expect(result.find(item => item.id === "b")?.vectorRank).toBe(2);
    expect(result.find(item => item.id === "b")?.keywordRank).toBe(1);
    expect(result).toHaveLength(3);
  });

  it("respects result limits", () => {
    expect(reciprocalRankFusion([chunk("a"), chunk("b")], [chunk("c")], 2)).toHaveLength(2);
  });
});

describe("safe reranking", () => {
  it("uses valid candidate IDs and keeps omitted candidates at the end", () => {
    const candidates = [chunk("a"), chunk("b"), chunk("c")];
    const result = applyRerankOrder(candidates, ["c", "not-a-candidate", "c", "a"]);

    expect(result.map(item => item.id)).toEqual(["c", "a", "b"]);
  });
});

describe("citation validation", () => {
  it("preserves only citation markers backed by retrieved sources", () => {
    expect(sanitizeCitationMarkers("Grounded [D1], invented [D2], malformed [Dabc].", 1))
      .toBe("Grounded [D1], invented [unverified citation], malformed [unverified citation].");
    expect(sanitizeCitationMarkers("No source [D1].", 0))
      .toBe("No source [unverified citation].");
  });

  it("validates citation markers split across streaming chunks", () => {
    const sanitizer = new CitationMarkerSanitizer(1);
    expect(sanitizer.push("Evidence [D")).toBe("Evidence ");
    expect(sanitizer.push("1] and [D2")).toBe("[D1] and ");
    expect(sanitizer.push("]")).toBe("[unverified citation]");
    expect(sanitizer.finish()).toBe("");
  });

  it("does not emit an incomplete citation marker at end of stream", () => {
    const sanitizer = new CitationMarkerSanitizer(1);
    expect(sanitizer.push("Text [D")).toBe("Text ");
    expect(sanitizer.finish()).toBe("[unverified citation]");
  });
});

describe("retrieval evaluation", () => {
  it("calculates precision, recall, reciprocal rank and nDCG", () => {
    const metrics = evaluateRetrieval(["irrelevant", "relevant-a", "irrelevant-2"], ["relevant-a", "relevant-b"], 3);

    expect(metrics.precisionAtK).toBeCloseTo(1 / 3);
    expect(metrics.recallAtK).toBeCloseTo(1 / 2);
    expect(metrics.reciprocalRank).toBeCloseTo(1 / 2);
    expect(metrics.ndcgAtK).toBeGreaterThan(0);
    expect(metrics.relevantRetrieved).toBe(1);
  });

  it("returns zero metrics when nothing relevant is retrieved", () => {
    const metrics = evaluateRetrieval(["a", "b"], ["c"], 2);
    expect(metrics.precisionAtK).toBe(0);
    expect(metrics.recallAtK).toBe(0);
    expect(metrics.reciprocalRank).toBe(0);
    expect(metrics.ndcgAtK).toBe(0);
  });
});

describe("ordered relationship component resolution", () => {
  it("preserves composite component order when resolving column IDs", () => {
    const names = new Map([
      ["column-region", "region_code"],
      ["column-period", "period_code"],
    ]);
    expect(resolveOrderedColumnNames(
      ["column-period", "column-region"],
      "column-period",
      "period_code",
      names,
    )).toEqual(["period_code", "region_code"]);
  });

  it("falls back to legacy singular columns and exposes missing component IDs", () => {
    const names = new Map([["legacy-column", "customer_id"]]);
    expect(resolveOrderedColumnNames([], "legacy-column", "customer_id", names))
      .toEqual(["customer_id"]);
    expect(resolveOrderedColumnNames(
      ["legacy-column", "missing-column"],
      "legacy-column",
      "customer_id",
      names,
    )).toEqual(["customer_id", "[missing column: missing-column]"]);
  });
});

