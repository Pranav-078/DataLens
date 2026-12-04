import { config } from "../../config.js";
import { Errors } from "../../errors/AppError.js";
import { logger } from "../../logger.js";

/**
 * The contract this client expects back from the Python service's stub
 * endpoint. Phase 0/Step 1's Python side still serves this at
 * /internal/profile, unchanged — see profileTables() below for the real
 * endpoint added in Step 2.
 */
export interface ProfileStubResponse {
  status: "stub_ok";
  receivedTables: number;
}

function isProfileStubResponse(value: unknown): value is ProfileStubResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    (value as Record<string, unknown>).status === "stub_ok" &&
    typeof (value as Record<string, unknown>).receivedTables === "number"
  );
}

/**
 * The contract returned by the real profiling endpoint
 * (POST /internal/profile/tables), matching backend-python's
 * ProfileTablesResponse / FindingPayload exactly (app/api/profile_tables.py).
 */
export interface ProfileFinding {
  issue_type: string;
  dimension: string;
  table: string;
  row_uid: string;
  column: string | null;
  severity: string;
  evidence: Record<string, unknown>;
}

export interface ColumnProfileSummary {
  columnName: string;
  inferredType: string;
  nullCount: number;
  nullPercentage: number;
  nonNullCount?: number;
  distinctCount: number;
  uniquenessRatio: number | null;
  emptyStringCount?: number;
  whitespaceOnlyCount?: number;
}

export interface TableProfileSummary {
  tableName: string;
  /** Full source-file row count. */
  rowCount: number;
  /** Rows actually profiled; differs from rowCount in Fast Preview. */
  profiledRowCount?: number;
  columnCount: number;
  columns: ColumnProfileSummary[];
}

/**
 * Matches backend-python's RelationshipPayload exactly (app/api/profile_tables.py),
 * which itself was designed to match Prisma's InferredRelationship model
 * field-for-field so persistence (repo/profilingRepo.ts) is a direct
 * mapping, not a translation.
 */
export interface ProfileRelationship {
  parent_table: string;
  parent_column: string;
  child_table: string;
  child_column: string;
  /** Ordered key mapping; absent on older profiler responses. */
  parent_columns?: string[];
  child_columns?: string[];
  confidence: number;
  confidence_band: string;
  status: string;
  value_overlap: number;
  orphan_count: number;
  orphan_percentage: number;
  orphan_examples: string[];
  evidence: Record<string, unknown>;
}

export interface ProfileAggregatedIssue {
  tableName: string;
  columnName: string | null;
  issueType: string;
  dimension: string;
  severity: "critical" | "high" | "medium" | "low";
  title: string;
  description: string;
  affectedRows: number;
  totalRows: number;
  affectedPercentage: number;
  examples: string[];
  evidence: Record<string, unknown>;
  fingerprint: string;
  estimated?: boolean;
}

export interface PrimaryKeyCandidate {
  table_name: string;
  column_name: string;
  candidate_status: string;
  is_primary_key_candidate: boolean;
  is_reference_key_candidate: boolean;
  is_small_lookup_candidate: boolean;
  review_notes: string[];
  confidence: number;
  confidence_semantics: string;
  inferred_type: string;
  row_count: number;
  non_missing_count: number;
  distinct_count: number;
  uniqueness_ratio: number;
  null_count: number;
  empty_string_count: number;
  whitespace_only_count: number;
  missing_count: number;
  missing_percentage: number;
  duplicate_key_values_count: number;
  duplicate_rows_count: number;
  rejection_reasons: string[];
  statistics_source: string;
  type_inference_source: string;
  profile_mode: "fast" | "full";
}

export interface ProfileTablesResponse {
  status: "profiled";
  profileMode?: "fast" | "full";
  sampleSizePerTable?: number | null;
  tableCount: number;
  findingCount: number;
  tables: TableProfileSummary[];
  /** Legacy row-level payload. New profiler responses leave this empty. */
  findings: ProfileFinding[];
  /** Compact, exact full-dataset issue groups. Optional for old test fixtures/clients. */
  aggregatedIssues?: ProfileAggregatedIssue[];
  relationships: ProfileRelationship[];
  manyToManyRelationships?: Array<Record<string, unknown>>;
  primaryKeyCandidates?: PrimaryKeyCandidate[];
}

