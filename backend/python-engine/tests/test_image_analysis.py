import io
import zipfile

import pytest
from PIL import Image

from app.image_analysis.analyzer import ImageArchiveError, analyze_zip, clean_zip


def make_zip(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in entries:
            archive.writestr(name, payload)
    return out.getvalue()


def png_bytes(color=(255, 0, 0), size=(800, 600)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def test_analyzes_valid_image():
    result = analyze_zip(make_zip([("img/a.png", png_bytes())]))
    assert result["status"] == "analyzed"
    assert result["image_count"] == 1
    assert result["valid_image_count"] == 1


def test_finds_exact_duplicates_with_different_names():
    payload = png_bytes()
    result = analyze_zip(make_zip([("a.png", payload), ("folder/b.png", payload)]))
    assert result["exact_duplicate_count"] == 1
    assert result["exact_duplicate_groups"][0]["count"] == 2
    assert {entry["filename"] for entry in result["exact_duplicate_groups"][0]["files"]} == {
        "a.png", "folder/b.png"
    }


def test_rejects_path_traversal():
    with pytest.raises(ImageArchiveError, match="unsafe"):
        analyze_zip(make_zip([("../escape.png", png_bytes())]))


def test_rejects_backslash_path_traversal():
    with pytest.raises(ImageArchiveError, match="unsafe"):
        analyze_zip(make_zip([(r"..\\escape.png", png_bytes())]))


def test_rejects_invalid_zip():
    with pytest.raises(ImageArchiveError, match="valid ZIP"):
        analyze_zip(b"not a zip")


def test_rejects_empty_archive():
    with pytest.raises(ImageArchiveError, match="no entries"):
        analyze_zip(make_zip([]))


def test_clean_zip_removes_only_selected_exact_duplicate_and_keeps_original():
    payload = png_bytes()
    original = make_zip([
        ("a.png", payload),
        ("folder/b.png", payload),
        ("other.png", png_bytes((0, 255, 0))),
        ("readme.txt", b"keep me"),
    ])
    cleaned = clean_zip(original, ["folder/b.png"])

    with zipfile.ZipFile(io.BytesIO(original)) as source:
        assert "folder/b.png" in source.namelist()
    with zipfile.ZipFile(io.BytesIO(cleaned)) as result:
        assert result.namelist() == ["a.png", "other.png", "readme.txt"]
        assert result.read("readme.txt") == b"keep me"


def test_clean_zip_rejects_removing_every_duplicate_copy():
    payload = png_bytes()
    archive = make_zip([("a.png", payload), ("b.png", payload)])
    with pytest.raises(ImageArchiveError, match="At least one copy"):
        clean_zip(archive, ["a.png", "b.png"])


def test_clean_zip_rejects_non_duplicate_and_unknown_paths():
    archive = make_zip([("a.png", png_bytes()), ("b.png", png_bytes((0, 255, 0)))])
    with pytest.raises(ImageArchiveError, match="exact duplicates"):
        clean_zip(archive, ["a.png"])
    with pytest.raises(ImageArchiveError, match="not in this archive"):
        clean_zip(archive, ["missing.png"])


def test_reports_corrupt_image_without_aborting_archive():
    archive = make_zip([("bad.png", b"not an image"), ("good.png", png_bytes())])
    result = analyze_zip(archive)
    assert result["corrupted_image_count"] == 1
    assert result["valid_image_count"] == 1
    assert result["issue_counts"]["corrupted_image"] == 1


def test_reports_low_resolution_image():
    result = analyze_zip(make_zip([("small.png", png_bytes(size=(100, 100)))]))
    assert result["issue_counts"]["low_resolution"] == 1
