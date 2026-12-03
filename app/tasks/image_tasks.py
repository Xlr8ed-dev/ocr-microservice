"""Celery task for generic image OCR.

One vision call per job. No chunking, no merging.

Refreshes the parent Batch counters on every status transition so the
FE progress screen reflects the change on the next poll.
"""

import logging
import time
from datetime import UTC, datetime

from sqlalchemy import select

from app.clients.ai import AIServiceError, unwrap_ai_response, vision_ocr
from app.clients.http import clients
from app.database import AsyncSessionLocal
from app.models import ImageOCRJob, ImageOCRStatus
from app.services.batch_service import refresh_batch_counters
from app.services.image_prompts import (
    IMAGE_TYPE_META,
    build_image_response_schema,
    build_image_system_prompt,
)
from app.services.requested_content import sanitize_requested_output
from app.tasks._helpers import run_async_safely
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    name="image.run_ocr",
    autoretry_for=(AIServiceError,),
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
    max_retries=3,
)
def run_image_ocr(
    self,
    job_id: str,
    user_details: dict | None = None,
) -> dict:
    return run_async_safely(_do_run_image_ocr, job_id, user_details)


async def _do_run_image_ocr(
    job_id: str,
    user_details: dict | None = None,
) -> dict:
    await clients.startup()
    started = time.monotonic()
    try:
        async with AsyncSessionLocal() as db:
            job = await db.scalar(
                select(ImageOCRJob).where(ImageOCRJob.job_id == job_id)
            )
            if not job:
                logger.error("Image job not found: %s", job_id)
                return {"status": "not_found", "job_id": job_id}

            job.status = ImageOCRStatus.PROCESSING
            job.started_at = datetime.now(UTC)
            await db.commit()

            source_url = job.source_url
            image_type = job.image_type
            batch_id = job.batch_id
            requested_keys = job.requested_keys
            requested_prompt = job.requested_prompt

            await refresh_batch_counters(db, batch_id)
            await db.commit()

        meta = IMAGE_TYPE_META.get(image_type)
        if not meta:
            await _fail(job_id, f"Unknown image type: {image_type}")
            return {"status": "failed", "job_id": job_id}

        try:
            raw = await vision_ocr(
                image_url=source_url,
                prompt=build_image_system_prompt(
                    meta,
                    requested_keys=requested_keys,
                    requested_prompt=requested_prompt,
                ),
                response_schema=build_image_response_schema(
                    meta,
                    requested_keys=requested_keys,
                    requested_prompt=requested_prompt,
                ),
                user_details=user_details,
            )
        except AIServiceError as exc:
            await _fail(job_id, str(exc)[:2000])
            raise

        # Extract output — support both {data: {...}} and bare {..}
        envelope, _structured, usage = unwrap_ai_response(raw)
        output = envelope if isinstance(envelope, dict) else {"raw": raw}
        requested = sanitize_requested_output(
            output.get("requested"),
            keys=requested_keys,
            prompt=requested_prompt,
        )
        if requested is not None:
            output = {**output, "requested": requested}

        async with AsyncSessionLocal() as db:
            job = await db.scalar(
                select(ImageOCRJob).where(ImageOCRJob.job_id == job_id)
            )
            job.output = output
            job.raw_response = raw if isinstance(raw, dict) else None
            job.status = ImageOCRStatus.COMPLETED
            job.completed_at = datetime.now(UTC)
            job.ai_calls = 1
            job.ai_tokens_in = int(usage.get("prompt_tokens", 0) or 0)
            job.ai_tokens_out = int(usage.get("completion_tokens", 0) or 0)
            # Image cost placeholder — flat ₹1 per image for now
            job.cost_estimate = 1.0
            await db.commit()

            await refresh_batch_counters(db, batch_id)
            await db.commit()

        logger.info(
            "image task complete job=%s type=%s ms=%d",
            job_id,
            image_type.value,
            int((time.monotonic() - started) * 1000),
        )
        return {"status": "completed", "job_id": job_id}

    finally:
        await clients.shutdown()


async def _fail(job_id: str, error: str) -> None:
    try:
        async with AsyncSessionLocal() as db:
            job = await db.scalar(
                select(ImageOCRJob).where(ImageOCRJob.job_id == job_id)
            )
            if job:
                job.status = ImageOCRStatus.FAILED
                job.error = error[:2000]
                job.completed_at = datetime.now(UTC)
                batch_id = job.batch_id
                await db.commit()

                await refresh_batch_counters(db, batch_id)
                await db.commit()
    except Exception:
        logger.exception("failed to mark image job as failed job=%s", job_id)
