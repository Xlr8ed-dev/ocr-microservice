"""Shared limits for multi-file OCR batches.

One place for the batch size and per-file size caps used by
``POST /documents``, ``POST /images``, ``POST /extractions`` and
``POST /uploads/presign``. The values come from settings so they can be
changed without touching the routers.
"""

from collections.abc import Iterable

from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.schemas.batch import FileInput
from app.services import s3_service


class BatchLimitError(ValueError):
    """Raised when a batch exceeds the configured file count or size limit."""


def max_files_per_batch() -> int:
    return settings.MAX_FILES_PER_BATCH


def max_file_size_bytes() -> int:
    return settings.S3_UPLOAD_MAX_MB * 1024 * 1024


def validate_file_count(count: int) -> None:
    """Reject an empty batch or one with too many files."""
    if count < 1:
        raise BatchLimitError("A batch must contain at least one file.")

    limit = max_files_per_batch()
    if count > limit:
        raise BatchLimitError(
            f"A batch can contain at most {limit} files; got {count}."
        )


async def validate_file_sizes(files: Iterable[FileInput]) -> None:
    """Reject any file larger than the per-file limit.

    Uses the caller-provided ``size_bytes`` when present. Otherwise, for our
    own S3 URLs, the stored object size is read from S3. External URLs with no
    size cannot be measured and are left to the worker.
    """
    max_bytes = max_file_size_bytes()
    limit_mb = settings.S3_UPLOAD_MAX_MB

    too_large: list[str] = []
    for file in files:
        size = file.size_bytes
        if size is None:
            size = await run_in_threadpool(s3_service.get_object_size, file.url)

        if size is not None and size > max_bytes:
            too_large.append(file.file_name)

    if too_large:
        names = ", ".join(too_large)
        raise BatchLimitError(
            f"File(s) exceed the {limit_mb} MB per-file limit: {names}."
        )
