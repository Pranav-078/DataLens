from __future__ import annotations

import json

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app.image_analysis.analyzer import ImageArchiveError, analyze_zip, clean_zip

router = APIRouter(prefix="/internal/profile/images", tags=["internal"])


@router.post("")
async def profile_images(
    file: UploadFile = File(...),
    min_width: int = Query(640, ge=1, le=10000),
    min_height: int = Query(480, ge=1, le=10000),
    blur_threshold: float = Query(80.0, ge=0, le=10000),
    hash_distance: int = Query(5, ge=0, le=16),
):
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=415, detail="Upload one ZIP archive containing images.")
    try:
        raw = await file.read(50 * 1024 * 1024 + 1)
        return analyze_zip(raw, min_width, min_height, blur_threshold, hash_distance)
    except ImageArchiveError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        await file.close()


@router.post("/clean")
async def clean_image_archive(
    file: UploadFile = File(...),
    remove_paths: str = Form(...),
):
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=415, detail="Upload one ZIP archive containing images.")
    try:
        parsed = json.loads(remove_paths)
        if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
            raise ImageArchiveError("remove_paths must be a JSON array of archive paths.")
        raw = await file.read(50 * 1024 * 1024 + 1)
        cleaned = clean_zip(raw, parsed)
        return Response(
            content=cleaned,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="datalens-cleaned-images.zip"'},
        )
    except (json.JSONDecodeError, ImageArchiveError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        await file.close()
