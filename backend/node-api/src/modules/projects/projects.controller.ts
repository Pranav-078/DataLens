import type { Request, Response } from "express";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { prisma } from "../../db/prisma.js";
import { config } from "../../config.js";
import type { ProfilingDb } from "../../repo/types.js";
import { inferRelationshipsFromTables } from "../uploads/profilerClient.js";
import { replaceVersionRelationships, updateRelationshipReviewAndScore } from "../../repo/profilingRepo.js";
import {
  getProjectOrThrow,
  getVersionScopedToProject,
  listVersionsForProject,
  getTablesWithColumns,
  getQualityIssuesPaged,
  getRelationships,
  getQualityScore,
  DEFAULT_PAGE_SIZE,
} from "../../repo/queryRepo.js";

/**
 * All seven handlers below are read-only: no writes, no CSV loads, no
 * profiler calls, no score/relationship recalculation — every one of them
 * reads already-persisted data via repo/queryRepo.ts. The `prisma as
 * unknown as ProfilingDb` cast matches upload.controller.ts's own pattern
 * exactly; see repo/types.ts's module docstring for why it's needed.
 */
const db = prisma as unknown as ProfilingDb;

// GET /projects/:projectId
export async function getProjectSummary(req: Request, res: Response) {
  const { projectId } = req.params as { projectId: string };
  const project = await getProjectOrThrow(db, projectId);
  const versions = await listVersionsForProject(db, projectId);

  res.status(200).json({
    id: project.id,
    name: project.name,
    createdAt: project.createdAt,
    versionCount: versions.length,
    latestVersionNumber: versions[0]?.versionNumber ?? null,
  });
}

// GET /projects/:projectId/versions
export async function listVersions(req: Request, res: Response) {
  const { projectId } = req.params as { projectId: string };
  const versions = await listVersionsForProject(db, projectId);

  res.status(200).json({
    projectId,
    versions: versions.map((v) => ({
      id: v.id,
      versionNumber: v.versionNumber,
      label: v.label ?? null,
      status: v.status,
      createdAt: v.createdAt,
    })),
  });
}

// GET /projects/:projectId/versions/:versionId
export async function getVersionDetails(req: Request, res: Response) {
  const { projectId, versionId } = req.params as { projectId: string; versionId: string };
  const version = await getVersionScopedToProject(db, projectId, versionId);

  res.status(200).json({
    id: version.id,
    projectId: version.projectId,
    versionNumber: version.versionNumber,
    label: version.label ?? null,
    status: version.status,
    createdAt: version.createdAt,
  });
}

// GET /projects/:projectId/versions/:versionId/tables
export async function getTables(req: Request, res: Response) {
  const { projectId, versionId } = req.params as { projectId: string; versionId: string };
  const version = await getVersionScopedToProject(db, projectId, versionId);
  const tables = await getTablesWithColumns(db, projectId, versionId);

  res.status(200).json({
    versionId,
    profileMode: version.label?.startsWith("FAST PREVIEW") ? "fast" : "full",
    tables: tables.map((t) => ({
      id: t.id,
      tableName: t.tableName,
      originalFilename: t.originalFilename,
      rowCount: t.rowCount,
      columnCount: t.columnCount,
      columns: t.columns.map((c) => ({
        id: c.id,
        columnName: c.columnName,
        ordinalPosition: c.ordinalPosition,
        inferredType: c.inferredType,
        statistics: c.statistics
          ? {
              nullCount: c.statistics.nullCount,
              nullPercentage: c.statistics.nullPercentage,
              distinctCount: c.statistics.distinctCount,
              uniquenessRatio: c.statistics.uniquenessRatio,
            }
          : null,
      })),
    })),
  });
}

/** Parses a pagination query param to a positive integer, falling back to
 * `fallback` for anything missing, non-numeric, or non-positive — never
 * throws, since a malformed page param should just use the default
 * rather than 400 a read-only listing endpoint. */
function parsePositiveIntOr(value: unknown, fallback: number): number {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : fallback;
}

