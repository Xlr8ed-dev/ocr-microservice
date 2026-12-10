"""Tests for custom extraction prompts and dynamic AI model selection."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.dependencies import CurrentUser, current_user
from app.main import app
from app.models import Extraction
from app.routers import extractions as extractions_router
from app.routers.extractions import run_extraction
from app.services.ai_models import (
    DEFAULT_MODEL_KEY,
    ModelSpec,
    UnsupportedModelError,
    _parse_catalog,
    select_model,
)
from app.services.extraction_prompts import (
    build_document_extraction_payload,
    build_image_extraction_payload,
)

# ---------------------------------------------------------
# Model catalog
# ---------------------------------------------------------


def _spec(key: str, *, provider: str = "openai", vision: bool = True) -> ModelSpec:
    return ModelSpec(
        key=key,
        label=key,
        provider=provider,
        supports_vision=vision,
    )


def test_omitted_model_uses_default():
    models = [_spec("other"), _spec(DEFAULT_MODEL_KEY)]
    assert select_model(models, None).key == DEFAULT_MODEL_KEY
    assert select_model(models, "").key == DEFAULT_MODEL_KEY
    assert select_model(models, "   ").key == DEFAULT_MODEL_KEY


def test_default_is_first_in_ordered_catalog():
    from app.services.ai_models import _ordered

    ordered = _ordered([_spec("other"), _spec(DEFAULT_MODEL_KEY)])
    assert ordered[0].key == DEFAULT_MODEL_KEY


def test_model_ids_match_exactly_and_case_insensitively():
    models = [_spec("gpt-4o"), _spec("meta-llama/llama-3.3-70b-instruct")]
    assert select_model(models, "GPT-4O").key == "gpt-4o"
    assert (
        select_model(models, "meta-llama/llama-3.3-70b-instruct").key
        == "meta-llama/llama-3.3-70b-instruct"
    )


def test_unknown_model_is_rejected():
    with pytest.raises(UnsupportedModelError, match="Unsupported model"):
        select_model([_spec("gpt-4o")], "not-a-real-model")


def test_parse_catalog_keeps_only_enabled_structured_chat_models():
    payload = {
        "success": True,
        "data": {
            "models": [
                {
                    "id": "gpt-4o",
                    "provider": "openai",
                    "capabilities": ["chat", "structured_output", "vision"],
                    "enabled": True,
                    "kind": "chat",
                    "display_name": "GPT-4o",
                },
                {
                    "id": "gpt-4o-mini",
                    "provider": "openai",
                    "capabilities": ["chat", "structured_output", "vision"],
                    "enabled": True,
                    "kind": "chat",
                },
                {
                    "id": "disabled-model",
                    "provider": "openai",
                    "capabilities": ["structured_output"],
                    "enabled": False,
                    "kind": "chat",
                },
                {
                    "id": "whisper",
                    "provider": "openai",
                    "capabilities": ["transcription"],
                    "enabled": True,
                    "kind": "transcription",
                },
            ]
        },
    }

    models = _parse_catalog(payload)

    assert [m.key for m in models] == ["gpt-4o", "gpt-4o-mini"]
    assert models[0].label == "GPT-4o"
    assert models[1].label == "gpt-4o-mini"


# ---------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------


def test_custom_prompt_is_appended_to_image_prompt():
    payload = build_image_extraction_payload(
        image_url="https://bucket/card.jpg",
        template_name="Card",
        template_description="A business card.",
        fields=[{"key": "full_name", "label": "Full name", "type": "string"}],
        model="gpt-4o",
        provider="openai",
        custom_prompt="Prefer the name printed in the largest font.",
    )

    system = payload["messages"][0]["content"][0]["text"]
    assert "ADDITIONAL USER INSTRUCTIONS" in system
    assert "Prefer the name printed in the largest font." in system
    assert payload["model"] == "gpt-4o"
    assert payload["provider"] == "openai"


def test_omitted_prompt_keeps_default_behaviour():
    payload = build_document_extraction_payload(
        document_text="Some text",
        template_name="Invoice",
        template_description="An invoice.",
        fields=[{"key": "total", "label": "Total", "type": "number"}],
        model="gpt-4o-mini",
    )

    system = payload["messages"][0]["content"]
    assert "ADDITIONAL USER INSTRUCTIONS" not in system
    assert payload["model"] == "gpt-4o-mini"


# ---------------------------------------------------------
# Routes
# ---------------------------------------------------------


class _FakeRows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeDB:
    def __init__(self, *, scalar=None):
        self._scalar = scalar
        self.added = []
        self.committed = False

    async def scalar(self, statement):
        return self._scalar

    async def scalars(self, statement):
        return _FakeRows([])

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        pass

    async def commit(self):
        self.committed = True


@pytest.fixture
def client():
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


def _template():
    return SimpleNamespace(
        id="business_card_extraction",
        name="Business Card Extraction",
        category="Business cards",
        description="Extract contact details.",
        fields=[{"key": "full_name", "label": "Full name", "type": "string"}],
        sample_doc_url=None,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _db_override(db):
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: db
    return get_db


def _file(file_type: str = "jpg") -> dict:
    return {
        "url": "https://bucket/file." + file_type,
        "file_name": "file." + file_type,
        "file_type": file_type,
    }


def _patch_catalog(monkeypatch):
    async def fake_resolve(key):
        if key and key != "gpt-4o":
            raise UnsupportedModelError(f"Unsupported model '{key}'.")
        return _spec(key or DEFAULT_MODEL_KEY, provider="openai")

    monkeypatch.setattr(extractions_router, "resolve_model", fake_resolve)


def test_post_stores_custom_prompt_and_model(client, monkeypatch):
    db = _FakeDB(scalar=_template())
    get_db = _db_override(db)
    _patch_catalog(monkeypatch)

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
            "files": [_file("jpg")],
            "prompt": "  Focus on the mobile number.  ",
            "model": "gpt-4o",
        },
    )

    try:
        assert response.status_code == 202, response.text
    finally:
        app.dependency_overrides.pop(get_db, None)

    extraction = next(obj for obj in db.added if isinstance(obj, Extraction))
    assert extraction.ai_model == "gpt-4o"
    assert extraction.ai_provider == "openai"
    assert extraction.custom_prompt == "Focus on the mobile number."
    assert db.committed is True
    assert len(dispatched) == 1


def test_post_without_prompt_uses_default_behaviour(client, monkeypatch):
    db = _FakeDB(scalar=_template())
    get_db = _db_override(db)
    _patch_catalog(monkeypatch)
    monkeypatch.setattr(run_extraction, "apply_async", lambda **kwargs: None)

    response = client.post(
        "/extractions",
        json={
            "template_id": "business_card_extraction",
            "files": [_file("jpg")],
        },
    )

    try:
        assert response.status_code == 202, response.text
    finally:
        app.dependency_overrides.pop(get_db, None)

    extraction = next(obj for obj in db.added if isinstance(obj, Extraction))
    assert extraction.ai_model == DEFAULT_MODEL_KEY
    assert extraction.custom_prompt is None


def test_blank_prompt_is_treated_as_no_prompt(client, monkeypatch):
    db = _FakeDB(scalar=_template())
    get_db = _db_override(db)
    _patch_catalog(monkeypatch)
    monkeypatch.setattr(run_extraction, "apply_async", lambda **kwargs: None)

    response = client.post(
        "/extractions",
        json={
            "template_id": "business_card_extraction",
            "files": [_file("jpg")],
            "prompt": "   ",
        },
    )

    try:
        assert response.status_code == 202, response.text
    finally:
        app.dependency_overrides.pop(get_db, None)

    extraction = next(obj for obj in db.added if isinstance(obj, Extraction))
    assert extraction.custom_prompt is None


def test_post_rejects_unknown_model(client, monkeypatch):
    db = _FakeDB(scalar=_template())
    get_db = _db_override(db)
    _patch_catalog(monkeypatch)

    response = client.post(
        "/extractions",
        json={
            "template_id": "business_card_extraction",
            "files": [_file("jpg")],
            "model": "totally-unknown",
        },
    )

    try:
        assert response.status_code == 400
        assert "Unsupported model" in response.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_models_endpoint_lists_catalog(client, monkeypatch):
    async def fake_list_models():
        return [_spec(DEFAULT_MODEL_KEY), _spec("gpt-4o")]

    monkeypatch.setattr(extractions_router, "list_models", fake_list_models)

    response = client.get("/extractions/models")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["default"] == DEFAULT_MODEL_KEY
    assert [m["key"] for m in body["data"]] == [DEFAULT_MODEL_KEY, "gpt-4o"]
    assert body["data"][0]["is_default"] is True
