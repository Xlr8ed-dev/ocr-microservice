"""Extraction endpoints.

Routes here are the FE-facing product layer:
  - POST /extractions        → start an extraction
  - GET  /extractions/{id}   → full result (with per-field confidence)
  - GET  /extractions        → paginated history, filtered

Extraction lifecycle:
    pending → ocr_running → extracting → completed | needs_review | failed
    (blurry short-circuits before ocr_running)

The actual work is delegated to a Celery task, same pattern as documents
and images.
"""

import datetime
import uuid
from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import CurrentUser, current_user
from app.models import (
    BatchKind,
    Extraction,
    ExtractionJobType,
    ExtractionStatus,
    Template,
)
from app.models import Template as TemplateModel
from app.schemas.batch import BatchCreatedResponse, BatchJobItem
from app.schemas.common import PaginatedResponse
from app.schemas.extraction import (
    ExtractionBatchCreateRequest,
    ExtractionListItem,
    ExtractionModelListOut,
    ExtractionModelOut,
    ExtractionOut,
    ExtractionPatchRequest,
    ExtractionResultField,
)
from app.services.ai_context import build_ai_user_details
from app.services.ai_models import (
    ModelCatalogError,
    UnsupportedModelError,
    fallback_default_model,
    list_models,
    resolve_model,
)
from app.services.batch_limits import (
    BatchLimitError,
    validate_file_count,
    validate_file_sizes,
)
from app.services.batch_service import create_batch
from app.services.extraction_edit import apply_field_edits
from app.services.extraction_export import export_extraction
from app.services.template_fields import (
    merge_template_fields,
    validate_submitted_fields,
)
from app.tasks.extraction_tasks import run_extraction
from app.utils.pagination import DEFAULT_PAGE_SIZE, build_meta, parse_page

router = APIRouter(prefix="/extractions", tags=["Extractions"])

# =========================================================
# CONSTANTS
# =========================================================

# File types that route through the image pipeline (vision model).
IMAGE_TYPES = {"jpg", "jpeg", "png", "webp"}

# File types that route through the document pipeline (extract + structure).
DOCUMENT_TYPES = {"pdf", "docx", "txt"}


# =========================================================
# CREATE
# =========================================================


@router.post(
    "",
    response_model=BatchCreatedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_extraction_batch(
    data: ExtractionBatchCreateRequest,
    user: CurrentUser = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> BatchCreatedResponse:
    # --- enforce batch/file limits --------------------------------
    try:
        validate_file_count(len(data.files))
        await validate_file_sizes(data.files)
    except BatchLimitError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    # --- validate submitted fields ---------------------------------
    try:
        validate_submitted_fields(data.fields, data.field_count)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    # --- resolve requested AI model --------------------------------
    try:
        model_spec = await resolve_model(data.model)
    except UnsupportedModelError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except ModelCatalogError as exc:
        # No model was requested: keep working with the default. An explicit
        # model cannot be validated, so fail rather than run something else.
        if data.model is None:
            model_spec = fallback_default_model()
        else:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc

    # --- validate template ----------------------------------------
    # Lock the row when the request can modify it, so two users adding fields
    # at the same time cannot overwrite each other's additions.
    template_stmt = select(Template).where(
        Template.id == data.template_id,
        Template.is_active.is_(True),
    )
    if data.fields is not None:
        template_stmt = template_stmt.with_for_update()

    template = await db.scalar(template_stmt)
    if not template:
        raise HTTPException(400, f"Unknown template_id: {data.template_id}")

    # --- merge field additions into the global template -----------
    # Existing fields are kept; matching keys are updated; new keys appended.
    if data.fields:
        template.fields = merge_template_fields(template.fields, data.fields)

    # --- classify file types + enforce family consistency ---------
    doc_files: list = []
    img_files: list = []
    invalid: list[str] = []

    for f in data.files:
        ft = f.file_type.lower().lstrip(".")
        if ft in DOCUMENT_TYPES:
            doc_files.append(f)
        elif ft in IMAGE_TYPES:
            img_files.append(f)
        else:
            invalid.append(f.file_name)

    if invalid:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Unsupported file type(s): {invalid}. "
            f"Allowed documents: {sorted(DOCUMENT_TYPES)}, "
            f"images: {sorted(IMAGE_TYPES)}.",
        )

    if doc_files and img_files:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Cannot mix document and image files in one extraction batch. "
            f"Split into two batches — one with documents ({len(doc_files)} files), "
            f"one with images ({len(img_files)} files).",
        )

    # --- determine job type --------------------------------------
    if doc_files:
        ocr_job_type = ExtractionJobType.DOCUMENT
        family_files = doc_files
    else:
        ocr_job_type = ExtractionJobType.IMAGE
        family_files = img_files

    # A text-only model cannot read image files.
    if ocr_job_type == ExtractionJobType.IMAGE and not model_spec.supports_vision:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Model '{model_spec.key}' does not support image extraction. "
            "Choose a vision-capable model or upload a document.",
        )

    # --- create batch ---------------------------------------------
    batch = await create_batch(
        db,
        admin_id=user.admin_id,
        user_id=user.id,
        kind=BatchKind.EXTRACTION,
        template_id=template.id,
        total_files=len(family_files),
        label=data.label,
    )

    # --- create one extraction per file --------------------------
    jobs: list[BatchJobItem] = []
    extraction_ids: list[str] = []

    for file_input in family_files:
        extraction = Extraction(
            id=str(uuid.uuid4()),
            batch_id=batch.id,
            admin_id=user.admin_id,
            user_id=user.id,
            template_id=template.id,
            template_version="v1",
            file_name=file_input.file_name,
            file_url=file_input.url,
            file_type=file_input.file_type.lower().lstrip("."),
            ocr_job_type=ocr_job_type,
            status=ExtractionStatus.PENDING,
            review_needed=False,
            ai_model=model_spec.key,
            ai_provider=model_spec.provider,
            custom_prompt=data.prompt,
        )
        db.add(extraction)
        await db.flush()

        jobs.append(
            BatchJobItem(
                id=extraction.id,
                file_name=extraction.file_name,
                status=extraction.status.value,
            )
        )
        extraction_ids.append(extraction.id)

    # --- dispatch -------------------------------------------------
    # Commit before dispatching: a worker opens its own session and must see
    # both the updated template fields and the extraction rows.
    await db.commit()

    user_details = build_ai_user_details(user)
    for extraction_id in extraction_ids:
        run_extraction.apply_async(
            args=[extraction_id],
            kwargs={"user_details": user_details},
        )

    return BatchCreatedResponse(
        batch_id=batch.id,
        total_files=len(jobs),
        jobs=jobs,
    )


