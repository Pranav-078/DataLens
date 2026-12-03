import { Errors } from "../errors/AppError.js";
import type {
  ProfilingDb,
  CreateDatasetTableInput,
  CreateQualityIssueInput,
  CreateInferredRelationshipInput,
  CreateQualityScoreInput,
  PrimaryKeyCandidateInput,
} from "./types.js";
import type { TableProfileSummary, ProfileRelationship } from "../modules/uploads/profilerClient.js";
import type { AggregatedQualityIssue } from "../modules/uploads/issueAggregation.js";
import { computeQualityScore } from "../modules/quality/qualityScore.js";

/**
 * Finds a project by ID if one was supplied, or creates a new one.
 *
 * There is no Projects CRUD API in this codebase yet — building one is
 * out of scope for the profiling persistence pipeline this repo serves.
 * This is the agreed, documented behavior instead: an upload with no
 * projectId gets a fresh, auto-named project; an upload with a projectId
 * that doesn't exist is a real error (PROJECT_NOT_FOUND), not silently
 * auto-created, since silently creating a project under an ID the caller
 * explicitly specified would hide a real mistake on their end.
 */
export async function findOrCreateProject(db: ProfilingDb, projectId?: string, ownerUserId?: string) {
  if (!projectId) {
    return db.project.create({
      data: {
        name: `Upload ${new Date().toISOString()}`,
        ...(ownerUserId ? { ownerUserId } : {}),
      },
    });
  }
  const project = await db.project.findUnique({ where: { id: projectId } });
  if (!project) {
    throw Errors.projectNotFound(projectId);
  }
  return project;
}

export interface TableToCreate {
  tableName: string;
  normalizedName: string;
  originalFilename: string;
  filePath: string;
  rowCount: number;
  columnCount: number;
  fileSizeBytes: bigint;
  checksum: string;
}

/**
 * Creates the DatasetVersion and its Job in one transaction. Deliberately
 * NOT bundled with DatasetTable creation: a table's file_path (NOT NULL in
 * the schema) can only be computed once versionId exists (see
 * storage/paths.ts's rawFilePath, which takes versionId as an input) —
 * so the real sequence has to be version+job first, then write files to
 * disk, then create table rows with their real paths already known. See
 * createDatasetTables below for the second half.
 */
export async function createVersionAndJob(
  db: ProfilingDb,
  params: { projectId: string; label?: string | null }
): Promise<{ versionId: string; jobId: string; versionNumber: number }> {
  return db.$transaction(async (tx) => {
    const latest = await tx.datasetVersion.findFirst({
      where: { projectId: params.projectId },
      orderBy: { versionNumber: "desc" },
    });
    const versionNumber = (latest?.versionNumber ?? 0) + 1;

    const version = await tx.datasetVersion.create({
      data: {
        projectId: params.projectId,
        versionNumber,
        status: "profiling",
        ...(params.label ? { label: params.label } : {}),
      },
    });

    const job = await tx.job.create({
      data: {
        projectId: params.projectId,
        versionId: version.id,
        jobType: "profile_version",
        status: "running",
        startedAt: new Date(),
      },
    });

    return { versionId: version.id, jobId: job.id, versionNumber };
  });
}

/**
 * Creates one DatasetTable row per uploaded file, once real on-disk file
 * paths are known (see createVersionAndJob's docstring for why this can't
 * happen earlier). Still one transaction: either every table row for this
 * version commits, or none do.
 */
export async function createDatasetTables(
  db: ProfilingDb,
  params: { versionId: string; tables: TableToCreate[] }
): Promise<{ tableIdByName: Record<string, string> }> {
  return db.$transaction(async (tx) => {
    const tableIdByName: Record<string, string> = {};
    for (const table of params.tables) {
      const input: CreateDatasetTableInput = {
        versionId: params.versionId,
        tableName: table.tableName,
        normalizedName: table.normalizedName,
        originalFilename: table.originalFilename,
        filePath: table.filePath,
        rowCount: table.rowCount,
        columnCount: table.columnCount,
        fileSizeBytes: table.fileSizeBytes,
        checksum: table.checksum,
      };
      const created = await tx.datasetTable.create({ data: input });
      tableIdByName[table.tableName] = created.id;
    }
    return { tableIdByName };
  });
}

/**
 * Persists the real profiling outcome — columns, column statistics, and
 * aggregated quality issues — and marks the version/job as succeeded, all
 * in one transaction. Atomic for the same reason as above: a version
 * marked "ready" must actually have its columns/issues committed, not be
 * ready in name only because the process died partway through writing them.
 */
