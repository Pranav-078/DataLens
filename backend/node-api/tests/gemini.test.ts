import { describe, expect, it } from "vitest";
import { validateEmbeddingVector } from "../src/modules/ai/gemini.js";

describe("validateEmbeddingVector", () => {
  it("accepts a finite 1536-dimensional vector", () => {
    const vector = Array.from({ length: 1536 }, (_, index) => (index - 768) / 1536);
    expect(validateEmbeddingVector(vector)).toEqual(vector);
  });

  it("rejects a vector with the wrong dimensionality", () => {
    expect(() => validateEmbeddingVector([0.1, 0.2])).toThrow("invalid embedding vector");
  });

  it.each([Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY])(
    "rejects non-finite numeric values (%s)",
    value => {
      const vector = Array.from({ length: 1536 }, () => 0.1);
      vector[17] = value;
      expect(() => validateEmbeddingVector(vector)).toThrow("invalid embedding vector");
    },
  );

  it("rejects non-numeric entries", () => {
    const vector: unknown[] = Array.from({ length: 1536 }, () => 0.1);
    vector[10] = "0.1";
    expect(() => validateEmbeddingVector(vector)).toThrow("invalid embedding vector");
  });
});
