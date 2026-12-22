"""
Load trusted .sql files from disk and execute them against PostgreSQL.

SECURITY: only files inside SQL_DIR are ever read, and their contents are
passed to the driver verbatim. No user input is interpolated into SQL here.
"""
from __future__ import annotations

import hashlib
import logging
import re
from functools import lru_cache
from pathlib import Path

from django.db import connection, connections

logger = logging.getLogger(__name__)

SQL_DIR = Path(__file__).resolve().parent / "sql"
_DOLLAR_TAG = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")


# ------------------------------------------------------------------ reading
def sql_path(name: str, *, subdir: str = "") -> Path:
    """Resolve a .sql file, refusing anything that escapes SQL_DIR."""
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", name):
        raise ValueError(f"Unsafe SQL file name: {name!r}")
    base = (SQL_DIR / subdir) if subdir else SQL_DIR
    path = (base / (name if name.endswith(".sql") else f"{name}.sql")).resolve()
    if not path.is_relative_to(SQL_DIR.resolve()):     # path-traversal guard
        raise ValueError(f"SQL file outside SQL_DIR: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"Missing SQL file: {path}")
    return path


@lru_cache(maxsize=64)
def read_sql(name: str, *, subdir: str = "") -> str:
    return sql_path(name, subdir=subdir).read_text(encoding="utf-8")


def sql_checksum(name: str, *, subdir: str = "") -> str:
    return hashlib.sha256(read_sql(name, subdir=subdir).encode()).hexdigest()


# ---------------------------------------------------------------- splitting
def split_statements(sql: str) -> list[str]:
    """
    Split on ';' while respecting $$...$$ / $tag$...$tag$ bodies, '...' and
    "..." literals, -- line comments and /* */ blocks.
    Required because PL/pgSQL bodies are full of semicolons.
    """
    stmts: list[str] = []
    buf: list[str] = []
    tag: str | None = None
    i, n = 0, len(sql)

    while i < n:
        ch = sql[i]

        if tag:                                   # inside a dollar-quoted body
            if sql.startswith(tag, i):
                buf.append(tag); i += len(tag); tag = None
            else:
                buf.append(ch); i += 1
            continue

        if sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j == -1 else j
            buf.append(sql[i:j]); i = j; continue

        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j == -1 else j + 2
            buf.append(sql[i:j]); i = j; continue

        if ch in "'\"":
            j = i + 1
            while j < n:
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:   # doubled quote
                        j += 2; continue
                    j += 1; break
                if sql[j] == "\\" and ch == "'":
                    j += 2; continue
                j += 1
            buf.append(sql[i:j]); i = j; continue

        m = _DOLLAR_TAG.match(sql, i)
        if m:
            tag = m.group(0); buf.append(tag); i = m.end(); continue

        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []; i += 1; continue

        buf.append(ch); i += 1

    stmt = "".join(buf).strip()
    if stmt:
        stmts.append(stmt)
    return stmts


# --------------------------------------------------------------- executing
def execute_sql_file(name: str, *, subdir: str = "", using: str = "default",
                     split: bool = False, dry_run: bool = False) -> int:
    """
    Execute a .sql file. Returns the number of statements run.

    split=False  -> send the whole file in one round trip (psycopg allows
                    multiple statements; they run in one implicit transaction).
    split=True   -> run statement by statement (needed for CREATE INDEX
                    CONCURRENTLY, VACUUM, or when you want per-statement logs).
    """
    sql = read_sql(name, subdir=subdir)
    statements = split_statements(sql) if split else [sql]

    if dry_run:
        for s in statements:
            logger.info("[dry-run] %s", s.splitlines()[0][:100])
        return len(statements)

    conn = connections[using]
    with conn.cursor() as cur:
        for stmt in statements:
            logger.debug("Executing %s: %s", name, stmt.splitlines()[0][:100])
            cur.execute(stmt)
    logger.info("Applied %s (%d statement(s), sha=%s)",
                name, len(statements), sql_checksum(name, subdir=subdir)[:12])
    return len(statements)


def function_exists(name: str, *, using: str = "default") -> bool:
    """Introspection helper — parameterised, never string-formatted."""
    with connections[using].cursor() as cur:
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE p.proname = %s AND n.nspname = ANY(current_schemas(false)))",
            [name],
        )
        return cur.fetchone()[0]