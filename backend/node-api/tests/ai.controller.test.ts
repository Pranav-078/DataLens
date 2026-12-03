import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  findProject: vi.fn(),
  extractPdfText: vi.fn(),
  config: {
    GEMINI_API_KEY: "test-key",
    RAG_MAX_DOCUMENT_CHUNKS: 250,
  },
}));

vi.mock("../src/db/prisma.js", () => ({
  prisma: {
    project: { findUnique: mocks.findProject },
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

import { uploadKnowledgeDocument } from "../src/modules/ai/ai.controller.js";

const PROJECT_ID = "00000000-0000-4000-8000-000000000001";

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
