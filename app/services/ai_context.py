"""Helpers for forwarding the authenticated user to the AI service.

The AI service attributes usage (and therefore billing) to a user and an
organization. Every AI request therefore carries the caller's auth-service
identity as the top-level ``user`` object, matching the AI service's request
schema.
"""

import json
from typing import Any


def log_ai_request(endpoint: str, payload: dict[str, Any]) -> None:
    """Print the exact body sent to the AI service.

    Useful when checking that the top-level ``user`` object reaches the gateway.
    The full payload (prompts, image urls, document text) is printed, so this
    is debug output and can be removed once attribution is verified.
    """
    try:
        body = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        body = repr(payload)
    print(f"\n[AI REQUEST] POST {endpoint}\n{body}\n", flush=True)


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
    """Attach ``user_details`` to a request payload as its top-level ``user``.

    ``None``/empty details leave the payload untouched so calls made before
    auth context is available still work.
    """
    if not user_details:
        return payload

    payload["user"] = user_details
    return payload
