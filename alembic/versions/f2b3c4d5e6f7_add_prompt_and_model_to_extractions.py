"""add custom prompt and ai model to extractions

Revision ID: f2b3c4d5e6f7
Revises: d3e4f5a6b7c8
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2b3c4d5e6f7"
down_revision: str | Sequence[str] | None = "d3e4f5a6b7c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "extractions",
        sa.Column(
            "ai_model",
            sa.String(length=64),
            nullable=False,
            server_default="gpt-4o-mini",
        ),
    )
    op.add_column(
        "extractions",
        sa.Column(
            "ai_provider",
            sa.String(length=64),
            nullable=False,
            server_default="openai",
        ),
    )
    op.add_column(
        "extractions",
        sa.Column("custom_prompt", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("extractions", "custom_prompt")
    op.drop_column("extractions", "ai_provider")
    op.drop_column("extractions", "ai_model")