export interface ProfileRelationshipsResponse {
  status: "relationships_inferred";
  tableCount: number;
  relationships: ProfileRelationship[];
  manyToManyRelationships?: Array<Record<string, unknown>>;
  primaryKeyCandidates?: PrimaryKeyCandidate[];
}

function isProfileFinding(value: unknown): value is ProfileFinding {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.issue_type === "string" &&
    typeof v.dimension === "string" &&
    typeof v.table === "string" &&
    typeof v.row_uid === "string" &&
    (v.column === null || typeof v.column === "string") &&
    typeof v.severity === "string" &&
    typeof v.evidence === "object" &&
    v.evidence !== null
  );
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isColumnProfileSummary(value: unknown, tableRowCount: number): value is ColumnProfileSummary {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  const optionalCountsValid =
    (v.nonNullCount === undefined || isNonNegativeInteger(v.nonNullCount)) &&
    (v.emptyStringCount === undefined || isNonNegativeInteger(v.emptyStringCount)) &&
    (v.whitespaceOnlyCount === undefined || isNonNegativeInteger(v.whitespaceOnlyCount));
  const countsValid =
    isNonNegativeInteger(v.nullCount) &&
    isNonNegativeInteger(v.distinctCount) &&
    v.nullCount <= tableRowCount &&
    (v.nonNullCount === undefined || v.distinctCount <= v.nonNullCount) &&
    (v.emptyStringCount === undefined || v.emptyStringCount <= tableRowCount) &&
    (v.whitespaceOnlyCount === undefined || v.whitespaceOnlyCount <= tableRowCount);
  const ratiosValid =
    typeof v.nullPercentage === "number" &&
    Number.isFinite(v.nullPercentage) &&
    v.nullPercentage >= 0 &&
    v.nullPercentage <= 100 &&
    (v.uniquenessRatio === null ||
      (typeof v.uniquenessRatio === "number" &&
        Number.isFinite(v.uniquenessRatio) &&
        v.uniquenessRatio >= 0 &&
        v.uniquenessRatio <= 1));
  return (
    typeof v.columnName === "string" &&
    v.columnName.length > 0 &&
    typeof v.inferredType === "string" &&
    countsValid &&
    optionalCountsValid &&
    ratiosValid
  );
}

function isTableProfileSummary(value: unknown): value is TableProfileSummary {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  if (
    typeof v.tableName !== "string" ||
    v.tableName.length === 0 ||
    !isNonNegativeInteger(v.rowCount) ||
    !isNonNegativeInteger(v.columnCount) ||
    (v.profiledRowCount !== undefined &&
      (!isNonNegativeInteger(v.profiledRowCount) || v.profiledRowCount > v.rowCount)) ||
    !Array.isArray(v.columns) ||
    v.columns.length !== v.columnCount
  ) return false;
  return v.columns.every((column) => isColumnProfileSummary(column, v.rowCount as number));
}

function isProfileAggregatedIssue(value: unknown): value is ProfileAggregatedIssue {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.tableName === "string" &&
    (v.columnName === null || typeof v.columnName === "string") &&
    typeof v.issueType === "string" &&
    typeof v.dimension === "string" &&
    typeof v.severity === "string" &&
    typeof v.title === "string" &&
    typeof v.description === "string" &&
    typeof v.affectedRows === "number" &&
    Number.isFinite(v.affectedRows) &&
    v.affectedRows >= 0 &&
    typeof v.totalRows === "number" &&
    Number.isFinite(v.totalRows) &&
    v.totalRows >= 0 &&
    v.affectedRows <= v.totalRows &&
    typeof v.affectedPercentage === "number" &&
    Number.isFinite(v.affectedPercentage) &&
    v.affectedPercentage >= 0 &&
    v.affectedPercentage <= 100 &&
    Array.isArray(v.examples) &&
    v.examples.every((example) => typeof example === "string") &&
    typeof v.evidence === "object" &&
    v.evidence !== null &&
    typeof v.fingerprint === "string" &&
    (v.estimated === undefined || typeof v.estimated === "boolean")
  );
}

