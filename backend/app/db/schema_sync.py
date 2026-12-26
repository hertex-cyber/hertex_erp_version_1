"""Synchronise existing schemas with the current SQLAlchemy metadata.

Production deployments should run Alembic migrations. This helper exists for
development/demo databases that were originally created with
``AUTO_CREATE_TABLES``: ``create_all`` adds missing tables but never adds new
columns to tables that already exist. When that drift accumulates, queries fail
because the ORM selects columns the database does not have yet.

The synchroniser only adds missing tables, columns and indexes, and widens
existing PostgreSQL string columns when metadata requires more characters. It
never drops columns or narrows types, so existing data is preserved.
"""

import logging
from pathlib import Path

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
from sqlalchemy.schema import CreateIndex

from app.db.registry import Base

logger = logging.getLogger("hertex.schema_sync")


def _quote(conn: Connection, value: str) -> str:
    return conn.dialect.identifier_preparer.quote(value)


def _python_default(column):
    arg = getattr(getattr(column, "default", None), "arg", None)
    while getattr(arg, "__closure__", None):
        cells = [cell.cell_contents for cell in arg.__closure__]
        if len(cells) != 1:
            break
        arg = cells[0]
    return arg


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
        return "'[]'" if _python_default(column) is list else "'{}'"
    if isinstance(column_type, DateTime):
        return "CURRENT_TIMESTAMP"
    if isinstance(column_type, Date):
        return "CURRENT_DATE"
    if isinstance(column_type, LargeBinary):
        return "''"
    if isinstance(column_type, (String, Text)):
        return "''"
    return None


def repair_json_list_defaults(conn: Connection) -> list[str]:
    """Repair legacy JSON list columns that were created with the `{}` default."""
    repaired: list[str] = []
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if not isinstance(column.type, JSON) or _python_default(column) is not list:
                continue
            table_sql = _quote(conn, table.name)
            column_sql = _quote(conn, column.name)
            result = conn.execute(
                text(
                    f"UPDATE {table_sql} SET {column_sql} = '[]' "
                    f"WHERE TRIM(CAST({column_sql} AS TEXT)) IN ('{{}}', 'null')"
                )
            )
            if result.rowcount:
                repaired.append(f"{table.name}.{column.name}:{result.rowcount}")
    return repaired


def _widen_column_if_needed(
    conn: Connection,
    table_name: str,
    column,
    existing_column: dict,
) -> bool:
    if conn.dialect.name != "postgresql" or not isinstance(column.type, String):
        return False
    model_length = getattr(column.type, "length", None)
    existing_length = getattr(existing_column.get("type"), "length", None)
    if not model_length or not existing_length or model_length <= existing_length:
        return False
    target_type = f"VARCHAR({int(model_length)})"
    ddl = (
        f"ALTER TABLE {_quote(conn, table_name)} "
        f"ALTER COLUMN {_quote(conn, column.name)} "
        f"TYPE {target_type} USING {_quote(conn, column.name)}::{target_type}"
    )
    try:
        conn.execute(text(ddl))
    except Exception as exc:
        logger.warning(
            "schema_sync.widen_column_skipped table=%s column=%s error=%s",
            table_name,
            column.name,
            exc,
        )
        return False
    return True


def sync_schema(conn: Connection) -> list[str]:
    """Create missing tables, add missing columns/indexes and widen strings.

    Returns a list of added ``table.column`` names.
    """
    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    missing_tables = [
        table for table in Base.metadata.sorted_tables if table.name not in existing_tables
    ]
    if missing_tables:
        Base.metadata.create_all(bind=conn, tables=missing_tables, checkfirst=False)
        existing_tables.update(table.name for table in missing_tables)

    inspector = inspect(conn)
    existing_columns_by_table = inspector.get_multi_columns()
    existing_indexes_by_table = inspector.get_multi_indexes()
    added_columns: list[str] = []
    widened_columns: list[str] = []

    for table in Base.metadata.tables.values():
        if table.name not in existing_tables:
            continue
        table_key = (table.schema, table.name)
        columns_info = existing_columns_by_table.get(table_key)
        if columns_info is None:
            columns_info = next(
                (
                    value
                    for (_, name), value in existing_columns_by_table.items()
                    if name == table.name
                ),
                [],
            )
        existing_columns_by_name = {
            column_info["name"]: column_info for column_info in columns_info
        }
        existing_columns = set(existing_columns_by_name)
        for column in table.columns:
            if column.name in existing_columns:
                if _widen_column_if_needed(
                    conn,
                    table.name,
                    column,
                    existing_columns_by_name[column.name],
                ):
                    widened_columns.append(f"{table.name}.{column.name}")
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
            ddl_parts = [
                f"ALTER TABLE {_quote(conn, table.name)} "
                f"ADD COLUMN {_quote(conn, column.name)} {type_sql}"
            ]
            if default_sql is not None:
                ddl_parts.append(f"DEFAULT {default_sql}")
            ddl_parts.append(nullability)
            try:
                conn.execute(text(" ".join(ddl_parts)))
            except Exception as exc:
                logger.warning(
                    "schema_sync.add_column_skipped table=%s column=%s error=%s",
                    table.name,
                    column.name,
                    exc,
                )
                continue
            added_columns.append(f"{table.name}.{column.name}")
            existing_columns.add(column.name)

        indexes_info = existing_indexes_by_table.get((None, table.name))
        if indexes_info is None:
            indexes_info = next(
                (
                    value
                    for (_, name), value in existing_indexes_by_table.items()
                    if name == table.name
                ),
                [],
            )
        existing_indexes = {index["name"] for index in indexes_info}
        for index in table.indexes:
            if not index.name or index.name in existing_indexes:
                continue
            try:
                conn.execute(text(str(CreateIndex(index).compile(dialect=conn.dialect))))
            except Exception as exc:
                logger.warning(
                    "schema_sync.index_creation_skipped table=%s index=%s error=%s",
                    table.name,
                    index.name,
                    exc,
                )

    repaired_columns = repair_json_list_defaults(conn)

    if added_columns:
        logger.info(
            "schema_sync.added_columns count=%s columns=%s",
            len(added_columns),
            ",".join(added_columns),
        )
    if widened_columns:
        logger.info(
            "schema_sync.widened_columns count=%s columns=%s",
            len(widened_columns),
            ",".join(widened_columns),
        )
    if repaired_columns:
        logger.info(
            "schema_sync.repaired_json_list_columns count=%s columns=%s",
            len(repaired_columns),
            ",".join(repaired_columns),
        )
    return added_columns


def _alembic_head() -> str | None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_dir = Path(__file__).resolve().parents[2]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    return ScriptDirectory.from_config(config).get_current_head()


def stamp_alembic_head(conn: Connection) -> str | None:
    """Mark the repaired schema as current without opening another DB connection."""
    head = _alembic_head()
    if not head:
        return None
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS alembic_version "
            "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
        )
    )
    conn.execute(text("DELETE FROM alembic_version"))
    conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:head)"), {"head": head})
    return head
