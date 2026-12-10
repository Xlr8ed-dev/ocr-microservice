"""Send a chunk to the AI service and parse the response into blocks.

This is the bridge between document_chunk.py and the AI service. It does
not touch the DB. It is called once per chunk by the document worker.
"""

import logging
from dataclasses import dataclass, field

import httpx

from app.clients.ai import AIServiceError, unwrap_ai_response
from app.clients.http import clients
from app.services.ai_models import DEFAULT_MODEL_KEY
from app.services.document_chunk import Chunk
from app.services.document_prompts import DEFAULT_DOCUMENT_TYPE, build_ai_payload
from app.services.requested_content import sanitize_requested_output

logger = logging.getLogger(__name__)


# =========================================================
# OUTPUT SHAPE
# =========================================================


@dataclass
class ChunkResult:
    chunk_index: int
    blocks: list[dict] = field(default_factory=list)
    title: str | None = None
    requested: dict | None = None
    usage: dict = field(default_factory=dict)
    raw_response: dict = field(default_factory=dict)


# =========================================================
# PUBLIC ENTRY POINT
# =========================================================


async def structure_chunk(
    chunk: Chunk,
    *,
    previous_last_block: str | None = None,
    document_type: str = DEFAULT_DOCUMENT_TYPE,
    requested_keys: list[str] | None = None,
    requested_prompt: str | None = None,
    model: str = DEFAULT_MODEL_KEY,
    user_details: dict | None = None,
) -> ChunkResult:
    """Send one chunk to the AI service and return its structured blocks.

    Raises AIServiceError on failure.
    """
    payload = build_ai_payload(
        chunk_index=chunk.chunk_index,
        chunk_total=chunk.chunk_total,
        start_page=chunk.start_page,
        end_page=chunk.end_page,
        heading_context=chunk.heading_context,
        previous_last_block=previous_last_block,
        chunk_text=chunk.text,
        document_type=document_type,
        requested_keys=requested_keys,
        requested_prompt=requested_prompt,
        model=model,
        user_details=user_details,
    )

    assert clients.ai is not None, "AI client not initialised"

    # log_ai_request("api/v1/chat/completions", payload)

    try:
        response = await clients.ai.post(
            "api/v1/chat/completions",
            json=payload,
        )
        response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise AIServiceError(f"Chunk {chunk.chunk_index} timed out") from exc
    except httpx.HTTPStatusError as exc:
        raise AIServiceError(
            f"AI returned {exc.response.status_code}: {exc.response.text[:300]}"
        ) from exc
    except httpx.RequestError as exc:
        raise AIServiceError("Unable to connect to AI service") from exc

    try:
        raw = response.json()
    except ValueError as exc:
        raise AIServiceError("AI returned invalid JSON") from exc

    if not isinstance(raw, dict):
        raise AIServiceError("AI response is not an object")

    # The service wraps schema output as data.structured_output; older
    # deployments returned the fields at the top level. `payload` is whichever
    # of the two this response actually used.
    envelope, structured, usage = unwrap_ai_response(raw)
    payload = structured if structured is not None else envelope

    blocks = payload.get("blocks", [])
    if not isinstance(blocks, list):
        raise AIServiceError("AI blocks field is not a list")

    title = payload.get("title") if isinstance(payload.get("title"), str) else None

    # Attach page numbers from the chunk's page range if the model
    # omitted them. The AI doesn't always know exact pages; we help it.
    blocks = _fill_missing_pages(blocks, chunk.start_page)

    requested = sanitize_requested_output(
        payload.get("requested"),
        keys=requested_keys,
        prompt=requested_prompt,
    )

    return ChunkResult(
        chunk_index=chunk.chunk_index,
        blocks=blocks,
        title=title,
        requested=requested,
        usage=usage,
        raw_response=raw,
    )


def _fill_missing_pages(blocks: list[dict], fallback_page: int) -> list[dict]:
    """Ensure every block has a `page` field. Uses the chunk's start page
    as a default when the model omits it."""
    out = []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if "page" not in b or b["page"] is None:
            b["page"] = fallback_page
        out.append(b)
    return out


def extract_last_block_text(blocks: list[dict]) -> str | None:
    """Return the text of the last textual block, for the next chunk's context."""
    for b in reversed(blocks):
        if not isinstance(b, dict):
            continue
        text = b.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
        items = b.get("items")
        if isinstance(items, list) and items:
            return str(items[-1])[:200]
    return None