// GET /projects/:projectId/versions/:versionId/issues?page=&pageSize=
export async function getIssues(req: Request, res: Response) {
  const { projectId, versionId } = req.params as { projectId: string; versionId: string };
  const page = parsePositiveIntOr(req.query.page, 1);
  const pageSize = parsePositiveIntOr(req.query.pageSize, DEFAULT_PAGE_SIZE);
  const severityValue = typeof req.query.severity === "string" ? req.query.severity : "";
  const allowedSeverities = new Set(["critical", "high", "medium", "low"]);
  if (severityValue && !allowedSeverities.has(severityValue)) {
    res.status(400).json({
      error: { code: "VALIDATION_FAILED", message: "Severity must be critical, high, medium, or low." },
    });
    return;
  }
  const search = typeof req.query.search === "string" ? req.query.search.trim() : "";
  if (search.length > 120) {
    res.status(400).json({
      error: { code: "VALIDATION_FAILED", message: "Issue search text must be 120 characters or fewer." },
    });
    return;
  }

  const result = await getQualityIssuesPaged(
    db, projectId, versionId, page, pageSize, severityValue || undefined, search || undefined
  );

  res.status(200).json({
    versionId,
    page: result.page,
    pageSize: result.pageSize,
    totalCount: result.totalCount,
    totalCountAll: result.totalCountAll,
    totalPages: result.totalPages,
    severityCounts: result.severityCounts,
    issues: result.items.map((i) => ({
      id: i.id,
      tableId: i.tableId,
      tableName: i.tableName,
      columnId: i.columnId,
      columnName: i.columnName,
      issueType: i.issueType,
      dimension: i.dimension,
      severity: i.severity,
      title: i.title,
      description: i.description,
      affectedRows: i.affectedRows,
      totalRows: i.totalRows,
      affectedPercentage: i.affectedPercentage,
      examples: i.examples,
      evidence: i.evidence,
    })),
  });
}

// GET /projects/:projectId/versions/:versionId/relationships
export async function getVersionRelationships(req: Request, res: Response) {
  const { projectId, versionId } = req.params as { projectId: string; versionId: string };
  const version = await getVersionScopedToProject(db, projectId, versionId);
  const relationships = await getRelationships(db, projectId, versionId);
  const tables = await getTablesWithColumns(db, projectId, versionId);
  const manyToManyById = new Map<string, Record<string, unknown>>();
  for (const relationship of relationships) {
    const evidence = relationship.evidence;
    if (!evidence || typeof evidence !== "object" || Array.isArray(evidence)) continue;
    const groups = (evidence as Record<string, unknown>).many_to_many_groups;
    if (!Array.isArray(groups)) continue;
    for (const group of groups) {
      if (!group || typeof group !== "object" || Array.isArray(group)) continue;
      const record = group as Record<string, unknown>;
      if (typeof record.id === "string") manyToManyById.set(record.id, record);
    }
  }
  const manyToManyRelationships = [...manyToManyById.values()]
    .sort((a, b) => String(a.id).localeCompare(String(b.id)));
  const primaryKeyCandidates = tables.flatMap(table => table.columns.map(column => {
    const evidence = column.pkCandidateEvidence && typeof column.pkCandidateEvidence === "object"
      ? column.pkCandidateEvidence as Record<string, unknown>
      : {};
    return {
      tableName: table.tableName,
      columnName: column.columnName,
      candidateStatus: typeof evidence.candidate_status === "string"
        ? evidence.candidate_status
        : column.isPkCandidate ? "primary_key_candidate" : "not_evaluated",
      isPrimaryKeyCandidate: Boolean(column.isPkCandidate),
      isReferenceKeyCandidate: Boolean(evidence.is_reference_key_candidate),
      isSmallLookupCandidate: Boolean(evidence.is_small_lookup_candidate),
      reviewNotes: Array.isArray(evidence.review_notes) ? evidence.review_notes : [],
      confidence: column.pkConfidence === null || column.pkConfidence === undefined
        ? null
        : Number(column.pkConfidence),
      rejectionReasons: Array.isArray(evidence.rejection_reasons)
        ? evidence.rejection_reasons
        : [],
      evidence,
    };
  }));
  res.status(200).json({
    versionId,
    profileMode: version.label?.startsWith("FAST PREVIEW") ? "fast" : "full",
    tables: tables.map(t => ({
      id: t.id, tableName: t.tableName, rowCount: t.rowCount, columnCount: t.columnCount,
      columns: t.columns.map(c => ({
        id: c.id, columnName: c.columnName, inferredType: c.inferredType,
        isPkCandidate: c.isPkCandidate, pkConfidence: c.pkConfidence,
        pkCandidateEvidence: c.pkCandidateEvidence,
        nonMissingCount: c.statistics?.nonMissingCount ?? 0,
        nullCount: c.statistics?.nullCount ?? 0,
        emptyStringCount: c.statistics?.emptyStringCount ?? 0,
        whitespaceOnlyCount: c.statistics?.whitespaceOnlyCount ?? 0,
        distinctCount: c.statistics?.distinctCount ?? 0,
        uniquenessRatio: c.statistics?.uniquenessRatio ?? null,
      })),
    })),
    manyToManyRelationships,
    primaryKeyCandidates,
    relationships: relationships.map((r) => ({
      id: r.id, parentTable: r.parentTableName, parentColumn: r.parentColumnName,
      parentColumns: r.parentColumnNames, childTable: r.childTableName, childColumn: r.childColumnName,
      childColumns: r.childColumnNames,
      confidence: r.confidence, confidenceBand: r.confidenceBand, status: r.status,
      valueOverlap: r.valueOverlap, orphanCount: r.orphanCount,
      orphanPercentage: r.orphanPercentage, orphanExamples: r.orphanExamples, evidence: r.evidence,
      cardinality: (r.evidence as Record<string, unknown> | null)?.relationship_shape === "one_to_one"
        ? "one-to-one"
        : (r.evidence as Record<string, unknown> | null)?.relationship_shape === "one_to_many"
          ? "one-to-many"
          : "unknown",
    })),
  });
}


