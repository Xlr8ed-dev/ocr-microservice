"""repair OCR enum labels (missing revision)

Revision ID: c9d0e1f2a3b4
Revises: f1a2b3c4d5e6
Create Date: 2026-12-02 00:00:00.000000

This revision was applied to some databases, but its source file was never
committed, so Alembic cannot resolve those databases past ``c9d0e1f2a3b4``.

It is restored here as a compatibility stub. The actual, idempotent enum
normalization is performed by the next migration (``d3e4f5a6b7c8``), which
handles both already-correct and uppercase/outdated enum labels.
"""

from collections.abc import Sequence

revision: str = "c9d0e1f2a3b4"
down_revision: str | Sequence[str] | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No-op; normalization is handled by the following migration."""


def downgrade() -> None:
    """No-op."""
