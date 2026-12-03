import { Router } from "express";
import { asyncHandler } from "../../middleware/asyncHandler.js";
import {
  imageArchiveUpload,
  postAnalyzeImages,
  postCleanImages,
} from "./image.controller.js";

export const imagesRouter = Router();

imagesRouter.post(
  "/images/analyze",
  imageArchiveUpload,
  asyncHandler(postAnalyzeImages)
);

imagesRouter.post(
  "/images/clean",
  imageArchiveUpload,
  asyncHandler(postCleanImages)
);