/**
 * POST /projects/:projectId/versions/:versionId/relationships/recompute
 * Rebuilds links from this version's saved CSV files without creating
 * another dataset version or rerunning row-level quality detectors.
 */
export async function rebuildVersionRelationships(req: Request, res: Response) {
  const { projectId, versionId } = req.params as { projectId: string; versionId: string };
  const version = await getVersionScopedToProject(db, projectId, versionId);
  if (version.status !== "ready") {
    res.status(409).json({ message: "Relationships can only be rebuilt for a completed dataset version." });
    return;
  }

  const tables = await getTablesWithColumns(db, projectId, versionId);
  const storageRoot = path.resolve(config.STORAGE_ROOT);
  const profilerTables = await Promise.all(tables.map(async (table) => {
    const storedPath = path.resolve(table.filePath);
    const relativePath = path.relative(storageRoot, storedPath);
    if (!relativePath || relativePath.startsWith("..") || path.isAbsolute(relativePath)) {
      throw new Error(`Stored CSV path for table "${table.tableName}" is outside the configured storage directory.`);
    }
    const csvContent = await readFile(storedPath, "utf8");
    return { tableName: table.tableName, csvContent };
  }));

  const result = await inferRelationshipsFromTables(profilerTables);
  await replaceVersionRelationships(db, { versionId, relationships: result.relationships });

  res.status(200).json({
    versionId,
    tableCount: result.tableCount,
    relationshipCount: result.relationships.length,
    manyToManyRelationships: result.manyToManyRelationships ?? [],
    primaryKeyCandidates: result.primaryKeyCandidates ?? [],
    message: result.relationships.length
      ? `Rebuilt ${result.relationships.length} relationship(s) from saved CSV files.`
      : "Rebuild completed. No relationships met the current confidence and containment thresholds.",
  });
}

// PATCH /projects/:projectId/versions/:versionId/relationships/:relationshipId/status
export async function updateVersionRelationshipStatus(req: Request, res: Response) {
  const { projectId, versionId, relationshipId } = req.params as {
    projectId: string; versionId: string; relationshipId: string;
  };
  const status = req.body?.status;
  if (status !== "confirmed" && status !== "rejected") {
    res.status(400).json({
      error: { code: "VALIDATION_FAILED", message: "Relationship status must be confirmed or rejected." },
    });
    return;
  }

  const version = await getVersionScopedToProject(db, projectId, versionId);
  if (version.status !== "ready") {
    res.status(409).json({
      error: { code: "VERSION_NOT_READY", message: "Relationships can only be reviewed on a completed dataset version." },
    });
    return;
  }

  const updated = await updateRelationshipReviewAndScore(db, {
    versionId,
    relationshipId,
    status,
  });
  if (!updated) {
    res.status(404).json({
      error: { code: "RELATIONSHIP_NOT_FOUND", message: "Relationship was not found in this dataset version." },
    });
    return;
  }

  res.status(200).json({ versionId, relationshipId, status, qualityScoreRefreshed: true });
}

// GET /projects/:projectId/versions/:versionId/quality-score
export async function getVersionQualityScore(req: Request, res: Response) {
  const { projectId, versionId } = req.params as { projectId: string; versionId: string };
  const score = await getQualityScore(db, projectId, versionId);

  if (!score) {
    res.status(200).json({ versionId, status: "not_computed", score: null });
    return;
  }

  res.status(200).json({
    versionId,
    status: "computed",
    score: {
      overallScore: score.overallScore,
      completeness: score.completeness,
      uniqueness: score.uniqueness,
      validity: score.validity,
      consistency: score.consistency,
      referentialIntegrity: score.referentialIntegrity, // null means N/A — never coerced to 0
      applicableDimensions: score.applicableDimensions,
      weightsUsed: score.weightsUsed,
      capApplied: score.capApplied,
      capReason: score.capReason,
      calculationBreakdown: score.calculationBreakdown,
      severityCounts: {
        critical: score.criticalCount,
        high: score.highCount,
        medium: score.mediumCount,
        low: score.lowCount,
      },
    },
  });
}