# =========================================================
# AVAILABLE MODELS
# =========================================================


@router.get("/models", response_model=ExtractionModelListOut)
async def get_extraction_models(
    user: CurrentUser = Depends(current_user),
) -> ExtractionModelListOut:
    """Models the AI service currently offers, for the FE model picker."""
    try:
        models = await list_models()
    except ModelCatalogError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            str(exc),
        ) from exc

    default_key = models[0].key
    return ExtractionModelListOut(
        default=default_key,
        data=[
            ExtractionModelOut(
                key=spec.key,
                label=spec.label,
                provider=spec.provider,
                supports_vision=spec.supports_vision,
                is_default=spec.key == default_key,
            )
            for spec in models
        ],
    )


# =========================================================
# GET ONE
# =========================================================


@router.get("/{extraction_id}", response_model=ExtractionOut)
async def get_extraction(
    extraction_id: str,
    user: CurrentUser = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> ExtractionOut:
    extraction = await _get_scoped(db, extraction_id, user)
    return _to_out(extraction)


# =========================================================
# LIST
# =========================================================


@router.get("", response_model=PaginatedResponse[ExtractionListItem])
async def list_extractions(
    page: int = Query(1, ge=1),
    items: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=200),
    batch_id: str | None = Query(None, description="Filter to one batch"),
    template_id: str | None = Query(None, description="Filter by template"),
    extraction_status: str | None = Query(
        None,
        alias="status",
        description="pending | ocr_running | extracting | completed | needs_review | blurry | failed",
    ),
    review_only: bool = Query(
        False,
        description="Only extractions where review_needed is true",
    ),
    query: str | None = Query(None, description="Search by file_name"),
    created_since: str | None = Query(
        None,
        description="Inclusive lower bound for created_at (ISO date or datetime)",
    ),
    created_before: str | None = Query(
        None,
        description="Exclusive upper bound for created_at (ISO date or datetime)",
    ),
    user: CurrentUser = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[ExtractionListItem]:
    p = parse_page(page, items)

    base = select(Extraction)
    if user.role != "SUPER_ADMIN":
        base = base.where(Extraction.admin_id == user.admin_id)

    if batch_id:
        base = base.where(Extraction.batch_id == batch_id)

    if template_id:
        base = base.where(Extraction.template_id == template_id)

    if extraction_status:
        try:
            status_enum = ExtractionStatus(extraction_status)
        except ValueError:
            raise HTTPException(400, f"Invalid status: {extraction_status}")
        base = base.where(Extraction.status == status_enum)

    if review_only:
        base = base.where(Extraction.review_needed.is_(True))

    if query:
        pattern = f"%{query}%"
        base = base.where(Extraction.file_name.ilike(pattern))

    if created_since:
        try:
            dt = _parse_datetime(created_since)
        except ValueError:
            raise HTTPException(400, f"Invalid created_since: {created_since}")
        base = base.where(Extraction.created_at >= dt)

    if created_before:
        try:
            dt = _parse_datetime(created_before)
        except ValueError:
            raise HTTPException(400, f"Invalid created_before: {created_before}")
        base = base.where(Extraction.created_at < dt)

    count_stmt = select(func.count()).select_from(base.subquery())
    total = (await db.scalar(count_stmt)) or 0

    stmt = base.order_by(Extraction.created_at.desc()).limit(p.limit).offset(p.offset)
    rows = list((await db.scalars(stmt)).all())

    return PaginatedResponse[ExtractionListItem](
        data=[ExtractionListItem.model_validate(r) for r in rows],
        pagination=build_meta(total, p),
    )


# =========================================================
# HELPERS
# =========================================================


async def _get_scoped(
    db: AsyncSession,
    extraction_id: str,
    user: CurrentUser,
) -> Extraction:
    stmt = select(Extraction).where(Extraction.id == extraction_id)
    if user.role != "SUPER_ADMIN":
        stmt = stmt.where(Extraction.admin_id == user.admin_id)
    extraction = await db.scalar(stmt)
    if not extraction:
        raise HTTPException(404, "Extraction not found.")
    return extraction


def _to_out(extraction: Extraction) -> ExtractionOut:
    """Convert the DB row to the detail schema.

    Handles the `result` JSONB conversion from raw dict to typed
    ExtractionResultField models so the OpenAPI schema reflects the
    true per-field shape.
    """
    result = None
    if extraction.result:
        try:
            result = {
                k: ExtractionResultField.model_validate(v)
                for k, v in extraction.result.items()
                if isinstance(v, dict)
            }
        except ValidationError:
            # If any field in result is malformed, return raw dict
            result = extraction.result

    return ExtractionOut(
        id=extraction.id,
        batch_id=extraction.batch_id,
        admin_id=extraction.admin_id,
        user_id=extraction.user_id,
        template_id=extraction.template_id,
        template_version=extraction.template_version,
        file_name=extraction.file_name,
        file_url=extraction.file_url,
        file_type=extraction.file_type,
        file_size_bytes=extraction.file_size_bytes,
        ocr_job_type=extraction.ocr_job_type.value,
        ocr_job_id=extraction.ocr_job_id,
        ocr_status=extraction.ocr_status,
        status=extraction.status.value,
        result=result,
        min_confidence=extraction.min_confidence,
        review_needed=extraction.review_needed,
        error=extraction.error,
        ai_calls=extraction.ai_calls,
        ai_tokens_in=extraction.ai_tokens_in,
        ai_tokens_out=extraction.ai_tokens_out,
        cost_estimate=extraction.cost_estimate,
        ai_model=extraction.ai_model,
        ai_provider=extraction.ai_provider,
        custom_prompt=extraction.custom_prompt,
        created_at=extraction.created_at,
        started_at=extraction.started_at,
        completed_at=extraction.completed_at,
        updated_at=extraction.updated_at,
    )


def _parse_datetime(value: str) -> datetime:
    """Parse either a date ('2026-10-19') or ISO datetime ('2026-10-19T10:00:00Z')."""
    from datetime import datetime

    value = value.strip()
    # Try full datetime first
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        pass
    # Try date only
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)


