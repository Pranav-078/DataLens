import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  findProject: vi.fn(),
  findDatasetVersion: vi.fn(),
  countRelationships: vi.fn(),
  findRelationships: vi.fn(),
  findColumns: vi.fn(),
  extractPdfText: vi.fn(),
  config: {
    GEMINI_API_KEY: "test-key",
    RAG_MAX_DOCUMENT_CHUNKS: 250,
  },
}));

vi.mock("../src/db/prisma.js", () => ({
  prisma: {
    project: { findUnique: mocks.findProject },
    datasetVersion: { findFirst: mocks.findDatasetVersion },
    inferredRelationship: {
      count: mocks.countRelationships,
      findMany: mocks.findRelationships,
    },
    datasetColumn: { findMany: mocks.findColumns },
    document: { create: vi.fn() },
    documentChunk: { deleteMany: vi.fn() },
    $transaction: vi.fn(),
  },
}));
vi.mock("../src/config.js", () => ({ config: mocks.config }));
vi.mock("../src/modules/ai/gemini.js", () => ({
  embedText: vi.fn(),
  extractPdfText: mocks.extractPdfText,
  generateText: vi.fn(),
  generateTextStream: vi.fn(),
}));

import { runAgentTool, uploadKnowledgeDocument } from "../src/modules/ai/ai.controller.js";

const PROJECT_ID = "00000000-0000-4000-8000-000000000001";
const VERSION_ID = "00000000-0000-4000-8000-000000000002";

function makeRequest(filename: string, buffer: Buffer) {
  return {
    params: { projectId: PROJECT_ID },
    file: { originalname: filename, buffer, size: buffer.length },
  } as any;
}

function makeResponse() {
  return {
    statusCode: 0,
    body: null as any,
    status(code: number) {
      this.statusCode = code;
      return this;
    },
    json(body: any) {
      this.body = body;
      return this;
    },
  };
}

describe("knowledge document extraction errors", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.config.GEMINI_API_KEY = "test-key";
    mocks.findProject.mockResolvedValue({ id: PROJECT_ID });
    mocks.findDatasetVersion.mockResolvedValue({ id: VERSION_ID });
    mocks.countRelationships.mockResolvedValue(1);
    mocks.findRelationships.mockResolvedValue([]);
    mocks.findColumns.mockResolvedValue([]);
  });

  it("reports PDF provider failures as upstream errors, not invalid UTF-8 uploads", async () => {
    mocks.extractPdfText.mockRejectedValue(new Error("private provider response detail"));
    const response = makeResponse();

    await uploadKnowledgeDocument(
      makeRequest("manual.pdf", Buffer.from("%PDF-1.7")),
      response as any,
    );

    expect(response.statusCode).toBe(502);
    expect(response.body.error.code).toBe("PDF_EXTRACTION_FAILED");
    expect(response.body.error.message).not.toContain("private provider response detail");
    expect(mocks.extractPdfText).toHaveBeenCalledOnce();
  });

  it("explains that PDF extraction requires Gemini when the provider is not configured", async () => {
    mocks.config.GEMINI_API_KEY = undefined as any;
    mocks.extractPdfText.mockRejectedValue(new Error("Gemini is not configured"));
    const response = makeResponse();

    await uploadKnowledgeDocument(
      makeRequest("manual.pdf", Buffer.from("%PDF-1.7")),
      response as any,
    );

    expect(response.statusCode).toBe(503);
    expect(response.body.error.code).toBe("AI_PROVIDER_NOT_CONFIGURED");
    expect(response.body.error.message).toContain("GEMINI_API_KEY");
  });

  it("keeps malformed UTF-8 text uploads as client validation errors", async () => {
    const response = makeResponse();

    await uploadKnowledgeDocument(
      makeRequest("notes.txt", Buffer.from([0xff, 0xfe, 0xfd])),
      response as any,
    );

    expect(response.statusCode).toBe(400);
    expect(response.body.error.code).toBe("INVALID_DOCUMENT_CONTENT");
    expect(mocks.extractPdfText).not.toHaveBeenCalled();
  });
});

describe("AI dataset relationship tool", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.findDatasetVersion.mockResolvedValue({ id: VERSION_ID });
    mocks.countRelationships.mockResolvedValue(1);
    mocks.findRelationships.mockResolvedValue([{
      parentColumnId: "parent-region",
      childColumnId: "child-region",
      parentColumnIds: ["parent-region", "parent-period"],
      childColumnIds: ["child-region", "child-period"],
      confidence: 0.97,
      confidenceBand: "high",
      status: "inferred",
      orphanCount: 1,
      orphanPercentage: 3.2,
      evidence: { relationship_type: "composite_foreign_key" },
      parentTable: { tableName: "region_periods" },
      parentColumn: { columnName: "region_code" },
      childTable: { tableName: "sales" },
      childColumn: { columnName: "region_code" },
    }]);
    mocks.findColumns.mockResolvedValue([
      { id: "parent-region", columnName: "region_code" },
      { id: "parent-period", columnName: "period_code" },
      { id: "child-region", columnName: "region_code" },
      { id: "child-period", columnName: "period_code" },
    ]);
  });

  it("returns every ordered composite component and its inference evidence", async () => {
    const result = await runAgentTool("relationships", PROJECT_ID, VERSION_ID);

    expect(mocks.findDatasetVersion).toHaveBeenCalledWith({
      where: { id: VERSION_ID, projectId: PROJECT_ID },
      select: { id: true },
    });
    expect(mocks.findRelationships).toHaveBeenCalledWith(expect.objectContaining({
      where: { versionId: VERSION_ID },
    }));
    expect(result).toMatchObject({
      tool: "relationships",
      totalCount: 1,
      returnedCount: 1,
      relationships: [{
        parentTable: "region_periods",
        parentColumns: ["region_code", "period_code"],
        childTable: "sales",
        childColumns: ["region_code", "period_code"],
        confidence: 0.97,
        status: "inferred",
        evidence: { relationship_type: "composite_foreign_key" },
      }],
    });
  });
});

