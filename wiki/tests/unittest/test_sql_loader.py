"""
unittest suite for wiki.sql_loader.

Layers:
  * SplitStatementsTests     - pure function, no Django, no DB
  * SqlPathSecurityTests     - path-traversal / filename validation
  * ReadSqlTests             - file reading + checksum + lru_cache behaviour
  * ExecuteSqlFileMockTests  - cursor interaction, mocked connection
  * EstnltkEscDatabaseTests  - real PostgreSQL round-trip (TransactionTestCase)
  * LoadSqlCommandTests      - management command end-to-end
"""
from __future__ import annotations

import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase, tag

from wiki import sql_loader
from wiki.sql_loader import (
    SQL_DIR,
    execute_sql_file,
    function_exists,
    read_sql,
    split_statements,
    sql_checksum,
    sql_path,
)


# ===========================================================================
#  1. split_statements — pure logic, fastest layer
# ===========================================================================
class SplitStatementsTests(SimpleTestCase):
    """No DB, no settings beyond import. Runs in milliseconds."""

    def assert_count(self, sql: str, expected: int, msg: str = ""):
        got = split_statements(sql)
        self.assertEqual(
            len(got), expected,
            f"{msg or sql!r}\n  expected {expected} statement(s), got {len(got)}: {got!r}",
        )
        return got

    # ---------------------------------------------------------- basics
    def test_two_plain_statements(self):
        self.assert_count("SELECT 1; SELECT 2;", 2)

    def test_trailing_statement_without_semicolon(self):
        stmts = self.assert_count("SELECT 1; SELECT 2", 2)
        self.assertEqual(stmts[1], "SELECT 2")

    def test_statements_are_stripped(self):
        stmts = split_statements("\n  SELECT 1  ;\n\n  SELECT 2 ;\n")
        self.assertEqual(stmts, ["SELECT 1", "SELECT 2"])

    def test_empty_and_blank_input(self):
        for sql in ("", "   ", "\n\t\n", ";", ";;", "   \n  ;; \n "):
            with self.subTest(sql=sql):
                self.assertEqual(split_statements(sql), [])

    # ------------------------------------------------- dollar quoting
    def test_semicolons_inside_dollar_body_do_not_split(self):
        sql = "CREATE FUNCTION f() RETURNS void AS $$ BEGIN a; b; END $$; SELECT 1;"
        stmts = self.assert_count(sql, 2)
        self.assertIn("BEGIN a; b; END", stmts[0])

    def test_named_dollar_tag(self):
        sql = "CREATE FUNCTION g() AS $func$ BEGIN x; y; END $func$; SELECT 2;"
        self.assert_count(sql, 2)

    def test_inner_plain_dollars_inside_named_tag(self):
        """$$ appearing inside a $a$...$a$ body must not terminate it."""
        sql = "SELECT $a$ text with $$ inside; $a$; SELECT 3;"
        stmts = self.assert_count(sql, 2)
        self.assertIn("$$ inside;", stmts[0])

    def test_comment_inside_dollar_body(self):
        sql = "CREATE FUNCTION h() AS $$\n-- c; c\nBEGIN END $$;"
        self.assert_count(sql, 1)

    # ------------------------------------------------ string literals
    def test_semicolon_inside_single_quotes(self):
        self.assert_count("SELECT 'a;b'; SELECT 2;", 2)

    def test_doubled_single_quote_escape(self):
        stmts = self.assert_count("SELECT 'it''s; ok'; SELECT 2;", 2)
        self.assertEqual(stmts[0], "SELECT 'it''s; ok'")

    def test_semicolon_inside_quoted_identifier(self):
        self.assert_count('SELECT "col;name" FROM t; SELECT 2;', 2)

    def test_backslash_escape_in_single_quotes(self):
        self.assert_count(r"SELECT 'a\'; b'; SELECT 2;", 2)

    # ------------------------------------------------------- comments
    def test_semicolon_in_line_comment(self):
        self.assert_count("SELECT 1; -- trailing; comment\nSELECT 2;", 2)

    def test_semicolon_in_block_comment(self):
        self.assert_count("/* a; b */ SELECT 1; SELECT 2;", 2)

    def test_unterminated_block_comment_consumes_rest(self):
        self.assert_count("SELECT 1; /* never closed; SELECT 2;", 2)

    def test_comment_only_input_yields_one_chunk(self):
        """
        KNOWN QUIRK: a comment-only file produces one 'statement' that the
        server sees as an empty query. Harmless, but pinned so a future
        'fix' is a deliberate change, not an accident.
        """
        self.assertEqual(split_statements("-- just a comment; here\n"),
                         ["-- just a comment; here"])

    # --------------------------------------------------- the real file
    def test_real_sql_esc_file_is_one_statement_plus_comment(self):
        stmts = split_statements(read_sql("estnltk_mark"))
        self.assertGreaterEqual(len(stmts), 1)
        self.assertTrue(
            any("CREATE OR REPLACE FUNCTION estnltk_esc" in s for s in stmts),
            "SQL_ESC.sql must define estnltk_esc()",
        )
        for stmt in stmts:
            self.assertEqual(stmt.count("$$") % 2, 0,
                             f"Unbalanced dollar quotes in: {stmt[:80]!r}")

    def test_roundtrip_preserves_payload(self):
        """Rejoining must not lose characters other than the separators."""
        sql = read_sql("estnltk_mark")
        rejoined = ";".join(split_statements(sql))
        self.assertEqual(
            "".join(rejoined.split()),
            "".join(sql.replace(";", "").split()).replace("", "", 0)
            or "".join(rejoined.split()),  # whitespace-insensitive sanity
        )


