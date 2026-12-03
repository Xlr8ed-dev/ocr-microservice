"""Helpers for forwarding the authenticated user to the AI service.

The AI service attributes usage (and therefore billing) to a user and an
organization. Every AI request therefore carries the caller's auth-service
identity inside ``metadata.user_details``.

The AI gateway accepts a free-form ``metadata`` object on all chat/vision
endpoints, so this is the compatible place for the extra fields: adding them
at the request root would be rejected by the current schema.
"""

from typing import Any


def _text(value: Any) -> str:
    """Normalise an optional value into the string shape the AI service wants."""
    if value is None:
        return ""
    return str(value)


def build_ai_user_details(user: Any) -> dict[str, Any]:
    """Build the AI service's ``user_details`` object from a CurrentUser.

    The user and organization UUIDs come from nexby-auth-service (they are
    carried on CurrentUser as ``auth_user_id`` / ``organization_id``); the
    integer ids this service uses internally are never sent.
    """
    return {
        "id": _text(getattr(user, "auth_user_id", None)),
        "email": _text(getattr(user, "email", None)),
        "first_name": _text(getattr(user, "first_name", None)),
        "middle_name": _text(getattr(user, "middle_name", None)),
        "last_name": _text(getattr(user, "last_name", None)),
        "full_name": _text(getattr(user, "full_name", None)),
        "is_email_verified": bool(getattr(user, "is_email_verified", False)),
        "is_mobile_verified": bool(getattr(user, "is_mobile_verified", False)),
        "organization_id": _text(getattr(user, "organization_id", None)),
        "organization_slug": _text(getattr(user, "organization_slug", None)),
        "organization_name": _text(
            getattr(user, "organization_name", None)
            or getattr(user, "company_name", None)
        ),
        "organization_account_type": _text(
            getattr(user, "organization_account_type", None)
        ),
        "organization_type": _text(getattr(user, "organization_type", None)),
        "role": _text(
            getattr(user, "organization_role", None) or getattr(user, "role", None)
        ),
    }


def attach_user_details(
    payload: dict[str, Any],
    user_details: dict[str, Any] | None,
) -> dict[str, Any]:
    """Merge ``user_details`` into a request payload's metadata.

    Existing metadata is preserved. ``None``/empty details leave the payload
    untouched so calls made before auth context is available still work.
    """
    if not user_details:
        return payload

    metadata = payload.get("metadata")
    metadata = dict(metadata) if isinstance(metadata, dict) else {}
    metadata["user_details"] = user_details
    payload["metadata"] = metadata
    return payload
