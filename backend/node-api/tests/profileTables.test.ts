import { describe, it, expect, afterEach, beforeAll, afterAll, vi } from "vitest";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { ErrorCode } from "../src/errors/errorCodes.js";

let server: http.Server;
let baseUrl: string;
let nextHandler: http.RequestListener = (_req, res) => {
  res.writeHead(200, { "content-type": "application/json" });
  res.end(JSON.stringify({ status: "profiled", tableCount: 1, findingCount: 0, tables: [sampleTableSummary], findings: [], relationships: [] }));
};

beforeAll(async () => {
  server = http.createServer((req, res) => nextHandler(req, res));
  await new Promise<void>((resolve) => server.listen(0, resolve));
  const { port } = server.address() as AddressInfo;
  baseUrl = `http://127.0.0.1:${port}`;
});

afterAll(() => server.close());
afterEach(() => vi.resetModules());

async function loadClientPointedAt(url: string, timeoutMs = 500) {
  process.env.PROFILER_BASE_URL = url;
  process.env.PROFILER_TIMEOUT_MS = String(timeoutMs);
  vi.resetModules();
  const mod = await import("../src/modules/uploads/profilerClient.js");
  return mod.profileTables;
}

const sampleTables = [{ tableName: "customers", csvContent: "id,email\n1,a@x.com\n" }];
const sampleTableSummary = {
  tableName: "customers",
  rowCount: 1,
  columnCount: 2,
  columns: [
    {
      columnName: "id",
      inferredType: "integer",
      nullCount: 0,
      nullPercentage: 0,
      nonNullCount: 1,
      distinctCount: 1,
      uniquenessRatio: 1,
    },
    {
      columnName: "email",
      inferredType: "string",
      nullCount: 0,
      nullPercentage: 0,
      nonNullCount: 1,
      distinctCount: 1,
      uniquenessRatio: 1,
    },
  ],
};

describe("profileTables — success", () => {
  it("returns the parsed findings array on a valid 200 response", async () => {
    nextHandler = (_req, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          status: "profiled",
          tableCount: 1,
          findingCount: 1,
          tables: [sampleTableSummary],
          findings: [],
          aggregatedIssues: [
            {
              tableName: "customers",
              columnName: "email",
              issueType: "empty_string",
              dimension: "completeness",
              severity: "medium",
              title: "empty string in customers.email",
              description: "1 of 1 row(s) affected by empty string.",
              affectedRows: 1,
              totalRows: 1,
              affectedPercentage: 100,
              examples: ["customers:1"],
              evidence: { findingCountInGroup: 1 },
              fingerprint: "abc123",
            },
          ],
          relationships: [],
        })
      );
    };
    const profileTables = await loadClientPointedAt(baseUrl);
    const result = await profileTables(sampleTables);
    expect(result.findingCount).toBe(1);
    expect(result.aggregatedIssues?.[0]).toMatchObject({
      tableName: "customers",
      affectedRows: 1,
      examples: ["customers:1"],
    });
  });

  it("accepts an empty findings array as a valid, non-error result", async () => {
    nextHandler = (_req, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ status: "profiled", tableCount: 1, findingCount: 0, tables: [sampleTableSummary], findings: [], relationships: [] }));
    };
    const profileTables = await loadClientPointedAt(baseUrl);
    await expect(profileTables(sampleTables)).resolves.toMatchObject({ findingCount: 0 });
  });
});

describe("profileTables — distinct failure mappings (parity with callProfilerStub)", () => {
  it("maps connection-refused to PROFILER_UNAVAILABLE", async () => {
    const profileTables = await loadClientPointedAt("http://127.0.0.1:1");
    await expect(profileTables(sampleTables)).rejects.toMatchObject({
      code: ErrorCode.PROFILER_UNAVAILABLE,
    });
  });

  it("maps a slow response past the timeout to PROFILER_TIMEOUT", async () => {
    nextHandler = (_req, res) => {
      setTimeout(() => {
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify({ status: "profiled", tableCount: 1, findingCount: 0, tables: [sampleTableSummary], findings: [], relationships: [] }));
      }, 2000);
    };
    const profileTables = await loadClientPointedAt(baseUrl, 300);
    await expect(profileTables(sampleTables)).rejects.toMatchObject({
      code: ErrorCode.PROFILER_TIMEOUT,
    });
  });

  it("maps upstream 501 to PROFILER_NOT_IMPLEMENTED", async () => {
    nextHandler = (_req, res) => res.writeHead(501).end();
    const profileTables = await loadClientPointedAt(baseUrl);
    await expect(profileTables(sampleTables)).rejects.toMatchObject({
      code: ErrorCode.PROFILER_NOT_IMPLEMENTED,
    });
  });

  it("maps upstream 500 to PROFILER_ERROR", async () => {
    nextHandler = (_req, res) => res.writeHead(500).end();
    const profileTables = await loadClientPointedAt(baseUrl);
    await expect(profileTables(sampleTables)).rejects.toMatchObject({ code: ErrorCode.PROFILER_ERROR });
  });

  it("maps a 2xx response with a finding missing a required field to PROFILER_BAD_RESPONSE", async () => {
    nextHandler = (_req, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          status: "profiled",
          tableCount: 1,
          findingCount: 1,
          tables: [sampleTableSummary],
          findings: [{ issue_type: "x" }], // missing every other required field
          relationships: [],
        })
      );
    };
    const profileTables = await loadClientPointedAt(baseUrl);
    await expect(profileTables(sampleTables)).rejects.toMatchObject({
      code: ErrorCode.PROFILER_BAD_RESPONSE,
    });
  });

  it("maps a 2xx response with unparseable JSON to PROFILER_BAD_RESPONSE", async () => {
    nextHandler = (_req, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end("{not valid json");
    };
    const profileTables = await loadClientPointedAt(baseUrl);
    await expect(profileTables(sampleTables)).rejects.toMatchObject({
      code: ErrorCode.PROFILER_BAD_RESPONSE,
    });
  });
});