export async function persistProfilingOutcome(
  db: ProfilingDb,
  params: {
    versionId: string;
    jobId: string;
    tableIdByName: Record<string, string>;
    tableProfiles: TableProfileSummary[];
    aggregatedIssues: AggregatedQualityIssue[];
    relationships: ProfileRelationship[];
    primaryKeyCandidates?: PrimaryKeyCandidateInput[];
  }
): Promise<void> {
  await db.$transaction(async (tx) => {
    // Columns + statistics, from Phase 1's own computed per-column profile.
    const columnIdByTableAndName: Record<string, string> = {};
    const primaryKeyCandidateByColumn = new Map(
      (params.primaryKeyCandidates ?? []).map(candidate => [
        `${candidate.table_name}\u0000${candidate.column_name}`,
        candidate,
      ])
    );
    for (const table of params.tableProfiles) {
      const tableId = params.tableIdByName[table.tableName];
      if (!tableId) continue; // defensive: a table Python profiled that Node didn't create a row for

      let ordinal = 0;
      for (const col of table.columns) {
        const primaryKeyCandidate = primaryKeyCandidateByColumn.get(
          `${table.tableName}\u0000${col.columnName}`
        );
        const column = await tx.datasetColumn.create({
          data: {
            tableId,
            columnName: col.columnName,
            ordinalPosition: ordinal++,
            inferredType: col.inferredType,
            isPkCandidate: primaryKeyCandidate?.is_primary_key_candidate ?? false,
            pkConfidence: primaryKeyCandidate?.confidence ?? null,
            pkCandidateEvidence: primaryKeyCandidate ? { ...primaryKeyCandidate } : undefined,
          },
        });
        columnIdByTableAndName[`${table.tableName}\u0000${col.columnName}`] = column.id;

        // uniquenessRatio can be null (Phase 1 reports this when a column
        // has zero non-null values — see profile_tables.py) — statistics
        // are only written when there's a real ratio to store, since
        // ColumnStatistics.uniquenessRatio is NOT NULL in the schema.
        if (col.uniquenessRatio !== null) {
          await tx.columnStatistics.create({
            data: {
              columnId: column.id,
              nullCount: col.nullCount,
              nonMissingCount: col.nonNullCount ?? 0,
              emptyStringCount: col.emptyStringCount ?? 0,
              whitespaceOnlyCount: col.whitespaceOnlyCount ?? 0,
              nullPercentage: col.nullPercentage,
              distinctCount: col.distinctCount,
              uniquenessRatio: col.uniquenessRatio,
            },
          });
        }
      }
    }

    // Aggregated quality issues.
    for (const issue of params.aggregatedIssues) {
      const tableId = params.tableIdByName[issue.tableName] ?? null;
      const columnId = issue.columnName
        ? columnIdByTableAndName[`${issue.tableName}\u0000${issue.columnName}`] ?? null
        : null;

      const input: CreateQualityIssueInput = {
        versionId: params.versionId,
        tableId,
        columnId,
        issueType: issue.issueType,
        dimension: issue.dimension,
        severity: issue.severity,
        title: issue.title,
        description: issue.description,
        affectedRows: issue.affectedRows,
        totalRows: issue.totalRows,
        affectedPercentage: issue.affectedPercentage,
        examples: issue.examples,
        evidence: issue.evidence,
        fingerprint: issue.fingerprint,
      };
      await tx.qualityIssue.create({ data: input });
    }

    // Relationships — resolved via the SAME tableIdByName / columnIdByTableAndName
    // maps just built above for columns, not a second lookup pass.
    for (const rel of params.relationships) {
      const parentTableId = params.tableIdByName[rel.parent_table];
      const childTableId = params.tableIdByName[rel.child_table];
      // Preserve the established defensive behavior for unknown tables.
      if (!parentTableId || !childTableId) continue;
      const parentColumnNames = rel.parent_columns?.length ? rel.parent_columns : [rel.parent_column];
      const childColumnNames = rel.child_columns?.length ? rel.child_columns : [rel.child_column];
      const parentColumnIds = parentColumnNames.map((name) => {
        const id = columnIdByTableAndName[rel.parent_table + "\u0000" + name];
        if (!id) throw new Error("Missing parent column metadata: " + rel.parent_table + "." + name);
        return id;
      });
      const childColumnIds = childColumnNames.map((name) => {
        const id = columnIdByTableAndName[rel.child_table + "\u0000" + name];
        if (!id) throw new Error("Missing child column metadata: " + rel.child_table + "." + name);
        return id;
      });
      const parentColumnId = parentColumnIds[0];
      const childColumnId = childColumnIds[0];

      // Singular IDs remain the first ordered components for legacy readers;
      // JSON arrays persist the full composite mapping.
      if (!parentTableId || !childTableId || !parentColumnId || !childColumnId) {
        throw new Error("Cannot persist relationship with incomplete metadata: " + rel.parent_table + " -> " + rel.child_table);
      }

      const input: CreateInferredRelationshipInput = {
        versionId: params.versionId,
        parentTableId,
        parentColumnId,
        childTableId,
        childColumnId,
        parentColumnIds,
        childColumnIds,
        confidence: rel.confidence,
        confidenceBand: rel.confidence_band,
        status: rel.status,
        valueOverlap: rel.value_overlap,
        orphanCount: rel.orphan_count,
        orphanPercentage: rel.orphan_percentage,
        orphanExamples: rel.orphan_examples,
        evidence: rel.evidence,
      };
      await tx.inferredRelationship.create({ data: input });
    }

    // Quality score — computed purely from the SAME aggregatedIssues and
    // relationships already used above (see modules/quality/qualityScore.ts).
    // No CSV reload, no second profiler call, no re-derivation of anything
    // already computed earlier in this request.
    const score = computeQualityScore(params.aggregatedIssues, params.relationships);
    const scoreInput: CreateQualityScoreInput = {
      versionId: params.versionId,
      overallScore: score.overallScore,
      completeness: score.completeness,
      uniqueness: score.uniqueness,
      validity: score.validity,
      consistency: score.consistency,
      referentialIntegrity: score.referentialIntegrity,
      applicableDimensions: score.applicableDimensions,
      weightsUsed: score.weightsUsed,
      capApplied: score.capApplied,
      capReason: score.capReason,
      calculationBreakdown: score.calculationBreakdown,
      criticalCount: score.criticalCount,
      highCount: score.highCount,
      mediumCount: score.mediumCount,
      lowCount: score.lowCount,
    };
    await tx.qualityScore.create({ data: scoreInput });

    await tx.datasetVersion.update({ where: { id: params.versionId }, data: { status: "ready" } });
    await tx.job.update({
      where: { id: params.jobId },
      data: { status: "succeeded", progressPercent: 100, finishedAt: new Date() },
    });
  });
}