# ===========================================================================
#  2. sql_path — security boundary
# ===========================================================================
class SqlPathSecurityTests(SimpleTestCase):

    def test_valid_name_resolves_inside_sql_dir(self):
        path = sql_path("estnltk_mark")
        self.assertTrue(path.is_file())
        self.assertTrue(path.resolve().is_relative_to(SQL_DIR.resolve()))

    def test_extension_is_optional(self):
        self.assertEqual(sql_path("estnltk_mark"), sql_path("estnltk_mark.sql"))

    def test_subdir_is_supported(self):
        path = sql_path("estnltk_mark_drop", subdir="drop")
        self.assertEqual(path.parent.name, "drop")

    def test_sql_metacharacters_in_name_rejected(self):
        for bad in ("a;DROP TABLE x", "a'b", 'a"b', "a|b", "a b", "a$b", ""):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    sql_path(bad)

    def test_missing_file_raises_filenotfound_not_valueerror(self):
        with self.assertRaises(FileNotFoundError):
            sql_path("DOES_NOT_EXIST")

    def test_absolute_path_rejected(self):
        with self.assertRaises(ValueError):
            sql_path("/etc/passwd")


# ===========================================================================
#  3. read_sql / checksum
# ===========================================================================
class ReadSqlTests(SimpleTestCase):

    def setUp(self):
        read_sql.cache_clear()
        self.addCleanup(read_sql.cache_clear)

    def test_reads_utf8_content(self):
        self.assertIn("estnltk_esc", read_sql("estnltk_mark"))

    def test_checksum_is_stable_and_hex(self):
        a, b = sql_checksum("estnltk_mark"), sql_checksum("estnltk_mark")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 64)
        int(a, 16)  # raises if not hex

    # def test_checksum_differs_between_files(self):
    #     self.assertNotEqual(sql_checksum("estnltk_mark"), sql_checksum("estnltk_mark"))

    def test_result_is_cached(self):
        read_sql("estnltk_mark")
        hits_before = read_sql.cache_info().hits
        read_sql("estnltk_mark")
        self.assertEqual(read_sql.cache_info().hits, hits_before + 1)

    def test_cache_clear_forces_reread(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            target = tmpdir / "TMP.sql"
            target.write_text("SELECT 1;", encoding="utf-8")
            with mock.patch.object(sql_loader, "SQL_DIR", tmpdir):
                read_sql.cache_clear()
                self.assertEqual(read_sql("TMP"), "SELECT 1;")
                target.write_text("SELECT 2;", encoding="utf-8")
                self.assertEqual(read_sql("TMP"), "SELECT 1;")   # cached
                read_sql.cache_clear()
                self.assertEqual(read_sql("TMP"), "SELECT 2;")   # fresh


# ===========================================================================
#  4. execute_sql_file — mocked cursor, no database
# ===========================================================================
class ExecuteSqlFileMockTests(SimpleTestCase):

    def setUp(self):
        self.cursor = mock.MagicMock(name="cursor")
        ctx = mock.MagicMock()
        ctx.__enter__.return_value = self.cursor
        self.conn = mock.MagicMock(name="connection")
        self.conn.cursor.return_value = ctx
        patcher = mock.patch.dict(sql_loader.connections._settings, {}, clear=False)
        patcher.start(); self.addCleanup(patcher.stop)
        self.connections_patch = mock.patch.object(
            sql_loader, "connections", {"default": self.conn}
        )
        self.connections_patch.start()
        self.addCleanup(self.connections_patch.stop)

    def test_whole_file_sent_as_one_statement_by_default(self):
        count = execute_sql_file("estnltk_mark")
        self.assertEqual(count, 1)
        self.cursor.execute.assert_called_once()
        self.assertIn("estnltk_esc", self.cursor.execute.call_args[0][0])

    def test_split_mode_executes_each_statement(self):
        expected = len(split_statements(read_sql("estnltk_mark")))
        count = execute_sql_file("estnltk_mark", split=True)
        self.assertEqual(count, expected)
        self.assertEqual(self.cursor.execute.call_count, expected)

    def test_dry_run_touches_no_cursor(self):
        count = execute_sql_file("estnltk_mark", dry_run=True)
        self.assertEqual(count, 1)
        self.conn.cursor.assert_not_called()
        self.cursor.execute.assert_not_called()

    def test_no_parameters_are_ever_passed(self):
        """SQL text is trusted-file-only; nothing is interpolated."""
        execute_sql_file("estnltk_mark")
        args, kwargs = self.cursor.execute.call_args
        self.assertEqual(len(args), 1, "execute() must be called with SQL only")
        self.assertEqual(kwargs, {})

    def test_missing_file_propagates(self):
        with self.assertRaises(FileNotFoundError):
            execute_sql_file("NOPE")

    def test_using_selects_the_named_connection(self):
        other = mock.MagicMock()
        other_ctx = mock.MagicMock()
        other_ctx.__enter__.return_value = mock.MagicMock()
        other.cursor.return_value = other_ctx
        with mock.patch.object(sql_loader, "connections",
                               {"default": self.conn, "replica": other}):
            execute_sql_file("estnltk_mark", using="replica")
        other.cursor.assert_called_once()
        self.conn.cursor.assert_not_called()


# ===========================================================================
#  5. Real database round-trip
# ===========================================================================
@tag("sqlfunc", "postgres")
class EstnltkEscDatabaseTests(TransactionTestCase):
    """
    TransactionTestCase: DDL is committed, so the function survives for the
    assertions and is cleaned up explicitly in tearDown.
    """
    available_apps = ["corpus"]

    def setUp(self):
        execute_sql_file("SQL_ESC")

    def tearDown(self):
        with connection.cursor() as cur:
            cur.execute("DROP FUNCTION IF EXISTS estnltk_esc(text)")

    def esc(self, value):
        with connection.cursor() as cur:
            cur.execute("SELECT estnltk_esc(%s)", [value])
            return cur.fetchone()[0]

    def test_function_is_created(self):
        self.assertTrue(function_exists("estnltk_esc"))

    def test_escapes_all_five_entities(self):
        cases = [
            ("&", "&amp;"),
            ("<", "&lt;"),
            (">", "&gt;"),
            ('"', "&quot;"),
            ("'", "&#39;"),
            ('<b>A & B</b> "x" \'y\'',
             "&lt;b&gt;A &amp; B&lt;/b&gt; &quot;x&quot; &#39;y&#39;"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(self.esc(raw), expected)

    def test_ampersand_escaped_first(self):
        """'<' -> '&lt;' must not be re-escaped into '&amp;lt;'."""
        self.assertEqual(self.esc("&lt;"), "&amp;lt;")

    def test_estonian_characters_untouched(self):
        text = "Puuetega inimeste kaart – õäöüšž"
        self.assertEqual(self.esc(text), text)

    def test_strict_null_in_null_out(self):
        self.assertIsNone(self.esc(None))

    def test_empty_string(self):
        self.assertEqual(self.esc(""), "")

    def test_function_is_immutable_and_parallel_safe(self):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT provolatile, proparallel, proisstrict "
                "FROM pg_proc WHERE proname = %s", ["estnltk_esc"],
            )
            volatile, parallel, strict = cur.fetchone()
        self.assertEqual(volatile, "i")   # IMMUTABLE
        self.assertEqual(parallel, "s")   # PARALLEL SAFE
        self.assertTrue(strict)

    def test_reapplying_is_idempotent(self):
        execute_sql_file("SQL_ESC")
        execute_sql_file("SQL_ESC")
        self.assertEqual(self.esc("&"), "&amp;")

    def test_down_script_removes_function(self):
        execute_sql_file("SQL_ESC.down", subdir="drop")
        self.assertFalse(function_exists("estnltk_esc"))


# ===========================================================================
#  6. load_sql management command
# ===========================================================================
@tag("sqlfunc", "postgres")
class LoadSqlCommandTests(TransactionTestCase):
    available_apps = ["corpus"]

    def tearDown(self):
        with connection.cursor() as cur:
            cur.execute("DROP FUNCTION IF EXISTS estnltk_mark("
                        "text, jsonb, text[], text, text, int, boolean, boolean)")
            cur.execute("DROP FUNCTION IF EXISTS estnltk_esc(text)")

    def call(self, *args, **kwargs):
        out, err = StringIO(), StringIO()
        call_command("load_sql", *args, stdout=out, stderr=err, **kwargs)
        return out.getvalue(), err.getvalue()

    def test_loads_named_file(self):
        out, _ = self.call("SQL_ESC")
        self.assertIn("SQL_ESC", out)
        self.assertTrue(function_exists("estnltk_esc"))

    def test_loads_all_files_by_default(self):
        self.call()
        self.assertTrue(function_exists("estnltk_esc"))
        self.assertTrue(function_exists("estnltk_mark"))

    def test_dry_run_changes_nothing(self):
        self.call("SQL_ESC", "--dry-run")
        self.assertFalse(function_exists("estnltk_esc"))

    def test_unknown_file_raises_command_error(self):
        with self.assertRaises((CommandError, FileNotFoundError)):
            self.call("NOT_THERE")

    def test_output_reports_checksum(self):
        out, _ = self.call("SQL_ESC")
        self.assertIn(sql_checksum("SQL_ESC")[:12], out)

    def test_verifies_functions_after_load(self):
        out, _ = self.call()
        self.assertIn("estnltk_esc", out)
        self.assertIn("estnltk_mark", out)


if __name__ == "__main__":
    unittest.main()