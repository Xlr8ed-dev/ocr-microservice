"""Model discovery for extraction.

The AI service is the source of truth for which models exist. We call its
``GET /api/v1/models`` endpoint, keep the enabled chat models that support
structured output, and let the frontend pick from exactly that list.

There is no local model registry: a model the service advertises is valid,
anything else is rejected. The short-lived cache avoids one catalog call per
extraction request without making the list stale for long.
"""

import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.clients.http import clients

DEFAULT_MODEL_KEY = "gpt-4o-mini"
DEFAULT_MODEL_PROVIDER = "openai"

MODEL_CATALOG_PATH = "api/v1/models"
CATALOG_TTL_SECONDS = 60.0


class ModelCatalogError(RuntimeError):
    """The AI service model catalog could not be loaded."""


class UnsupportedModelError(ValueError):
    """The requested model is not in the AI service catalog."""


@dataclass(frozen=True)
class ModelSpec:
    key: str
    label: str
    provider: str
    supports_vision: bool


# (fetched_at_monotonic, models)
_catalog_cache: tuple[float, list[ModelSpec]] | None = None


def _to_spec(entry: Any) -> ModelSpec | None:
    """Convert one catalog row into a ModelSpec, or None if not usable."""
    if not isinstance(entry, dict):
        return None

    capabilities = entry.get("capabilities") or []
    if not isinstance(capabilities, list):
        capabilities = []

    key = entry.get("id")
    provider = entry.get("provider")
    if not isinstance(key, str) or not key.strip():
        return None
    if not isinstance(provider, str) or not provider.strip():
        return None

    # Extraction needs a chat model with structured output. Disabled models
    # are not offered even if they are still listed.
    if entry.get("kind") not in (None, "chat"):
        return None
    if entry.get("enabled") is False:
        return None
    if "structured_output" not in capabilities:
        return None

    label = entry.get("display_name")
    return ModelSpec(
        key=key,
        label=label if isinstance(label, str) and label else key,
        provider=provider,
        supports_vision="vision" in capabilities,
    )


def _parse_catalog(payload: Any) -> list[ModelSpec]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        data = payload if isinstance(payload, dict) else {}
    rows = data.get("models")
    if not isinstance(rows, list):
        return []

    models: list[ModelSpec] = []
    seen: set[str] = set()
    for row in rows:
        spec = _to_spec(row)
        if spec is None or spec.key in seen:
            continue
        seen.add(spec.key)
        models.append(spec)
    return models


async def fetch_catalog(*, force: bool = False) -> list[ModelSpec]:
    """Return the extraction-capable models advertised by the AI service."""
    global _catalog_cache

    now = time.monotonic()
    if (
        not force
        and _catalog_cache is not None
        and now - _catalog_cache[0] < CATALOG_TTL_SECONDS
    ):
        return _catalog_cache[1]

    assert clients.ai is not None, "AI client not initialised"

    try:
        response = await clients.ai.get(MODEL_CATALOG_PATH)
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException as exc:
        raise ModelCatalogError("AI model catalog request timed out.") from exc
    except httpx.HTTPStatusError as exc:
        raise ModelCatalogError(
            f"AI model catalog returned {exc.response.status_code}."
        ) from exc
    except httpx.RequestError as exc:
        raise ModelCatalogError("Unable to reach the AI model catalog.") from exc
    except ValueError as exc:
        raise ModelCatalogError("AI model catalog returned invalid JSON.") from exc

    models = _parse_catalog(payload)
    if not models:
        raise ModelCatalogError(
            "AI model catalog returned no extraction-capable chat models."
        )

    _catalog_cache = (now, models)
    return models


async def list_models() -> list[ModelSpec]:
    """Every extraction-capable model, default first where available."""
    return _ordered(await fetch_catalog())


async def resolve_model(key: str | None) -> ModelSpec:
    """Resolve a requested model id against the live catalog."""
    return select_model(await fetch_catalog(), key)


def _ordered(models: list[ModelSpec]) -> list[ModelSpec]:
    default = next((m for m in models if m.key == DEFAULT_MODEL_KEY), None)
    if default is None:
        return list(models)
    return [default, *(m for m in models if m.key != DEFAULT_MODEL_KEY)]


def select_model(models: list[ModelSpec], key: str | None) -> ModelSpec:
    """Pick a model from an already-fetched catalog.

    Omitted key -> the default model when present, otherwise the first model.
    Raises ``UnsupportedModelError`` when the key is not in the catalog.
    """
    ordered = _ordered(models)
    if key is None or not key.strip():
        return ordered[0]

    wanted = key.strip()
    for spec in ordered:
        if spec.key.lower() == wanted.lower():
            return spec

    supported = ", ".join(spec.key for spec in ordered)
    raise UnsupportedModelError(
        f"Unsupported model '{key}'. Models available from the AI service: {supported}."
    )


def fallback_default_model() -> ModelSpec:
    """Used only when the catalog is down and the caller sent no model."""
    return ModelSpec(
        key=DEFAULT_MODEL_KEY,
        label=DEFAULT_MODEL_KEY,
        provider=DEFAULT_MODEL_PROVIDER,
        supports_vision=True,
    )


def clear_catalog_cache() -> None:
    """Drop the cache (used by tests and after catalog changes)."""
    global _catalog_cache
    _catalog_cache = None
