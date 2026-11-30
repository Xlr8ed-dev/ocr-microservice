from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

import app.tasks.analysis_tasks
import app.tasks.celery_app
import app.tasks.document_tasks
import app.tasks.extraction_tasks
import app.tasks.image_tasks
import app.tasks.ocr_tasks
import app.tasks.workflow_tasks
from app.admin import setup_admin
from app.clients.http import clients
from app.config import settings
from app.routers import (
    analysis,
    auth,
    batch,
    documents,
    events,
    extractions,
    files,
    flows,
    images,
    internal,
    ocr,
    stats,
    templates,
    uploads,
    visitors,
    workflows,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await clients.startup()
    yield
    await clients.shutdown()


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.PROJECT_VERSION,
    docs_url="/docs" if settings.DOCS_ENABLED else None,
    redoc_url="/redoc" if settings.DOCS_ENABLED else None,
    openapi_url="/openapi.json" if settings.DOCS_ENABLED else None,
    lifespan=lifespan,
    # root_path is not set here. If the API is served under a path behind a
    # proxy, pass that path to the server: uvicorn --root-path /your-path
)

if settings.cors_allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        # Browsers refuse "*" together with credentials, so cookies are only
        # allowed when specific sites are listed.
        allow_credentials=settings.cors_allowed_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
        # Lets the frontend read the file name of an exported download.
        expose_headers=["Content-Disposition", "Content-Length"],
        max_age=600,
    )

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.ADMIN_SECRET_KEY,
    session_cookie="ocr_admin_session",
    max_age=3600,
)


# --- Authorize dialog: bearer + user_id + device fingerprint ----------
#
# The dependencies declare the bearer via HTTPBearer (which becomes a security
# requirement automatically) but read X-User-Id and X-Device-Fingerprint as
# plain headers. Without the post-processing below Swagger shows those two as
# per-endpoint input fields instead of letting users fill them once in the
# "Available authorizations" dialog. Three security schemes bound together
# (AND) means every protected request is sent with all three values.


def _install_openapi_authorizations() -> None:
    if settings.AUTH_MODE != "auth_service":
        return

    _original_openapi = app.openapi

    def custom_openapi():
        if app.openapi_schema:
            return app.openapi_schema

        schema = _original_openapi()
        components = schema.setdefault("components", {})
        schemes = components.setdefault("securitySchemes", {})
        schemes["XDeviceFingerprint"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-Device-Fingerprint",
            "description": (
                "The device fingerprint the access token was bound to at "
                "login. Must be the same value for every request."
            ),
        }
        schemes["XUserId"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-User-Id",
            "description": (
                "The auth-service user UUID (auth_user_id from /auth/me). "
                "Verified against the token's subject; a mismatch is a 401."
            ),
        }

        # One requirement object whose map has all three schemes = ALL three
        # must be supplied (AND). Keeping HTTPBearer in the same object is what
        # makes Swagger's Authorize dialog store and attach all of them at
        # once.
        requirement = [
            {"HTTPBearer": [], "XDeviceFingerprint": [], "XUserId": []},
        ]

        for operations in schema.get("paths", {}).values():
            for method, operation in operations.items():
                if method not in ("get", "post", "put", "patch", "delete"):
                    continue
                if not operation.get("security"):
                    continue  # public or service-token routes stay untouched

                operation["security"] = requirement
                # Drop the now-redundant per-endpoint header fields.
                operation["parameters"] = [
                    parameter
                    for parameter in operation.get("parameters", [])
                    if not (
                        parameter.get("in") == "header"
                        and parameter.get("name")
                        in ("X-User-Id", "X-Device-Fingerprint")
                    )
                ]

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi


# --- API routers ---------------------------------------------------
app.include_router(auth.router)
app.include_router(events.router)
app.include_router(visitors.router)
app.include_router(workflows.router)
app.include_router(internal.router)
app.include_router(flows.router)
app.include_router(documents.router)
app.include_router(images.router)
app.include_router(ocr.router)
app.include_router(analysis.router)
app.include_router(templates.router)
app.include_router(extractions.router)
app.include_router(stats.router)
app.include_router(batch.router)
app.include_router(uploads.router)
app.include_router(files.router)

# Must run AFTER all routers are included so the first /openapi.json build
# sees every route.
_install_openapi_authorizations()

# --- Admin ---------------------------------------------------------
setup_admin(app)


# --- Health --------------------------------------------------------
@app.get("/healthz", tags=["Health"])
async def healthz() -> dict:
    return {"status": "ok"}


@app.get("/readyz", tags=["Health"])
async def readyz() -> dict:
    return {"status": "ok"}
