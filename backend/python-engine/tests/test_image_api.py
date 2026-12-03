import io
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app


client = TestClient(app)


def png_bytes(color=(255, 0, 0)):
    output = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(output, format="PNG")
    return output.getvalue()


def make_zip():
    payload = png_bytes()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("keep.png", payload)
        archive.writestr("duplicate.png", payload)
    return output.getvalue()


def test_image_analysis_route_returns_exact_duplicate_group():
    response = client.post(
        "/internal/profile/images",
        files={"file": ("images.zip", make_zip(), "application/zip")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "analyzed"
    assert body["image_count"] == 2
    assert body["exact_duplicate_count"] == 1
    assert body["exact_duplicate_groups"][0]["count"] == 2


def test_image_clean_route_returns_new_zip_without_selected_duplicate():
    response = client.post(
        "/internal/profile/images/clean",
        files={"file": ("images.zip", make_zip(), "application/zip")},
        data={"remove_paths": '["duplicate.png"]'},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(response.content)) as cleaned:
        assert cleaned.namelist() == ["keep.png"]


def test_image_clean_route_rejects_removing_every_duplicate_copy():
    response = client.post(
        "/internal/profile/images/clean",
        files={"file": ("images.zip", make_zip(), "application/zip")},
        data={"remove_paths": '["keep.png","duplicate.png"]'},
    )

    assert response.status_code == 400
    assert "At least one copy" in response.json()["detail"]
