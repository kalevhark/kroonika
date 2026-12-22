"""
Käsurea jõudlustest kalendriarvutusele.

Kasutus:
    python manage.py bench_calendar
    python manage.py bench_calendar --seed 100000 --repeats 10 --calendar ukj
    python manage.py bench_calendar --seed 250000 --explain --json bench.json
    python manage.py bench_calendar --cleanup

NB! --seed lisab ajutised read ja kustutab need lõpus (kui pole --keep).
    Ära jooksuta tootmisandmebaasis ilma --no-seed liputa.
"""
import json
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import F

from wiki.benchmarks import (
    Ctx,
    benchmark,
    cleanup_bench_rows,
    explain_plan,
    format_report,
    parity_check,
    seed_bench_rows,
)
from wiki.benchmarks.calendar_bench import _base_qs, _new_search_index, _old_search_index
from wiki.benchmarks.legacy import (
    add_extra_fields_to_queryset_legacy,
    legacy_search_index_annotation,
)
from wiki.expressions import HistSearchIndex, Ukj
from wiki.models import Artikkel


class Command(BaseCommand):
    help = "Võrdle ORM Case/When ja PostgreSQL funktsioonide jõudlust kalendriarvutuses."

    def add_arguments(self, parser):
        parser.add_argument("--seed", type=int, default=0,
                            help="Lisa N sünteetilist rida enne testi (0 = kasuta olemasolevaid).")
        parser.add_argument("--keep", action="store_true",
                            help="Ära kustuta seemnetud ridu testi lõpus.")
        parser.add_argument("--cleanup", action="store_true",
                            help="Kustuta ainult varem seemnetud testiread ja välju.")
        parser.add_argument("--repeats", type=int, default=7)
        parser.add_argument("--warmup", type=int, default=2)
        parser.add_argument("--page-size", type=int, default=50)
        parser.add_argument("--calendar", choices=["ukj", "vkj"], default="ukj")
        parser.add_argument("--scenario", action="append", default=None,
                            help="Käivita ainult valitud stsenaarium (korratav).")
        parser.add_argument("--explain", action="store_true",
                            help="Näita EXPLAIN ANALYZE plaane (search_index stsenaarium).")
        parser.add_argument("--parity", action="store_true", default=True,
                            help="Kontrolli, et vana ja uus annaksid sama tulemuse (vaikimisi sees).")
        parser.add_argument("--no-parity", dest="parity", action="store_false")
        parser.add_argument("--json", dest="json_path", default=None,
                            help="Salvesta tulemused JSON-failina (CI trendiks).")

    def handle(self, *args, **opts):
        if connection.vendor != "postgresql":
            raise CommandError("Test eeldab PostgreSQL-i (uus lahendus on DB-funktsioonidel).")
        self._assert_functions_exist()

        if opts["cleanup"]:
            n = cleanup_bench_rows()
            self.stdout.write(self.style.SUCCESS(f"Kustutatud {n} testirida."))
            return

        seeded = 0
        try:
            if opts["seed"]:
                self.stdout.write(f"Seemnen {opts['seed']} rida...")
                t0 = time.perf_counter()
                seeded = seed_bench_rows(opts["seed"])
                self.stdout.write(f"  valmis {time.perf_counter() - t0:.1f} s")

            ctx = Ctx(
                repeats=opts["repeats"],
                warmup=opts["warmup"],
                calendar_system=opts["calendar"],
                page_size=opts["page_size"],
            )
            rowcount = Artikkel.objects.count()
            if rowcount == 0:
                raise CommandError("Tabel on tühi - kasuta --seed N.")

            parity = parity_check(ctx) if opts["parity"] else None
            results = benchmark(ctx, scenarios=opts["scenario"])

            self.stdout.write("")
            self.stdout.write(format_report(results, ctx, rowcount, parity))

            if parity and not parity["ok"]:
                raise CommandError("Samaväärsuse kontroll ebaõnnestus - vt erinevusi ülal.")

            if opts["explain"]:
                self._print_explains(ctx)

            if opts["json_path"]:
                self._dump_json(opts["json_path"], results, ctx, rowcount, parity)
                self.stdout.write(self.style.SUCCESS(f"JSON salvestatud: {opts['json_path']}"))
        finally:
            if seeded and not opts["keep"]:
                n = cleanup_bench_rows()
                self.stdout.write(f"Koristatud {n} testirida.")

    # ------------------------------------------------------------------ abid

    def _assert_functions_exist(self):
        with connection.cursor() as cur:
            cur.execute("""
                SELECT p.proname, p.provolatile
                FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE p.proname IN ('wiki_ukj','wiki_hist_date','wiki_year','wiki_search_index')
            """)
            rows = dict((r[0], r[1]) for r in cur.fetchall())
        missing = {"wiki_ukj", "wiki_year", "wiki_search_index"} - set(rows)
        if missing:
            raise CommandError(f"Puuduvad DB-funktsioonid: {sorted(missing)}. Jooksuta migratsioonid.")
        not_immutable = [k for k, v in rows.items() if v != "i"]
        if not_immutable:
            self.stdout.write(self.style.WARNING(
                f"HOIATUS: funktsioonid pole IMMUTABLE: {not_immutable} - funktsionaalsed indeksid ei tööta."
            ))

    def _print_explains(self, ctx):
        self.stdout.write("")
        self.stdout.write("--- EXPLAIN: vana (Case/When + Concat/LPad) ---")
        old_qs = legacy_search_index_annotation(
            add_extra_fields_to_queryset_legacy(None, _base_qs(), calendar_system=ctx.calendar_system)
        ).values_list("id", "search_index")[: ctx.page_size]
        self.stdout.write(explain_plan(old_qs))

        self.stdout.write("")
        self.stdout.write("--- EXPLAIN: uus (wiki_search_index) ---")
        new_qs = _base_qs()
        new_qs = new_qs.annotate(dob=Ukj(F("hist_date"))) if ctx.calendar_system == "ukj" \
            else new_qs.annotate(dob=F("hist_date"))
        new_qs = new_qs.annotate(
            search_index=HistSearchIndex(F("dob"), F("hist_year"), F("hist_month"), F("id"))
        ).order_by("search_index").values_list("id", "search_index")[: ctx.page_size]
        self.stdout.write(explain_plan(new_qs))

    def _dump_json(self, path, results, ctx, rowcount, parity):
        payload = {
            "rowcount": rowcount,
            "calendar_system": ctx.calendar_system,
            "repeats": ctx.repeats,
            "postgres": connection.pg_version,
            "scenarios": [
                {
                    "name": t_old.label,
                    "old_best_ms": round(t_old.best * 1000, 3),
                    "old_median_ms": round(t_old.median * 1000, 3),
                    "new_best_ms": round(t_new.best * 1000, 3),
                    "new_median_ms": round(t_new.median * 1000, 3),
                    "speedup": round(t_old.best / t_new.best, 3) if t_new.best else None,
                    "rows": t_new.rows,
                }
                for t_old, t_new in results
            ],
            "parity_ok": None if parity is None else parity["ok"],
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
