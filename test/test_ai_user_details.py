"""Every AI request must carry the caller's auth identity.

The AI aggregator attributes usage to a user and an organization, so the
builders all accept ``user_details`` and attach it as the top-level ``user``
object the AI service's request schema expects.
"""

import uuid

from app.clients.ai import build_summary_payload, build_vision_payload
from app.dependencies import _current_user_from_profile
from app.schemas.auth import AuthUserProfile
from app.services.ai_context import attach_user_details, build_ai_user_details

USER_ID = uuid.UUID("018f0000-0000-7000-8000-000000000001")
ORG_ID = uuid.UUID("018f0000-0000-7000-8000-0000000000aa")

EXPECTED = {
    "id": str(USER_ID),
    "email": "person@example.com",
    "first_name": "Test",
    "middle_name": "Middle",
    "last_name": "User",
    "full_name": "Test Middle User",
    "is_email_verified": True,
    "is_mobile_verified": False,
    "organization_id": str(ORG_ID),
    "organization_slug": "acme",
    "organization_name": "Acme",
    "organization_account_type": "business",
    "organization_type": "exhibitor",
    "role": "owner",
}


def _profile() -> AuthUserProfile:
    return AuthUserProfile.model_validate(
        {
            "id": USER_ID,
            "email": "person@example.com",
            "first_name": "Test",
            "middle_name": "Middle",
            "last_name": "User",
            "full_name": "Test Middle User",
            "is_email_verified": True,
            "is_mobile_verified": False,
            "organization_id": ORG_ID,
            "organization_slug": "acme",
            "organization_name": "Acme",
            "organization_account_type": "business",
            "organization_type": "exhibitor",
            "role": "owner",
        }
    )


def test_current_user_carries_auth_identity():
    user = _current_user_from_profile(_profile())

    assert user.auth_user_id == str(USER_ID)
    assert user.organization_id == str(ORG_ID)
    assert user.organization_role == "owner"
    assert user.organization_account_type == "business"
    assert user.organization_type == "exhibitor"


def test_build_ai_user_details_matches_ai_service_shape():
    user = _current_user_from_profile(_profile())

    assert build_ai_user_details(user) == EXPECTED


def test_build_ai_user_details_normalises_missing_values():
    profile = _profile().model_copy(
        update={
            "middle_name": None,
            "organization_id": None,
            "organization_account_type": None,
            "organization_type": None,
            "role": None,
        }
    )
    details = build_ai_user_details(_current_user_from_profile(profile))

    assert details["middle_name"] == ""
    assert details["organization_id"] == ""
    assert details["organization_account_type"] == ""
    assert details["organization_type"] == ""
    # Legacy JWT/mock callers have no auth organization role, so the mapped
    # internal role is forwarded instead.
    assert details["role"] == "AGENT"


def test_attach_user_details_sets_top_level_user():
    payload = {"messages": []}

    attach_user_details(payload, {"id": "u-1"})

    assert payload["user"] == {"id": "u-1"}
    assert "metadata" not in payload


def test_attach_user_details_preserves_existing_fields():
    payload = {"messages": [], "metadata": {"trace_id": "abc"}}

    attach_user_details(payload, {"id": "u-1"})

    assert payload["metadata"] == {"trace_id": "abc"}
    assert payload["user"] == {"id": "u-1"}


def test_attach_user_details_skips_empty_details():
    payload = {"messages": []}

    assert attach_user_details(payload, None) is payload
    assert "user" not in payload


def test_vision_payload_includes_user_details():
    payload = build_vision_payload(
        prompt="Extract",
        image_url="https://example.com/card.jpg",
        user_details=EXPECTED,
    )

    assert payload["user"] == EXPECTED


def test_summary_payload_includes_user_details():
    payload = build_summary_payload(
        notes="Met at the booth",
        context={},
        user_details=EXPECTED,
    )

    assert payload["user"] == EXPECTED
