import { logger } from "../logger.js";
import type { ProfilingDb } from "../repo/types.js";
import {
  findOrCreateProject,
  createVersionAndJob,
  createDatasetTables,
  persistProfilingOutcome,
  markVersionAndJobFailed,
} from "../repo/profilingRepo.js";
import { writeUploadedFiles } from "../storage/writeUploadedFiles.js";
import { profileTables } from "../modules/uploads/profilerClient.js";
import { groupFindingsIntoQualityIssues } from "../modules/uploads/issueAggregation.js";
import type { ValidatedFile } from "../modules/uploads/upload.validator.js";

export interface ProcessUploadInput {
  projectId?: string;
  ownerUserId?: string;
  profileMode?: "fast" | "full";
  validatedFiles: ValidatedFile[];
  /** Same order as validatedFiles — the caller (upload.controller.ts)
   * already relies on this exact guarantee when calling profileTables
   * directly; this service depends on the same invariant. */
  buffers: Buffer[];
}

export interface ProcessUploadResult {
  projectId: string;
  versionId: string;
  jobId: string;
  versionNumber: number;
  fileCount: number;
  files: ValidatedFile[];
  findingCount: number;
  issueCount: number;
  relationshipCount: number;
  primaryKeyCandidateCount: number;
  profileMode: "fast" | "full";
  sampleSizePerTable: number | null;
}

/**
 * The full pipeline this step implements:
 *
 *   validated files (already validated by the caller)
 *   -> find-or-create project
 *   -> create version + job                          (transaction 1)
 *   -> write raw files to disk (real file paths now exist)
 *   -> create table rows with those real paths        (transaction 2)
 *   -> call the real profiler over HTTP                (no transaction — external I/O)
 *   -> aggregate row-level findings into issue-level records
 *   -> persist columns/statistics/issues + mark succeeded (transaction 3)
 *
 * On any failure from directly after version/job creation onward, they are
 * marked failed (best-effort — see the catch block) and the original error
 * is re-thrown unchanged, so asyncHandler -> errorHandler still produces
 * the correct envelope/status code. A failure to RECORD the failure is
 * logged, never swallowed in place of the real error.
 */
export async function processUpload(
  db: ProfilingDb,
  input: ProcessUploadInput
): Promise<ProcessUploadResult> {
  const project = await findOrCreateProject(db, input.projectId, input.ownerUserId);
  const profileMode = input.profileMode ?? "full";
  const versionLabel = profileMode === "fast"
    ? "FAST PREVIEW · SAMPLED (up to 5,000 rows/table)"
    : "FULL ANALYSIS";
  const { versionId, jobId, versionNumber } = await createVersionAndJob(db, {
    projectId: project.id,
    label: versionLabel,
  });

  try {
    const written = await writeUploadedFiles(
      project.id,
      versionId,
      input.validatedFiles.map((f, i) => ({ tableName: f.tableName, buffer: input.buffers[i]! }))
    );
    const filePathByTable = Object.fromEntries(written.map((w) => [w.tableName, w.filePath]));
    logger.info({ versionId, fileCount: written.length }, "Uploaded files written to disk");

    const { tableIdByName } = await createDatasetTables(db, {
      versionId,
      tables: input.validatedFiles.map((f) => ({
        tableName: f.tableName,
        normalizedName: f.normalizedName,
        originalFilename: f.originalFilename,
        filePath: filePathByTable[f.tableName]!,
        rowCount: f.rowCount,
        columnCount: f.columnNames.length,
        fileSizeBytes: BigInt(f.sizeBytes),
        checksum: f.checksumSha256,
      })),
    });

    const tablePayloads = input.validatedFiles.map((f, i) => ({
      tableName: f.tableName,
      csvContent: input.buffers[i]!.toString("utf8"),
    }));
    const profilingResult = await profileTables(tablePayloads, profileMode);

    const tableRowCounts = Object.fromEntries(input.validatedFiles.map((f) => [f.tableName, f.rowCount]));
    // New Python profiler responses already contain exact, compact issue
    // aggregates. Fall back to row-level aggregation for legacy responses.
    const aggregatedIssues = profilingResult.aggregatedIssues !== undefined
      ? profilingResult.aggregatedIssues
      : groupFindingsIntoQualityIssues(profilingResult.findings, tableRowCounts);

    await persistProfilingOutcome(db, {
      versionId,
      jobId,
      tableIdByName,
      tableProfiles: profilingResult.tables,
      aggregatedIssues,
      relationships: profilingResult.relationships,
      primaryKeyCandidates: profilingResult.primaryKeyCandidates ?? [],
    });

    return {
      projectId: project.id,
      versionId,
      jobId,
      versionNumber,
      fileCount: input.validatedFiles.length,
      files: input.validatedFiles,
      findingCount: profilingResult.findingCount,
      issueCount: aggregatedIssues.length,
      relationshipCount: profilingResult.relationships.length,
      primaryKeyCandidateCount: (profilingResult.primaryKeyCandidates ?? []).filter(candidate => candidate.is_primary_key_candidate).length,
      profileMode: profilingResult.profileMode ?? profileMode,
      sampleSizePerTable: profilingResult.sampleSizePerTable ?? null,
    };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    try {
      await markVersionAndJobFailed(db, { versionId, jobId, errorMessage: message });
    } catch (markFailedErr) {
      logger.error(
        { versionId, jobId, markFailedErr },
        "Failed to mark version/job as failed after a pipeline error — the original error is still being re-thrown"
      );
    }
    throw err;
  }
}
