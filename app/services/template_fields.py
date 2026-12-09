"""Helpers for the template field catalog.

Templates are global, and the FE can submit the field list again when it starts
an extraction (for example after adding a custom field). Writes are additive:
fields already stored on the template are never removed, matching fields are
updated in place, and new fields are appended.
"""

from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from app.schemas.template import TemplateField


def parse_template_fields(raw: Any) -> list[TemplateField]:
    """Validate a stored ``Template.fields`` JSONB array, skipping bad rows."""
    if not isinstance(raw, list):
        return []

    fields: list[TemplateField] = []
    for item in raw:
        try:
            fields.append(TemplateField.model_validate(item))
        except ValidationError, TypeError:
            continue
    return fields


def validate_submitted_fields(
    fields: list[TemplateField] | None,
    field_count: int | None,
) -> None:
    """Reject inconsistent POST /extractions field payloads.

    ``field_count`` is only a client convenience; the real count is always
    ``len(fields)``. Raise ``ValueError`` with a user-facing message.
    """
    if fields is None:
        if field_count is not None:
            raise ValueError("field_count requires fields.")
        return

    seen: set[str] = set()
    duplicates: list[str] = []
    for field in fields:
        if field.key in seen:
            duplicates.append(field.key)
        seen.add(field.key)

    if duplicates:
        raise ValueError(
            "Duplicate field key(s): " + ", ".join(sorted(set(duplicates))) + "."
        )

    if field_count is not None and field_count != len(fields):
        raise ValueError(
            f"field_count ({field_count}) does not match the number of "
            f"fields ({len(fields)})."
        )


def merge_template_fields(
    existing: Any,
    submitted: Iterable[TemplateField],
) -> list[Any]:
    """Merge submitted fields into the stored template fields.

    Existing fields keep their original order and are never deleted. A
    submitted field with an existing key replaces that field's definition in
    place; a new key is appended.
    """
    merged: list[Any] = list(existing) if isinstance(existing, list) else []
    positions: dict[str, int] = {}

    for index, item in enumerate(merged):
        if isinstance(item, dict):
            key = item.get("key")
            if isinstance(key, str) and key:
                positions[key] = index

    for field in submitted:
        payload = field.model_dump()
        key = field.key

        index = positions.get(key)
        if index is None:
            merged.append(payload)
            positions[key] = len(merged) - 1
            continue

        current = merged[index]
        merged[index] = {**current, **payload} if isinstance(current, dict) else payload

    return merged