function isProfileRelationship(value: unknown): value is ProfileRelationship {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  const parentColumns = v.parent_columns;
  const childColumns = v.child_columns;
  const hasOrderedColumns = parentColumns !== undefined || childColumns !== undefined;
  const orderedColumnsValid = !hasOrderedColumns || (
    Array.isArray(parentColumns) &&
    Array.isArray(childColumns) &&
    parentColumns.length >= 1 &&
    parentColumns.length <= 3 &&
    parentColumns.length === childColumns.length &&
    parentColumns.every((column) => typeof column === "string" && column.length > 0) &&
    childColumns.every((column) => typeof column === "string" && column.length > 0) &&
    new Set(parentColumns).size === parentColumns.length &&
    new Set(childColumns).size === childColumns.length &&
    parentColumns[0] === v.parent_column &&
    childColumns[0] === v.child_column
  );
  const evidence = typeof v.evidence === "object" && v.evidence !== null
    ? v.evidence as Record<string, unknown>
    : null;
  const isComposite = evidence?.relationship_type === "composite_foreign_key";
  return (
    typeof v.parent_table === "string" &&
    v.parent_table.length > 0 &&
    typeof v.parent_column === "string" &&
    v.parent_column.length > 0 &&
    typeof v.child_table === "string" &&
    v.child_table.length > 0 &&
    typeof v.child_column === "string" &&
    v.child_column.length > 0 &&
    orderedColumnsValid &&
    (!isComposite || (Array.isArray(parentColumns) && parentColumns.length >= 2)) &&
    (isComposite || !hasOrderedColumns || (Array.isArray(parentColumns) && parentColumns.length === 1)) &&
    typeof v.confidence === "number" &&
    Number.isFinite(v.confidence) &&
    v.confidence >= 0 &&
    v.confidence <= 1 &&
    typeof v.confidence_band === "string" &&
    typeof v.status === "string" &&
    typeof v.value_overlap === "number" &&
    Number.isFinite(v.value_overlap) &&
    v.value_overlap >= 0 &&
    v.value_overlap <= 1 &&
    typeof v.orphan_count === "number" &&
    Number.isInteger(v.orphan_count) &&
    v.orphan_count >= 0 &&
    typeof v.orphan_percentage === "number" &&
    Number.isFinite(v.orphan_percentage) &&
    v.orphan_percentage >= 0 &&
    v.orphan_percentage <= 100 &&
    Array.isArray(v.orphan_examples) &&
    v.orphan_examples.every((ex) => typeof ex === "string") &&
    evidence !== null
  );
}

function isProfileTablesResponse(value: unknown): value is ProfileTablesResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    v.status === "profiled" &&
    (v.profileMode === undefined || v.profileMode === "fast" || v.profileMode === "full") &&
    (v.sampleSizePerTable === undefined || v.sampleSizePerTable === null || typeof v.sampleSizePerTable === "number") &&
    isNonNegativeInteger(v.tableCount) &&
    isNonNegativeInteger(v.findingCount) &&
    Array.isArray(v.tables) &&
    v.tableCount === v.tables.length &&
    v.tables.every(isTableProfileSummary) &&
    Array.isArray(v.findings) &&
    v.findings.every(isProfileFinding) &&
    (v.aggregatedIssues === undefined ||
      (Array.isArray(v.aggregatedIssues) && v.aggregatedIssues.every(isProfileAggregatedIssue))) &&
    Array.isArray(v.relationships) &&
    v.relationships.every(isProfileRelationship)
  );
}

