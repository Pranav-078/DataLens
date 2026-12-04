import { config } from "../../config.js";
import { AppError, Errors } from "../../errors/AppError.js";
import { ErrorCode } from "../../errors/errorCodes.js";
import { logger } from "../../logger.js";

export type ImageAnalysisResult = {
  status: "analyzed";
  image_count: number;
  valid_image_count: number;
  corrupted_image_count: number;
  exact_duplicate_count: number;
  issue_count: number;
  issue_counts: Record<string, number>;
  assets: Array<Record<string, unknown>>;
  exact_duplicate_groups: Array<{
    sha256: string;
    files: Array<{ filename: string; size_bytes: number }>;
    count: number;
    redundant_count: number;
    recommended_keep: string;
  }>;
  issues: Array<Record<string, unknown>>;
  visually_similar_pairs: Array<Record<string, unknown>>;
  settings: Record<string, unknown>;
  notes: string[];
};

function isImageAnalysisResult(value: unknown): value is ImageAnalysisResult {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return (
    v.status === "analyzed" &&
    typeof v.image_count === "number" &&
    typeof v.valid_image_count === "number" &&
    typeof v.corrupted_image_count === "number" &&
    typeof v.exact_duplicate_count === "number" &&
    typeof v.issue_count === "number" &&
    typeof v.issue_counts === "object" &&
    v.issue_counts !== null &&
    Array.isArray(v.assets) &&
    Array.isArray(v.exact_duplicate_groups) &&
    Array.isArray(v.issues) &&
    Array.isArray(v.visually_similar_pairs) &&
    Array.isArray(v.notes)
  );
}

function createArchiveForm(buffer: Buffer, filename: string): FormData {
  const form = new FormData();
  form.append("file", new Blob([new Uint8Array(buffer)], { type: "application/zip" }), filename);
  return form;
}

/**
 * The image service can take several minutes for large, bounded archives.
 * Keep its timeout active until the caller has consumed and validated the
 * complete response body: fetch() resolves when headers arrive, not when the
 * JSON/ZIP payload has finished downloading.
 */
async function requestProfiler<T>(
  endpoint: string,
  form: FormData,
  consume: (response: Response, signal: AbortSignal) => Promise<T>
): Promise<T> {
  const timeoutMs = Math.max(config.PROFILER_TIMEOUT_MS, 300_000);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);

  try {
    let response: Response;
    try {
      response = await fetch(`${config.PROFILER_BASE_URL}${endpoint}`, {
        method: "POST",
        body: form,
        signal: controller.signal,
      });
    } catch (err) {
      if (controller.signal.aborted || (err instanceof Error && err.name === "AbortError")) {
        throw Errors.profilerTimeout(timeoutMs, err);
      }
      throw Errors.profilerUnavailable(err);
    }

    try {
      return await consume(response, controller.signal);
    } catch (err) {
      if (controller.signal.aborted || (err instanceof Error && err.name === "AbortError")) {
        throw Errors.profilerTimeout(timeoutMs, err);
      }
      throw err;
    }
  } finally {
    clearTimeout(timeout);
  }
}

async function readError(response: Response, signal: AbortSignal): Promise<string> {
  let body: unknown;
  try {
    body = await response.json();
  } catch (err) {
    if (signal.aborted || (err instanceof Error && err.name === "AbortError")) throw err;
    logger.warn({ err }, "Image profiler returned a non-JSON error response");
    body = null;
  }
  if (body && typeof body === "object" && "detail" in body) {
    return String((body as { detail: unknown }).detail);
  }
  return `upstream returned ${response.status}`;
}

export async function profileImageArchive(
  buffer: Buffer,
  filename: string
): Promise<ImageAnalysisResult> {
  return requestProfiler(
    "/internal/profile/images",
    createArchiveForm(buffer, filename),
    async (response, signal) => {
      if (response.status === 501) throw Errors.profilerNotImplemented();
      if (response.status >= 500) throw Errors.profilerError(response.status);
      if (!response.ok) throw Errors.profilerBadResponse(await readError(response, signal));

      let body: unknown;
      try {
        body = await response.json();
      } catch (err) {
        if (signal.aborted || (err instanceof Error && err.name === "AbortError")) throw err;
        logger.warn({ err }, "Image profiler returned invalid JSON");
        body = null;
      }
      if (!isImageAnalysisResult(body)) {
        logger.warn({ body }, "Image profiler returned an unexpected analysis response");
        throw Errors.profilerBadResponse("Image-analysis response did not match its contract.");
      }
      return body;
    }
  );
}

export async function cleanImageArchive(
  buffer: Buffer,
  filename: string,
  removePaths: string[]
): Promise<Buffer> {
  return requestProfiler(
    "/internal/profile/images/clean",
    (() => {
      const form = createArchiveForm(buffer, filename);
      form.append("remove_paths", JSON.stringify(removePaths));
      return form;
    })(),
    async (response, signal) => {
      if (response.status === 501) throw Errors.profilerNotImplemented();
      if (response.status >= 500) throw Errors.profilerError(response.status);
      if (!response.ok) throw Errors.profilerBadResponse(await readError(response, signal));

      const contentType = response.headers.get("content-type") || "";
      if (!contentType.toLowerCase().includes("application/zip")) {
        throw Errors.profilerBadResponse("Cleaned archive response was not a ZIP file.");
      }

      const bytes = Buffer.from(await response.arrayBuffer());
      if (bytes.length === 0) {
        throw new AppError(ErrorCode.PROFILER_BAD_RESPONSE, "The image service returned an empty cleaned archive.");
      }
      return bytes;
    }
  );
}