/**
 * Atomically replaces a version's inferred relationships and refreshes
 * its referential-integrity score. The saved CSV files are read and inferred
 * by the controller before this persistence-only operation.
 */
export async function replaceVersionRelationships(
  db: ProfilingDb,
  params: { versionId: string; relationships: ProfileRelationship[] }
): Promise<void> {
  await db.$transaction(async (tx) => {
    const tables = await tx.datasetTable.findMany({ where: { versionId: params.versionId } });
    const tableIdByName = new Map(tables.map((table) => [table.tableName, table.id]));
    const tableIds = tables.map((table) => table.id);
    const columns = tableIds.length
      ? await tx.datasetColumn.findMany({ where: { tableId: { in: tableIds } } })
      : [];
    const tableNameById = new Map(tables.map((table) => [table.id, table.tableName]));
    const columnNameById = new Map(columns.map((column) => [column.id, column.columnName]));
    const columnIdByTableAndName = new Map<string, string>();
    for (const column of columns) {
      const tableName = tableNameById.get(column.tableId);
      if (tableName) columnIdByTableAndName.set(`${tableName}\u0000${column.columnName}`, column.id);
    }

    // Preserve human review decisions when a relationship is recomputed.
    // The relationship identity is its directed table/column pair; scores
    // and evidence are refreshed, but confirmed/rejected status is user data.
    const previousRelationships = await tx.inferredRelationship.findMany({
      where: { versionId: params.versionId },
    });
    const relationshipIdentity = (
      parentTableId: string,
      parentColumnIds: string[],
      childTableId: string,
      childColumnIds: string[],
    ) => [parentTableId, parentColumnIds.join("\u0001"), childTableId, childColumnIds.join("\u0001")].join("\u0000");
    const reviewedStatusByKey = new Map<string, string>(
      previousRelationships
        .filter((rel) => rel.status === "confirmed" || rel.status === "rejected")
        .map((rel) => [
          relationshipIdentity(
            rel.parentTableId,
            rel.parentColumnIds?.length ? rel.parentColumnIds : [rel.parentColumnId],
            rel.childTableId,
            rel.childColumnIds?.length ? rel.childColumnIds : [rel.childColumnId],
          ),
          rel.status,
        ] as const)
    );

    await tx.inferredRelationship.deleteMany({ where: { versionId: params.versionId } });
    const relationshipsForScoring: ProfileRelationship[] = [];
    for (const rel of params.relationships) {
      const parentTableId = tableIdByName.get(rel.parent_table);
      const childTableId = tableIdByName.get(rel.child_table);
      const parentColumnNames = rel.parent_columns?.length ? rel.parent_columns : [rel.parent_column];
      const childColumnNames = rel.child_columns?.length ? rel.child_columns : [rel.child_column];
      const parentColumnIds = parentColumnNames.map((name) => {
        const id = columnIdByTableAndName.get(rel.parent_table + "\u0000" + name);
        if (!id) throw new Error("Cannot persist inferred relationship: missing parent column " + rel.parent_table + "." + name);
        return id;
      });
      const childColumnIds = childColumnNames.map((name) => {
        const id = columnIdByTableAndName.get(rel.child_table + "\u0000" + name);
        if (!id) throw new Error("Cannot persist inferred relationship: missing child column " + rel.child_table + "." + name);
        return id;
      });
      const parentColumnId = parentColumnIds[0];
      const childColumnId = childColumnIds[0];
      if (!parentTableId || !childTableId || !parentColumnId || !childColumnId) {
        throw new Error("Cannot persist inferred relationship " + rel.parent_table + " -> " + rel.child_table + ": table or column metadata is missing");
      }
      const input: CreateInferredRelationshipInput = {
        versionId: params.versionId,
        parentTableId,
        parentColumnId,
        childTableId,
        childColumnId,
        parentColumnIds,
        childColumnIds,
        confidence: rel.confidence,
        confidenceBand: rel.confidence_band,
        status: reviewedStatusByKey.get(
          relationshipIdentity(parentTableId, parentColumnIds, childTableId, childColumnIds)
        ) ?? rel.status,
        valueOverlap: rel.value_overlap,
        orphanCount: rel.orphan_count,
        orphanPercentage: rel.orphan_percentage,
        orphanExamples: rel.orphan_examples,
        evidence: rel.evidence,
      };
      await tx.inferredRelationship.create({ data: input });
      relationshipsForScoring.push({ ...rel, status: input.status });
    }

    const issueCount = await tx.qualityIssue.count({ where: { versionId: params.versionId } });
    const issueRows = issueCount > 0
      ? await tx.qualityIssue.findMany({
          where: { versionId: params.versionId },
          skip: 0,
          take: issueCount,
          orderBy: { createdAt: "desc" },
        })
      : [];
    const issues: AggregatedQualityIssue[] = issueRows.map((issue) => ({
      tableName: issue.tableId ? tableNameById.get(issue.tableId) ?? "" : "",
      columnName: issue.columnId ? columnNameById.get(issue.columnId) ?? null : null,
      issueType: issue.issueType,
      dimension: issue.dimension,
      severity: issue.severity as AggregatedQualityIssue["severity"],
      title: issue.title,
      description: issue.description,
      affectedRows: issue.affectedRows,
      totalRows: issue.totalRows,
      affectedPercentage: issue.affectedPercentage,
      examples: issue.examples,
      evidence: issue.evidence,
      fingerprint: issue.fingerprint,
    }));
    const score = computeQualityScore(issues, relationshipsForScoring);
    const scoreData = {
      overallScore: score.overallScore,
      completeness: score.completeness,
      uniqueness: score.uniqueness,
      validity: score.validity,
      consistency: score.consistency,
      referentialIntegrity: score.referentialIntegrity,
      applicableDimensions: score.applicableDimensions,
      weightsUsed: score.weightsUsed,
      capApplied: score.capApplied,
      capReason: score.capReason,
      calculationBreakdown: score.calculationBreakdown,
      criticalCount: score.criticalCount,
      highCount: score.highCount,
      mediumCount: score.mediumCount,
      lowCount: score.lowCount,
    };
    const existingScore = await tx.qualityScore.findUnique({ where: { versionId: params.versionId } });
    if (existingScore) {
      await tx.qualityScore.update({ where: { versionId: params.versionId }, data: scoreData });
    } else {
      await tx.qualityScore.create({ data: { versionId: params.versionId, ...scoreData } });
    }
  });
}

