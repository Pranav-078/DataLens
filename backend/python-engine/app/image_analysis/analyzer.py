from __future__ import annotations

import hashlib
import io
import zipfile
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any, Iterable

import imagehash
from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

SUPPORTED = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED = 300 * 1024 * 1024
MAX_FILES = 500
MAX_SINGLE_IMAGE = 25 * 1024 * 1024
MAX_PIXELS = 40_000_000


class ImageArchiveError(ValueError):
    """An uploaded image archive violates a safety or cleaning rule."""


def _safe_members(zf: zipfile.ZipFile):
    infos = zf.infolist()
    if not infos:
        raise ImageArchiveError("The ZIP archive contains no entries.")
    if len(infos) > MAX_FILES:
        raise ImageArchiveError(f"Archive contains more than {MAX_FILES} entries.")

    total = 0
    seen_names: set[str] = set()
    for info in infos:
        name = info.filename
        normalized = name.replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            not normalized
            or normalized.startswith("/")
            or path.is_absolute()
            or ".." in path.parts
            or (path.parts and ":" in path.parts[0])
            or "\x00" in normalized
        ):
            raise ImageArchiveError("Archive contains an unsafe file path.")
        if normalized in seen_names:
            raise ImageArchiveError("Archive contains duplicate entry names.")
        seen_names.add(normalized)

        # Reject symbolic links rather than following or preserving them.
        if ((info.external_attr >> 16) & 0o170000) == 0o120000:
            raise ImageArchiveError("Archive contains a symbolic link.")

        total += info.file_size
        if total > MAX_TOTAL_UNCOMPRESSED:
            raise ImageArchiveError("Archive expands beyond the allowed size.")
        if info.file_size > MAX_SINGLE_IMAGE:
            raise ImageArchiveError("An archive entry exceeds the per-file size limit.")
        if info.file_size and info.compress_size == 0:
            raise ImageArchiveError("Archive contains an invalid compressed entry.")
        if info.compress_size and info.file_size / info.compress_size > 200:
            raise ImageArchiveError("Archive compression ratio is too high.")
        yield info


def _open_zip(raw: bytes) -> zipfile.ZipFile:
    if not raw:
        raise ImageArchiveError("The ZIP archive is empty.")
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise ImageArchiveError("ZIP archive exceeds the 50 MB upload limit.")
    try:
        return zipfile.ZipFile(io.BytesIO(raw), "r")
    except (zipfile.BadZipFile, OSError):
        raise ImageArchiveError("The uploaded file is not a valid ZIP archive.") from None


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    try:
        with zf.open(info, "r") as member:
            data = member.read(MAX_SINGLE_IMAGE + 1)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise ImageArchiveError(f"Could not read archive entry: {info.filename}") from exc
    if len(data) > MAX_SINGLE_IMAGE:
        raise ImageArchiveError(f"Archive entry exceeds the {MAX_SINGLE_IMAGE // (1024 * 1024)} MB limit.")
    return data


