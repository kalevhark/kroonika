# wiki/management/commands/load_sql.py
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from wiki.sql_loader import SQL_DIR, execute_sql_file, function_exists, sql_checksum

KROONIKA_POSTGRESQL_DB_FUNCTIONS = settings.KROONIKA['KROONIKA_POSTGRESQL_DB_FUNCTIONS']

class Command(BaseCommand):
    help = "Execute trusted .sql files from wiki/sql/ against the database."

    def add_arguments(self, parser):
        parser.add_argument("files", nargs="*", help="e.g. estnltk_esc estnltk_mark estnltk_headline (default: all)")
        parser.add_argument("--database", default="default")
        parser.add_argument("--subdir", default="", help="'drop' for teardown scripts")
        parser.add_argument("--split", action="store_true",
                            help="Run statement-by-statement")
        parser.add_argument("--atomic", action="store_true", default=True)
        parser.add_argument("--no-atomic", dest="atomic", action="store_false",
                            help="Required for CREATE INDEX CONCURRENTLY")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **o):
        names = o["files"] or sorted(
            p.stem for p in (SQL_DIR / o["subdir"]).glob("*.sql")
        )
        if not names:
            raise CommandError(f"No .sql files found in {SQL_DIR / o['subdir']}")

        def run():
            for name in names:
                count = execute_sql_file(
                    name, subdir=o["subdir"], using=o["database"],
                    split=o["split"], dry_run=o["dry_run"],
                )
                self.stdout.write(
                    f"  {name:<12} {count} stmt  sha={sql_checksum(name, subdir=o['subdir'])[:12]}"
                )

        if o["atomic"] and not o["dry_run"]:
            with transaction.atomic(using=o["database"]):
                run()
        else:
            run()

        if not o["dry_run"] and not o["subdir"]:
            fns = []
            for _, item in KROONIKA_POSTGRESQL_DB_FUNCTIONS.items():
                fns.extend(item)
            if len(fns) > 0:
                for fn in fns:
                    ok = function_exists(fn, using=o["database"])
                    self.stdout.write(
                        self.style.SUCCESS(f"  ✓ {fn}()") 
                        if ok
                        else self.style.ERROR(f"  ✗ {fn}() missing")
                    )
        self.stdout.write(self.style.SUCCESS("Done."))