/**
 * Shared request/error-mapping logic for every call into the profiling
 * service. Every distinct failure mode gets its own AppError code (see
 * errorCodes.ts) rather than a single generic "profiler failed" — this is
 * what lets the UI (and the failure-path test suite) distinguish "retry
 * later" (unavailable/timeout) from "this is a bug" (bad response/500)
 * from "not built yet" (501). Extracted here so callProfilerStub and
 * profileTables share identical error behavior rather than two
 * hand-maintained copies of it.
 */
async function postToProfiler<T>(path: string, requestBody: unknown, isValidResponse: (value: unknown) => value is T): Promise<T> {
  const url = `${config.PROFILER_BASE_URL}${path}`;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), config.PROFILER_TIMEOUT_MS);

  try {
    let response: Response;
    try {
      response = await fetch(url, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(requestBody),
        signal: controller.signal,
      });
    } catch (err) {
      if (controller.signal.aborted || (err instanceof Error && err.name === "AbortError")) {
        throw Errors.profilerTimeout(config.PROFILER_TIMEOUT_MS, err);
      }
      // Connection refused, DNS failure, ECONNRESET, etc. — the service is
      // simply not reachable, distinct from it being reachable but slow.
      throw Errors.profilerUnavailable(err);
    }

    if (response.status === 501) {
      throw Errors.profilerNotImplemented();
    }

    if (response.status >= 500) {
      throw Errors.profilerError(response.status);
    }

    if (!response.ok) {
      // A 4xx from our own Python service means WE sent it something it
      // rejected — a bug on our side, but still not something to blame on
      // "the profiler is down". Treated as a bad-response case rather than
      // inventing a sixth category for it.
      throw Errors.profilerBadResponse(`upstream returned ${response.status}`);
    }

    let body: unknown;
    try {
      // Keep the abort timer active while consuming the response body too.
      // fetch() resolves at headers; response.json() can still stall.
      body = await response.json();
    } catch (err) {
      if (controller.signal.aborted || (err instanceof Error && err.name === "AbortError")) {
        throw Errors.profilerTimeout(config.PROFILER_TIMEOUT_MS, err);
      }
      throw Errors.profilerBadResponse("response body was not valid JSON", err);
    }

    if (!isValidResponse(body)) {
      logger.warn({ body, path }, "Profiler returned a 2xx with an unexpected shape");
      throw Errors.profilerBadResponse("response did not match the expected contract");
    }

    return body;
  } finally {
    clearTimeout(timeout);
  }
}

/**
 * Calls the Python service's stub profiling endpoint (/internal/profile).
 * Unchanged in behavior from Step 1 — still used only where a real table
 * payload isn't being sent. Kept for backward compatibility; not called
 * from the upload flow anymore as of Step 2 (see upload.controller.ts).
 */
export async function callProfilerStub(tableCount: number): Promise<ProfileStubResponse> {
  return postToProfiler("/internal/profile", { tableCount }, isProfileStubResponse);
}

/**
 * Calls the real profiling endpoint (/internal/profile/tables) added in
 * backend-python Step 1, sending each validated table's actual CSV
 * content and returning the Phase 0-contract-shaped findings it produces.
 */
export async function profileTables(
  tables: { tableName: string; csvContent: string }[],
  profileMode: "fast" | "full" = "full",
  sampleSizePerTable = 5_000
): Promise<ProfileTablesResponse> {
  return postToProfiler(
    "/internal/profile/tables",
    { tables, profileMode, sampleSizePerTable },
    isProfileTablesResponse
  );
}


function isProfileRelationshipsResponse(value: unknown): value is ProfileRelationshipsResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return v.status === "relationships_inferred"
    && isNonNegativeInteger(v.tableCount)
    && Array.isArray(v.relationships)
    && v.relationships.every(isProfileRelationship);
}

/** Recomputes links from a version's saved CSVs without rerunning issue detectors. */
export async function inferRelationshipsFromTables(
  tables: { tableName: string; csvContent: string }[],
  sampleSizePerTable = 5_000
): Promise<ProfileRelationshipsResponse> {
  return postToProfiler(
    "/internal/profile/relationships",
    { tables, sampleSizePerTable },
    isProfileRelationshipsResponse
  );
}
