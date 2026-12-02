"""normalize OCR and batch enum labels to lowercase

Revision ID: d3e4f5a6b7c8
Revises: c9d0e1f2a3b4
Create Date: 2026-12-02 00:00:00.000000

The original OCR migrations created these enum types with UPPERCASE labels
(``PDF_TEXT``, ``TXT``, ``PENDING``, ...). The unified-batch migration
(805873735a30) recreates them with lowercase labels, which is what the models
send via ``values_callable``.

Some databases were stamped past 805873735a30 without the types actually
being recreated, so inserts fail with errors such as:

    invalid input value for enum document_file_type: "txt"

This migration handles both database states:

* labels are already correct -> nothing is changed;
* labels are uppercase/outdated -> the type is rebuilt with lowercase labels
  and existing rows are cast to their lowercase equivalents.

Aliases cover labels that changed beyond just case, such as ``doc`` -> ``docx``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3e4f5a6b7c8"
down_revision: str | Sequence[str] | None = "c9d0e1f2a3b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# (enum name, table, column, lowercase labels, extra old -> new aliases, default)
_ENUMS: list[tuple[str, str, str, list[str], dict[str, str], str | None]] = [
    (
        "batch_kind",
        "batches",
        "kind",
        ["document", "image", "extraction"],
        {},
        None,
    ),
    (
        "batch_status_v2",
        "batches",
        "status",
        [
            "pending",
            "processing",
            "completed",
            "partially_failed",
            "failed",
            "cancelled",
        ],
        {},
        "pending",
    ),
    (
        "document_file_type",
        "document_ocr_jobs",
        "file_type",
        ["pdf_text", "pdf_scan", "docx", "txt"],
        {"doc": "docx"},
        None,
    ),
    (
        "document_ocr_status",
        "document_ocr_jobs",
        "status",
        ["pending", "extracting", "structuring", "completed", "failed"],
        {},
        "pending",
    ),
    (
        "image_ocr_type",
        "image_ocr_jobs",
        "image_type",
        [
            "invoice",
            "receipt",
            "visiting_card",
            "hotel_menu",
            "id_card",
            "handwritten",
            "generic",
        ],
        {},
        None,
    ),
    (
        "image_ocr_status",
        "image_ocr_jobs",
        "status",
        ["pending", "processing", "completed", "failed"],
        {},
        "pending",
    ),
    (
        "extraction_ocr_job_type",
        "extractions",
        "ocr_job_type",
        ["document", "image"],
        {},
        None,
    ),
    (
        "extraction_status",
        "extractions",
        "status",
        [
            "pending",
            "ocr_running",
            "extracting",
            "completed",
            "needs_review",
            "blurry",
            "failed",
        ],
        {},
        "pending",
    ),
    (
        "analysis_status",
        "document_analyses",
        "status",
        ["pending", "processing", "completed", "failed"],
        {},
        "pending",
    ),
    (
        "image_analysis_status",
        "image_analyses",
        "status",
        ["pending", "processing", "completed", "failed"],
        {},
        "pending",
    ),
]


def _ident(value: str) -> str:
    """Quote a PostgreSQL identifier."""
    return '"' + value.replace('"', '""') + '"'


def _type_exists(bind: Connection, name: str) -> bool:
    return (
        bind.execute(
            sa.text("""
                SELECT 1
                FROM pg_type
                WHERE typname = :name
                  AND typnamespace = (
                      SELECT oid FROM pg_namespace WHERE nspname = current_schema()
                  )
                """),
            {"name": name},
        ).scalar()
        is not None
    )


def _column_exists(bind: Connection, table: str, column: str) -> bool:
    return (
        bind.execute(
            sa.text("""
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = :table
                  AND column_name = :column
                """),
            {"table": table, "column": column},
        ).scalar()
        is not None
    )


def _enum_labels(bind: Connection, name: str) -> list[str]:
    rows = bind.execute(
        sa.text("""
            SELECT e.enumlabel
            FROM pg_type t
            JOIN pg_enum e ON e.enumtypid = t.oid
            WHERE t.typname = :name
              AND t.typnamespace = (
                  SELECT oid FROM pg_namespace WHERE nspname = current_schema()
              )
            ORDER BY e.enumsortorder
            """),
        {"name": name},
    ).scalars()
    return list(rows)


def _create_type(bind: Connection, name: str, values: list[str]) -> None:
    labels = ", ".join("'" + value.replace("'", "''") + "'" for value in values)
    bind.exec_driver_sql(f"CREATE TYPE {_ident(name)} AS ENUM ({labels})")


def _lower_expression(column: str, aliases: dict[str, str]) -> str:
    expression = f"lower({_ident(column)}::text)"
    if not aliases:
        return expression

    whens = " ".join(f"WHEN '{old}' THEN '{new}'" for old, new in aliases.items())
    return f"(CASE {expression} {whens} ELSE {expression} END)"


def _set_default(
    bind: Connection, table: str, column: str, default: str | None
) -> None:
    if default is None:
        return
    bind.exec_driver_sql(
        f"ALTER TABLE {_ident(table)} ALTER COLUMN {_ident(column)} "
        f"SET DEFAULT '{default}'"
    )


def _rebuild_enum(
    bind: Connection,
    name: str,
    table: str,
    column: str,
    values: list[str],
    aliases: dict[str, str],
    default: str | None,
) -> None:
    old_name = f"{name}__old"
    expression = _lower_expression(column, aliases)

    # A default typed as the old enum can block the type change, so drop it
    # first and restore it after the new type exists.
    bind.exec_driver_sql(
        f"ALTER TABLE {_ident(table)} ALTER COLUMN {_ident(column)} DROP DEFAULT"
    )
    bind.exec_driver_sql(f"DROP TYPE IF EXISTS {_ident(old_name)}")
    bind.exec_driver_sql(f"ALTER TYPE {_ident(name)} RENAME TO {_ident(old_name)}")
    _create_type(bind, name, values)
    bind.exec_driver_sql(
        f"ALTER TABLE {_ident(table)} ALTER COLUMN {_ident(column)} "
        f"TYPE {_ident(name)} "
        f"USING ({expression})::text::{_ident(name)}"
    )
    bind.exec_driver_sql(f"DROP TYPE {_ident(old_name)}")
    _set_default(bind, table, column, default)


def upgrade() -> None:
    """Normalize the enum labels used by the OCR/batch models."""
    bind = op.get_bind()

    for name, table, column, values, aliases, default in _ENUMS:
        if not _column_exists(bind, table, column):
            continue

        if not _type_exists(bind, name):
            _create_type(bind, name, values)
            bind.exec_driver_sql(
                f"ALTER TABLE {_ident(table)} ALTER COLUMN {_ident(column)} "
                f"TYPE {_ident(name)} "
                f"USING ({_lower_expression(column, aliases)})::text::{_ident(name)}"
            )
            _set_default(bind, table, column, default)
            continue

        if set(_enum_labels(bind, name)) == set(values):
            continue

        _rebuild_enum(
            bind,
            name=name,
            table=table,
            column=column,
            values=values,
            aliases=aliases,
            default=default,
        )


def downgrade() -> None:
    """No-op.

    Restoring the UPPERCASE labels would reintroduce the bug this migration
    fixes. The lowercase labels are the correct long-term schema.
    """