# =========================================================
# PATCH — edit field values
# =========================================================


@router.patch("/{extraction_id}", response_model=ExtractionOut)
async def patch_extraction(
    extraction_id: str,
    data: ExtractionPatchRequest,
    user: CurrentUser = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> ExtractionOut:
    extraction = await _get_scoped(db, extraction_id, user)

    # --- only completed or needs_review can be edited -----------
    if extraction.status not in (
        ExtractionStatus.COMPLETED,
        ExtractionStatus.NEEDS_REVIEW,
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot edit extraction in status '{extraction.status.value}'. "
            f"Only completed or needs_review extractions can be edited.",
        )

    if not extraction.result:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Extraction has no result to edit.",
        )

    # --- permissions --------------------------------------------
    # Agents can edit only extractions they created.
    # Admins can edit any extraction in their tenant.
    # SUPER_ADMIN unrestricted.
    if user.role == "AGENT" and extraction.user_id != user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Agents can only edit extractions they created.",
        )

    updated = await apply_field_edits(db, user, extraction, data.fields)
    return _to_out(updated)


# =========================================================
# EXPORT
# =========================================================


@router.get("/{extraction_id}/export")
async def export_extraction_endpoint(
    extraction_id: str,
    format: str = Query(
        "json",
        description="json | csv | vcard",
    ),
    user: CurrentUser = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    extraction = await _get_scoped(db, extraction_id, user)

    # --- only completed / needs_review can be exported ----------------
    if extraction.status not in (
        ExtractionStatus.COMPLETED,
        ExtractionStatus.NEEDS_REVIEW,
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot export extraction in status '{extraction.status.value}'. "
            f"Only completed or needs_review extractions can be exported.",
        )

    if not extraction.result:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Extraction has no result to export.",
        )

    template = await db.get(TemplateModel, extraction.template_id)
    if not template:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"Template {extraction.template_id} is missing from the catalog.",
        )

    try:
        content, filename, media_type = export_extraction(
            extraction=extraction,
            template=template,
            format=format,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(content)),
        },
    )