def analyze_zip(
    raw: bytes,
    min_width: int = 640,
    min_height: int = 480,
    blur_threshold: float = 80.0,
    hash_distance: int = 5,
) -> dict[str, Any]:
    if not 1 <= min_width <= 10000 or not 1 <= min_height <= 10000:
        raise ImageArchiveError("Resolution thresholds must be between 1 and 10000.")
    if not 0 <= blur_threshold <= 10000 or not 0 <= hash_distance <= 16:
        raise ImageArchiveError("Image analysis thresholds are outside the supported range.")

    assets: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    exact_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    visual_hashes: list[tuple[str, str, imagehash.ImageHash]] = []
    image_count = 0

    with _open_zip(raw) as zf:
        for info in _safe_members(zf):
            if info.is_dir():
                continue
            suffix = PurePosixPath(info.filename).suffix.lower()
            if suffix not in SUPPORTED:
                issues.append({
                    "file": info.filename,
                    "type": "unsupported_format",
                    "severity": "low",
                    "message": "File extension is not a supported image format.",
                })
                continue

            image_count += 1
            content = _read_member(zf, info)
            digest = hashlib.sha256(content).hexdigest()
            asset: dict[str, Any] = {
                "filename": info.filename,
                "sha256": digest,
                "size_bytes": len(content),
                "format": suffix.lstrip("."),
                "width": None,
                "height": None,
                "blur_score": None,
                "perceptual_hash": None,
                "status": "valid",
            }

            try:
                with Image.open(io.BytesIO(content)) as image:
                    width, height = image.size
                    if width < 1 or height < 1 or width * height > MAX_PIXELS:
                        raise ImageArchiveError(f"{info.filename} exceeds the {MAX_PIXELS:,}-pixel safety limit.")
                    image.verify()

                with Image.open(io.BytesIO(content)) as image:
                    image.load()
                    asset["format"] = (image.format or suffix.lstrip(".")).lower()
                    asset["width"], asset["height"] = image.size

                    gray = image.convert("L")
                    edges = gray.filter(ImageFilter.FIND_EDGES)
                    edges.thumbnail((256, 256))
                    blur_score = float(ImageStat.Stat(edges).var[0])
                    asset["blur_score"] = round(blur_score, 2)
                    perceptual = imagehash.phash(image)
                    asset["perceptual_hash"] = str(perceptual)
                    visual_hashes.append((info.filename, digest, perceptual))

                    if image.width < min_width or image.height < min_height:
                        issues.append({
                            "file": info.filename,
                            "type": "low_resolution",
                            "severity": "medium",
                            "message": f"Image is {image.width}×{image.height}; recommended minimum is {min_width}×{min_height}.",
                        })
                    if blur_score < blur_threshold:
                        issues.append({
                            "file": info.filename,
                            "type": "possible_blur",
                            "severity": "medium",
                            "message": f"Low edge-detail score ({asset['blur_score']}); review image sharpness manually.",
                        })
            except ImageArchiveError:
                raise
            except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
                asset["status"] = "corrupted"
                issues.append({
                    "file": info.filename,
                    "type": "corrupted_image",
                    "severity": "high",
                    "message": "The file has an image extension but could not be decoded.",
                })

            assets.append(asset)
            # Hashing happens before decoding: byte-identical corrupt copies
            # are also detectable, but remain clearly marked as corrupted.
            exact_groups[digest].append({
                "filename": info.filename,
                "size_bytes": len(content),
            })

    exact_duplicate_groups = []
    for digest, files in exact_groups.items():
        if len(files) < 2:
            continue
        names = [entry["filename"] for entry in files]
        exact_duplicate_groups.append({
            "sha256": digest,
            "files": files,
            "count": len(files),
            "redundant_count": len(files) - 1,
            "recommended_keep": names[0],
        })
        for name in names:
            issues.append({
                "file": name,
                "type": "exact_duplicate",
                "severity": "medium",
                "message": "Identical file content also appears as: " + ", ".join(other for other in names if other != name),
            })

    similar_pairs = []
    for index, (name_a, digest_a, hash_a) in enumerate(visual_hashes):
        for name_b, digest_b, hash_b in visual_hashes[index + 1:]:
            if digest_a == digest_b:
                continue
            distance = int(hash_a - hash_b)
            if distance <= hash_distance:
                similar_pairs.append({
                    "file_a": name_a,
                    "file_b": name_b,
                    "hash_distance": distance,
                })

    issue_counts: dict[str, int] = defaultdict(int)
    for issue in issues:
        issue_counts[issue["type"]] += 1

    return {
        "status": "analyzed",
        "image_count": image_count,
        "valid_image_count": sum(asset["status"] == "valid" for asset in assets),
        "corrupted_image_count": sum(asset["status"] == "corrupted" for asset in assets),
        "exact_duplicate_count": sum(group["redundant_count"] for group in exact_duplicate_groups),
        "issue_count": len(issues),
        "issue_counts": dict(issue_counts),
        "assets": assets,
        "exact_duplicate_groups": exact_duplicate_groups,
        "issues": issues,
        "visually_similar_pairs": similar_pairs,
        "settings": {
            "min_width": min_width,
            "min_height": min_height,
            "blur_threshold": blur_threshold,
            "hash_distance": hash_distance,
        },
        "notes": [
            "Blur detection is a heuristic; inspect flagged images manually.",
            "Perceptual-hash matches indicate visual similarity, not semantic equivalence.",
            "Only byte-identical files are eligible for duplicate removal.",
        ],
    }


def clean_zip(raw: bytes, remove_paths: Iterable[str]) -> bytes:
    """Return a new ZIP without selected exact duplicate copies.

    The original archive is immutable. Every requested path must exist, be a
    supported image, belong to an exact SHA-256 duplicate group, and leave at
    least one copy of that group in the result.
    """
    requested = list(remove_paths)
    if not requested:
        raise ImageArchiveError("Select at least one exact duplicate copy to remove.")
    if len(requested) != len(set(requested)):
        raise ImageArchiveError("The removal selection contains duplicate paths.")
    if any(not isinstance(path, str) or not path for path in requested):
        raise ImageArchiveError("Every removal path must be a non-empty archive path.")

    remove_set = set(requested)
    output = io.BytesIO()
    with _open_zip(raw) as source:
        infos = list(_safe_members(source))
        by_name = {info.filename: info for info in infos if not info.is_dir()}
        unknown = remove_set - set(by_name)
        if unknown:
            raise ImageArchiveError("The removal selection contains a path that is not in this archive.")

        digests: dict[str, list[str]] = defaultdict(list)
        for info in infos:
            if info.is_dir():
                continue
            if PurePosixPath(info.filename).suffix.lower() not in SUPPORTED:
                if info.filename in remove_set:
                    raise ImageArchiveError("Only exact duplicate image files can be removed.")
                continue
            content = _read_member(source, info)
            digests[hashlib.sha256(content).hexdigest()].append(info.filename)

        eligible = {name for names in digests.values() if len(names) > 1 for name in names}
        if not remove_set.issubset(eligible):
            raise ImageArchiveError("Only files identified as exact duplicates can be removed.")

        for names in digests.values():
            selected = remove_set.intersection(names)
            if selected and len(selected) >= len(names):
                raise ImageArchiveError("At least one copy of every exact-duplicate group must be retained.")

        with zipfile.ZipFile(output, "w", allowZip64=True) as cleaned:
            for info in infos:
                if info.filename in remove_set:
                    continue
                data = b"" if info.is_dir() else _read_member(source, info)
                cleaned.writestr(info, data)

    result = output.getvalue()
    if len(result) > MAX_ARCHIVE_BYTES:
        raise ImageArchiveError("The cleaned ZIP would exceed the 50 MB download limit.")
    return result
