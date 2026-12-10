"""Tests for the template field catalog and POST /extractions field merging."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.dependencies import CurrentUser, current_user
from app.main import app
from app.routers import extractions as extractions_router
from app.routers.extractions import run_extraction
from app.schemas.template import TemplateField
from app.services.ai_models import DEFAULT_MODEL_KEY, ModelSpec
from app.services.template_fields import (
    merge_template_fields,
    parse_template_fields,
    validate_submitted_fields,
)


def _field(key: str, label: str = "Label") -> TemplateField:
    return TemplateField(key=key, label=label, type="string")


# ---------------------------------------------------------
# Merge rules
# ---------------------------------------------------------


def test_merge_appends_new_fields_and_keeps_existing():
    existing = [
        {"key": "full_name", "label": "Full name", "type": "string"},
        {"key": "email", "label": "Email", "type": "email"},
    ]

    merged = merge_template_fields(existing, [_field("phone", "Phone")])

    assert [f["key"] for f in merged] == ["full_name", "email", "phone"]
    assert merged[2]["label"] == "Phone"


def test_merge_updates_matching_key_in_place():
    existing = [
        {"key": "full_name", "label": "Full name", "type": "string"},
        {"key": "email", "label": "Email", "type": "email"},
    ]

    merged = merge_template_fields(existing, [_field("email", "Work email")])

    assert [f["key"] for f in merged] == ["full_name", "email"]
    assert merged[1]["label"] == "Work email"


def test_merge_never_deletes_fields_missing_from_submission():
    existing = [
        {"key": "full_name", "label": "Full name", "type": "string"},
        {"key": "email", "label": "Email", "type": "email"},
    ]

    merged = merge_template_fields(existing, [_field("phone", "Phone")])

    assert {"full_name", "email"} <= {f["key"] for f in merged}


def test_merge_preserves_unknown_keys_on_existing_field():
    existing = [{"key": "email", "label": "Email", "type": "email", "x_ui": "wide"}]

    merged = merge_template_fields(existing, [_field("email", "Work email")])

    assert merged[0]["x_ui"] == "wide"
    assert merged[0]["label"] == "Work email"


# ---------------------------------------------------------
# Request validation
# ---------------------------------------------------------


def test_field_count_must_match_fields():
    with pytest.raises(ValueError, match="does not match"):
        validate_submitted_fields([_field("a"), _field("b")], 3)

    validate_submitted_fields([_field("a"), _field("b")], 2)
    validate_submitted_fields([_field("a")], None)


def test_field_count_requires_fields():
    with pytest.raises(ValueError, match="requires fields"):
        validate_submitted_fields(None, 5)

    validate_submitted_fields(None, None)


def test_duplicate_keys_are_rejected():
    with pytest.raises(ValueError, match="Duplicate field key"):
        validate_submitted_fields([_field("email"), _field("email")], 2)


def test_parse_template_fields_skips_invalid_entries():
    fields = parse_template_fields(
        [
            {"key": "email", "label": "Email", "type": "email"},
            {"key": "", "label": "Broken", "type": "string"},
            "not-a-dict",
        ]
    )

    assert [f.key for f in fields] == ["email"]


# ---------------------------------------------------------
# Routes
# ---------------------------------------------------------


class _FakeRows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeDB:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []
        self.added = []
        self.committed = False

    async def scalar(self, statement):
        return self._scalar

    async def scalars(self, statement):
        return _FakeRows(self._rows)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        pass

    async def commit(self):
        self.committed = True


@pytest.fixture
def client(monkeypatch):
    async def fake_resolve(key):
        return ModelSpec(
            key=key or DEFAULT_MODEL_KEY,
            label=key or DEFAULT_MODEL_KEY,
            provider="openai",
            supports_vision=True,
        )

    monkeypatch.setattr(extractions_router, "resolve_model", fake_resolve)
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
        app.dependency_overrides.pop(get_db, None)


def _template(fields):
    return SimpleNamespace(
        id="business_card_extraction",
        name="Business Card Extraction",
        category="Business cards",
        description="Extract contact details.",
        fields=fields,
        sample_doc_url=None,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def test_list_templates_includes_fields_and_count(client):
    template = _template(
        [
            {"key": "full_name", "label": "Full name", "type": "string"},
            {"key": "email", "label": "Email", "type": "email"},
        ]
    )
    db = _FakeDB(scalar=1, rows=[template])
    app.dependency_overrides[get_db] = lambda: db

    response = client.get("/templates")

    assert response.status_code == 200, response.text
    item = response.json()["data"][0]
    assert item["field_count"] == 2
    assert [f["key"] for f in item["fields"]] == ["full_name", "email"]


def test_post_extraction_appends_custom_field(client, monkeypatch):
    template = _template([{"key": "full_name", "label": "Full name", "type": "string"}])
    db = _FakeDB(scalar=template)
    app.dependency_overrides[get_db] = lambda: db

    dispatched = []
    monkeypatch.setattr(
        run_extraction,
        "apply_async",
        lambda **kwargs: dispatched.append(kwargs),
    )

    response = client.post(
        "/extractions",
        json={
            "template_id": "business_card_extraction",
            "files": [
                {
                    "url": "https://bucket/card.txt",
                    "file_name": "card.txt",
                    "file_type": "txt",
                }
            ],
            "fields": [
                {"key": "full_name", "label": "Full name", "type": "string"},
                {"key": "nickname", "label": "Nickname", "type": "string"},
            ],
            "field_count": 2,
        },
    )

    assert response.status_code == 202, response.text
    assert [f["key"] for f in template.fields] == ["full_name", "nickname"]
    assert db.committed is True
    assert len(dispatched) == 1


def test_post_extraction_rejects_field_count_mismatch(client):
    db = _FakeDB(scalar=_template([]))
    app.dependency_overrides[get_db] = lambda: db

    response = client.post(
        "/extractions",
        json={
            "template_id": "business_card_extraction",
            "files": [
                {
                    "url": "https://bucket/card.txt",
                    "file_name": "card.txt",
                    "file_type": "txt",
                }
            ],
            "fields": [{"key": "nickname", "label": "Nickname", "type": "string"}],
            "field_count": 2,
        },
    )

    assert response.status_code == 400
    assert "field_count" in response.json()["detail"]
