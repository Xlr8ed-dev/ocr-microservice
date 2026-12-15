"""Tests for the multi-file OCR batch limits (10 files, 50 MB per file)."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import settings
from app.dependencies import CurrentUser, current_user
from app.main import app
from app.schemas.batch import FileInput
from app.schemas.document import DocumentBatchCreateRequest
from app.schemas.extraction import ExtractionBatchCreateRequest
from app.schemas.image import ImageBatchCreateRequest
from app.schemas.upload import PresignRequest
from app.services.batch_limits import (
    BatchLimitError,
    max_file_size_bytes,
    max_files_per_batch,
    validate_file_count,
    validate_file_sizes,
)


def _file(i: int, *, file_type: str = "pdf", size_bytes: int | None = None) -> dict:
    data = {
        "url": f"https://bucket/file-{i}.{file_type}",
        "file_name": f"file-{i}.{file_type}",
        "file_type": file_type,
    }
    if size_bytes is not None:
        data["size_bytes"] = size_bytes
    return data


def _files(count: int, **kwargs) -> list[dict]:
    return [_file(i, **kwargs) for i in range(count)]


# ---------------------------------------------------------
# File count
# ---------------------------------------------------------


def test_default_limits():
    assert max_files_per_batch() == 10
    assert max_file_size_bytes() == 50 * 1024 * 1024
    assert settings.S3_UPLOAD_MAX_MB == 50


def test_validate_file_count():
    validate_file_count(1)
    validate_file_count(10)
    with pytest.raises(BatchLimitError, match="at most 10"):
        validate_file_count(11)
    with pytest.raises(BatchLimitError, match="at least one"):
        validate_file_count(0)


def test_all_create_schemas_allow_10_and_reject_11():
    ten_docs = _files(10, file_type="pdf")
    eleven_docs = _files(11, file_type="pdf")

    DocumentBatchCreateRequest(files=ten_docs)
    with pytest.raises(ValidationError):
        DocumentBatchCreateRequest(files=eleven_docs)

    ten_images = _files(10, file_type="jpg")
    eleven_images = _files(11, file_type="jpg")
    ImageBatchCreateRequest(image_type="generic", files=ten_images)
    with pytest.raises(ValidationError):
        ImageBatchCreateRequest(image_type="generic", files=eleven_images)

    ten_extractions = _files(10, file_type="pdf")
    eleven_extractions = _files(11, file_type="pdf")
    ExtractionBatchCreateRequest(template_id="resume_screener", files=ten_extractions)
    with pytest.raises(ValidationError):
        ExtractionBatchCreateRequest(
            template_id="resume_screener", files=eleven_extractions
        )

    ten_presign = [
        {"file_name": f"f{i}.pdf", "content_type": "application/pdf", "size_bytes": 10}
        for i in range(10)
    ]
    eleven_presign = [
        {"file_name": f"f{i}.pdf", "content_type": "application/pdf", "size_bytes": 10}
        for i in range(11)
    ]
    PresignRequest(files=ten_presign)
    with pytest.raises(ValidationError):
        PresignRequest(files=eleven_presign)


# ---------------------------------------------------------
# File size
# ---------------------------------------------------------


def test_file_input_accepts_size_aliases():
    assert FileInput(**_file(1, size_bytes=123)).size_bytes == 123
    assert FileInput(**{**_file(1), "file_size": 123}).size_bytes == 123
    assert FileInput(**{**_file(1), "size": 123}).size_bytes == 123


def test_validate_file_sizes_rejects_oversized_file():
    files = [FileInput(**f) for f in _files(2, size_bytes=100)]
    asyncio.run(validate_file_sizes(files))

    max_bytes = max_file_size_bytes()
    oversized = [
        FileInput(**_file(1, size_bytes=max_bytes)),
        FileInput(**_file(2, size_bytes=max_bytes + 1)),
    ]
    with pytest.raises(BatchLimitError, match="50 MB") as excinfo:
        asyncio.run(validate_file_sizes(oversized))
    assert "file-2.pdf" in str(excinfo.value)


# ---------------------------------------------------------
# Routes reject limits before creating anything
# ---------------------------------------------------------


@pytest.fixture
def client():
    app.dependency_overrides[current_user] = lambda: CurrentUser(
        id=1,
        role="ADMIN",
        admin_id=1,
        agent_id=None,
        company_name=None,
        auth_user_id="user-uuid",
        organization_id="org-uuid",
    )
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(current_user, None)


def test_documents_route_rejects_oversized_file(client):
    response = client.post(
        "/documents",
        json={
            "files": _files(1, file_type="pdf", size_bytes=max_file_size_bytes() + 1)
        },
    )
    assert response.status_code == 400
    assert "50 MB" in response.json()["detail"]


def test_images_route_rejects_oversized_file(client):
    response = client.post(
        "/images",
        json={
            "image_type": "generic",
            "files": _files(1, file_type="jpg", size_bytes=max_file_size_bytes() + 1),
        },
    )
    assert response.status_code == 400
    assert "50 MB" in response.json()["detail"]


def test_extractions_route_rejects_oversized_file(client):
    response = client.post(
        "/extractions",
        json={
            "template_id": "resume_screener",
            "files": _files(1, file_type="pdf", size_bytes=max_file_size_bytes() + 1),
        },
    )
    assert response.status_code == 400
    assert "50 MB" in response.json()["detail"]


def test_documents_route_rejects_more_than_10_files(client):
    response = client.post(
        "/documents",
        json={"files": _files(11, file_type="pdf")},
    )
    assert response.status_code == 422
