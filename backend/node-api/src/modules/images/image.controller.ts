import type { NextFunction, Request, Response } from "express";
import multer from "multer";
import { config } from "../../config.js";
import { AppError, Errors } from "../../errors/AppError.js";
import { ErrorCode } from "../../errors/errorCodes.js";
import { cleanImageArchive, profileImageArchive } from "./imageProfilerClient.js";

const upload = multer({
  storage: multer.memoryStorage(),
  limits: {
    fileSize: Math.min(config.MAX_FILE_SIZE_BYTES, 50 * 1024 * 1024),
    files: 1,
    fields: 1,
    fieldSize: 32 * 1024,
  },
});

export function imageArchiveUpload(req: Request, res: Response, next: NextFunction): void {
  upload.single("archive")(req, res, (err: unknown) => {
    if (err instanceof multer.MulterError) {
      if (err.code === "LIMIT_FILE_SIZE") {
        next(Errors.fileTooLarge(
          "image archive",
          Math.min(config.MAX_FILE_SIZE_BYTES, 50 * 1024 * 1024) + 1,
          Math.min(config.MAX_FILE_SIZE_BYTES, 50 * 1024 * 1024)
        ));
        return;
      }
      next(new AppError(
        ErrorCode.VALIDATION_FAILED,
        "Upload exactly one ZIP archive in the 'archive' field and only the supported removal field."
      ));
      return;
    }
    next(err);
  });
}

function getArchive(req: Request): { buffer: Buffer; filename: string } {
  const file = req.file;
  if (!file) {
    throw new AppError(ErrorCode.VALIDATION_FAILED, "Choose one ZIP archive containing images.");
  }
  if (!file.originalname.toLowerCase().endsWith(".zip")) {
    throw new AppError(ErrorCode.UNSUPPORTED_FILE_TYPE, "Only .zip archives are accepted for image analysis.");
  }
  if (file.size === 0) throw Errors.emptyFile(file.originalname);

  const signature = file.buffer.subarray(0, 4).toString("hex").toLowerCase();
  const validZipSignatures = new Set(["504b0304", "504b0506", "504b0708"]);
  if (!validZipSignatures.has(signature)) {
    throw new AppError(ErrorCode.VALIDATION_FAILED, "The uploaded file is not a valid ZIP archive.");
  }
  return { buffer: file.buffer, filename: file.originalname };
}

export async function postAnalyzeImages(req: Request, res: Response): Promise<void> {
  const { buffer, filename } = getArchive(req);
  const result = await profileImageArchive(buffer, filename);
  res.status(200).json(result);
}

export async function postCleanImages(req: Request, res: Response): Promise<void> {
  const { buffer, filename } = getArchive(req);
  const allowedFields = Object.keys(req.body ?? {});
  if (allowedFields.some((field) => field !== "removePaths")) {
    throw new AppError(ErrorCode.VALIDATION_FAILED, "Unexpected field in image-cleaning request.");
  }

  let removePaths: unknown;
  try {
    removePaths = JSON.parse(req.body?.removePaths ?? "");
  } catch {
    throw new AppError(ErrorCode.VALIDATION_FAILED, "removePaths must be a JSON array of archive paths.");
  }
  if (
    !Array.isArray(removePaths) ||
    removePaths.length < 1 ||
    removePaths.length > 500 ||
    !removePaths.every((path) => typeof path === "string" && path.length > 0 && path.length <= 1024)
  ) {
    throw new AppError(ErrorCode.VALIDATION_FAILED, "Select between 1 and 500 valid duplicate file paths.");
  }
  if (new Set(removePaths).size !== removePaths.length) {
    throw new AppError(ErrorCode.VALIDATION_FAILED, "The removal selection contains duplicate paths.");
  }

  const cleaned = await cleanImageArchive(buffer, filename, removePaths as string[]);
  res.status(200);
  res.setHeader("Content-Type", "application/zip");
  res.setHeader("Content-Disposition", 'attachment; filename="datalens-cleaned-images.zip"');
  res.setHeader("Content-Length", String(cleaned.length));
  res.send(cleaned);
}
