"""Synchronise existing schemas with the current SQLAlchemy metadata.

Production deployments should run Alembic migrations. This helper exists for
development/demo databases that were originally created with
``AUTO_CREATE_TABLES``: ``create_all`` adds missing tables but never adds new
columns to tables that already exist. When that drift accumulates, queries fail
because the ORM selects columns the database does not have yet.

The synchroniser only adds missing tables, columns and indexes. It never drops
or alters existing columns, so existing data is preserved.
"""

import logging

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    inspect,
    text,
)
from sqlalchemy.engine import Connection

from app.db.registry import Base

logger = logging.getLogger("hertex.schema_sync")


def _quote(conn: Connection, value: str) -> str:
    return conn.dialect.identifier_preparer.quote(value)


def _default_sql(conn: Connection, column) -> str | None:
    if column.server_default is not None:
        arg = column.server_default.arg
        try:
            return str(
                arg.compile(
                    dialect=conn.dialect,
                    compile_kwargs={"literal_binds": True},
                )
            )
        except Exception:
            return str(arg)

    if column.nullable:
        return None

    column_type = column.type
    dialect = conn.dialect.name
    if isinstance(column_type, Boolean):
        return "false" if dialect in {"postgresql", "sqlite"} else "0"
    if isinstance(column_type, (Integer, Numeric, Float)):
        return "0"
    if isinstance(column_type, JSON):
        return "'{}'"
    if isinstance(column_type, DateTime):
        return "CURRENT_TIMESTAMP"
    if isinstance(column_type, Date):
        return "CURRENT_DATE"
    if isinstance(column_type, LargeBinary):
        return "''"
    if isinstance(column_type, (String, Text)):
        return "''"
    return None


def sync_schema(conn: Connection) -> list[str]:
    """Create missing tables and add missing columns/indexes.

    Returns a list of added ``table.column`` names.
    """
    Base.metadata.create_all(bind=conn)
    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    added_columns: list[str] = []

    for table in Base.metadata.tables.values():
        if table.name not in existing_tables:
            continue
        existing_columns = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing_columns:
                continue
            type_sql = column.type.compile(dialect=conn.dialect)
            default_sql = _default_sql(conn, column)
            if not column.nullable and default_sql is None:
                nullability = "NULL"
                logger.warning(
                    "schema_sync.adding_nullable_column_without_default table=%s column=%s",
                    table.name,
                    column.name,
                )
            else:
                nullability = "NULL" if column.nullable else "NOT NULL"
            parts = [
                f"ALTER TABLE {_quote(conn, table.name)} ADD COLUMN {_quote(conn, column.name)} {type_sql}"
            ]
            if default_sql is not None:
                parts.append(f"DEFAULT {default_sql}")
            parts.append(nullability)
            conn.execute(text(" ".join(parts)))
            added_columns.append(f"{table.name}.{column.name}")
            existing_columns.add(column.name)
        for index in table.indexes:
            try:
                index.create(conn, checkfirst=True)
            except Exception:
                logger.warning(
                    "schema_sync.index_creation_skipped table=%s index=%s",
                    table.name,
                    index.name,
                    exc_info=True,
                )

    if added_columns:
        logger.info(
            "schema_sync.added_columns count=%s columns=%s",
            len(added_columns),
            ",".join(added_columns),
        )
    return added_columns