/**
 * Saves a human relationship review and refreshes the version quality score
 * in one transaction. A rejected candidate is excluded from referential
 * integrity scoring; a confirmed candidate remains included.
 */
export async function updateRelationshipReviewAndScore(
  db: ProfilingDb,
  params: { versionId: string; relationshipId: string; status: "confirmed" | "rejected" }
): Promise<boolean> {
  return db.$transaction(async (tx) => {
    const updated = await tx.inferredRelationship.updateMany({
      where: { id: params.relationshipId, versionId: params.versionId },
      data: { status: params.status },
    });
    if (updated.count === 0) return false;

    const tables = await tx.datasetTable.findMany({ where: { versionId: params.versionId } });
    const tableNameById = new Map(tables.map((table) => [table.id, table.tableName]));
    const tableIds = tables.map((table) => table.id);
    const columns = tableIds.length
      ? await tx.datasetColumn.findMany({ where: { tableId: { in: tableIds } } })
      : [];
    const columnNameById = new Map(columns.map((column) => [column.id, column.columnName]));

    const [relationshipRows, issueCount] = await Promise.all([
      tx.inferredRelationship.findMany({ where: { versionId: params.versionId } }),
      tx.qualityIssue.count({ where: { versionId: params.versionId } }),
    ]);
    const issueRows = issueCount > 0
      ? await tx.qualityIssue.findMany({
          where: { versionId: params.versionId },
          skip: 0,
          take: issueCount,
          orderBy: { createdAt: "desc" },
        })
      : [];

    const issues: AggregatedQualityIssue[] = issueRows.map((issue) => ({
      tableName: issue.tableId ? tableNameById.get(issue.tableId) ?? "" : "",
      columnName: issue.columnId ? columnNameById.get(issue.columnId) ?? null : null,
      issueType: issue.issueType,
      dimension: issue.dimension,
      severity: issue.severity as AggregatedQualityIssue["severity"],
      title: issue.title,
      description: issue.description,
      affectedRows: issue.affectedRows,
      totalRows: issue.totalRows,
      affectedPercentage: issue.affectedPercentage,
      examples: issue.examples,
      evidence: issue.evidence,
      fingerprint: issue.fingerprint,
    }));

    const relationships: ProfileRelationship[] = relationshipRows.map((rel) => {
      const parentTable = tableNameById.get(rel.parentTableId);
      const childTable = tableNameById.get(rel.childTableId);
      const parentColumn = columnNameById.get(rel.parentColumnId);
      const childColumn = columnNameById.get(rel.childColumnId);
      if (!parentTable || !childTable || !parentColumn || !childColumn) {
        throw new Error("Cannot refresh quality score: relationship metadata is incomplete.");
      }
      return {
        parent_table: parentTable,
        parent_column: parentColumn,
        child_table: childTable,
        child_column: childColumn,
        confidence: Number(rel.confidence),
        confidence_band: rel.confidenceBand,
        status: rel.status,
        value_overlap: Number(rel.valueOverlap),
        orphan_count: rel.orphanCount,
        orphan_percentage: Number(rel.orphanPercentage),
        orphan_examples: rel.orphanExamples,
        evidence: rel.evidence,
      };
    });

    const score = computeQualityScore(issues, relationships);
    const scoreData = {
      overallScore: score.overallScore,
      completeness: score.completeness,
      uniqueness: score.uniqueness,
      validity: score.validity,
      consistency: score.consistency,
      referentialIntegrity: score.referentialIntegrity,
      applicableDimensions: score.applicableDimensions,
      weightsUsed: score.weightsUsed,
      capApplied: score.capApplied,
      capReason: score.capReason,
      calculationBreakdown: score.calculationBreakdown,
      criticalCount: score.criticalCount,
      highCount: score.highCount,
      mediumCount: score.mediumCount,
      lowCount: score.lowCount,
    };
    const existingScore = await tx.qualityScore.findUnique({ where: { versionId: params.versionId } });
    if (existingScore) {
      await tx.qualityScore.update({ where: { versionId: params.versionId }, data: scoreData });
    } else {
      await tx.qualityScore.create({ data: { versionId: params.versionId, ...scoreData } });
    }
    return true;
  });
}

/**
 * Marks a version/job as failed. Called from the service's catch block
 * after something in the pipeline threw — deliberately its own small
 * transaction (version + job move to failed together), separate from
 * whatever transaction was in flight when the failure happened, since
 * that one either already rolled back or never started.
 *
 * This function is explicitly the mechanism that prevents the "orphaned/
 * inconsistent Job or DatasetVersion state" this step's requirements
 * warn about: without it, a profiler failure would leave a version stuck
 * at status="profiling" and a job stuck at status="running" forever.
 */
export async function markVersionAndJobFailed(
  db: ProfilingDb,
  params: { versionId: string; jobId: string; errorMessage: string }
): Promise<void> {
  await db.$transaction(async (tx) => {
    await tx.datasetVersion.update({ where: { id: params.versionId }, data: { status: "failed" } });
    await tx.job.update({
      where: { id: params.jobId },
      data: { status: "failed", errorMessage: params.errorMessage, finishedAt: new Date() },
    });
  });
}
