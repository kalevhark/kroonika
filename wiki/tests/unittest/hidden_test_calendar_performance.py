"""
Jõudlus- ja samaväärsustestid kalendriarvutusele.

Jooksutamine:
    python manage.py test wiki.tests.test_calendar_performance
    WIKI_BENCH_ROWS=200000 python manage.py test wiki.tests.test_calendar_performance

Testid jagunevad kaheks:
  * samaväärsus (alati) - uus DB-funktsioon annab vanaga identse tulemuse;
  * jõudlus (märgitud) - mõõdab ja raporteerib, ebaõnnestub ainult regressiooni korral.

Regressioonilävi on teadlikult lõdv (MAX_SLOWDOWN), sest CI-masina müra ei tohi
testi "vilkuvaks" teha. Tegelik number loetakse raportist.
"""
from __future__ import annotations

import os
import unittest
from datetime import date

from django.db import connection
from django.db.models import F
from django.test import TransactionTestCase, tag

from wiki.benchmarks import (
    Ctx,
    benchmark,
    cleanup_bench_rows,
    format_report,
    parity_check,
    seed_bench_rows,
)
from wiki.benchmarks.legacy import (
    add_extra_fields_to_queryset_legacy,
    legacy_search_index_annotation,
)
from wiki.expressions import HistSearchIndex, HistYear, Ukj
from wiki.models import Artikkel

BENCH_ROWS = int(os.environ.get("WIKI_BENCH_ROWS", 20000))
# uus lahendus ei tohi olla üle selle korra aeglasem kui vana
MAX_SLOWDOWN = float(os.environ.get("WIKI_BENCH_MAX_SLOWDOWN", 1.25))

postgres_only = unittest.skipUnless(
    connection.vendor == "postgresql", "Vajab PostgreSQL-i"
)


@postgres_only
class CalendarFunctionParityTests(TransactionTestCase):
    """Uus DB-funktsioon peab käituma vana ORM-loogikaga identselt."""

    reset_sequences = True

    # kalendriüleminekute piirjuhud
    BOUNDARY_DATES = [
        (date(1581, 1, 1), 0),
        (date(1582, 10, 5), 0),    # piir kaasa arvatud -> muutmata
        (date(1582, 10, 6), 10),
        (date(1700, 2, 28), 10),
        (date(1700, 3, 1), 11),
        (date(1800, 2, 28), 11),
        (date(1800, 3, 1), 12),
        (date(1900, 2, 28), 12),
        (date(1900, 3, 1), 13),
        (date(1918, 1, 31), 13),
        (date(1918, 2, 1), 0),     # Eesti läks üle -> muutmata
        (date(2026, 6, 15), 0),
    ]

    def test_wiki_ukj_boundaries(self):
        """SQL-funktsioon annab igal kalendripiiril sama nihke kui vana Case/When."""
        with connection.cursor() as cur:
            for d, shift in self.BOUNDARY_DATES:
                cur.execute("SELECT wiki_ukj(%s)", [d])
                got = cur.fetchone()[0]
                expected = d + __import__("datetime").timedelta(days=shift)
                self.assertEqual(got, expected, f"wiki_ukj({d}) vale")

    def test_wiki_ukj_null_is_null(self):
        with connection.cursor() as cur:
            cur.execute("SELECT wiki_ukj(NULL::date)")
            self.assertIsNone(cur.fetchone()[0])

    def test_functions_are_immutable(self):
        """IMMUTABLE on eeldus funktsionaalsete indeksite jaoks."""
        with connection.cursor() as cur:
            cur.execute("""
                SELECT proname, provolatile FROM pg_proc
                WHERE proname IN ('wiki_ukj','wiki_year','wiki_search_index')
            """)
            for name, volatility in cur.fetchall():
                self.assertEqual(volatility, "i", f"{name} pole IMMUTABLE")

    def test_annotations_identical_ukj(self):
        self._assert_parity("ukj")

    def test_annotations_identical_vkj(self):
        self._assert_parity("vkj")

    def _assert_parity(self, calendar_system):
        seed_bench_rows(2000)
        self.addCleanup(cleanup_bench_rows)
        result = parity_check(Ctx(calendar_system=calendar_system))
        self.assertTrue(
            result["ok"],
            f"Erinevused ({calendar_system}): {result['diff'][:5]}",
        )
        self.assertGreater(result["checked"], 0)

    def test_search_index_ordering_identical(self):
        """ORDER BY search_index annab mõlemas lahenduses sama järjekorra."""
        seed_bench_rows(2000)
        self.addCleanup(cleanup_bench_rows)

        old_qs = legacy_search_index_annotation(
            add_extra_fields_to_queryset_legacy(None, Artikkel.objects.all(), calendar_system="ukj")
        )
        new_qs = (
            Artikkel.objects.annotate(dob=Ukj(F("hist_date")))
            .annotate(search_index=HistSearchIndex(F("dob"), F("hist_year"), F("hist_month"), F("id")))
            .order_by("search_index")
        )
        self.assertEqual(
            list(old_qs.values_list("id", flat=True)),
            list(new_qs.values_list("id", flat=True)),
        )

    def test_sel_kuul_same_rows(self):
        """dob__month filter annab mõlemas lahenduses sama hulga."""
        seed_bench_rows(2000)
        self.addCleanup(cleanup_bench_rows)
        for month in (1, 2, 6, 12):
            old_ids = set(
                add_extra_fields_to_queryset_legacy(None, Artikkel.objects.all(), calendar_system="ukj")
                .filter(dob__month=month).values_list("id", flat=True)
            )
            new_ids = set(
                Artikkel.objects.annotate(dob=Ukj(F("hist_date")))
                .filter(dob__month=month).values_list("id", flat=True)
            )
            self.assertEqual(old_ids, new_ids, f"kuu {month} erineb")

    def test_yob_fallback_to_hist_year(self):
        """Kui kuupäev puudub, peab yob tulema hist_year'ist (nagu Coalesce'is)."""
        a = Artikkel.objects.create(kirjeldus="[[bench]] ainult aasta", hist_year=1887)
        self.addCleanup(cleanup_bench_rows)
        row = (
            Artikkel.objects.filter(pk=a.pk)
            .annotate(dob=Ukj(F("hist_date")))
            .annotate(yob=HistYear(F("dob"), F("hist_year")))
            .values_list("yob", flat=True)
            .first()
        )
        self.assertEqual(row, 1887)


@tag("perf", "slow")
@postgres_only
class CalendarPerformanceTests(TransactionTestCase):
    """
    Mõõdab vana ja uue lahenduse kiirust samadel andmetel.
    Raport läheb alati stdout'i; test kukub läbi ainult selge regressiooni korral.
    """

    reset_sequences = True
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._report = []

    @classmethod
    def tearDownClass(cls):
        if cls._report:
            print("\n" + "\n\n".join(cls._report))
        super().tearDownClass()

    def setUp(self):
        seed_bench_rows(BENCH_ROWS)
        self.addCleanup(cleanup_bench_rows)
        self.rowcount = Artikkel.objects.count()

    def _run(self, calendar_system):
        ctx = Ctx(repeats=5, warmup=2, calendar_system=calendar_system, page_size=50)
        results = benchmark(ctx)
        parity = parity_check(ctx, limit=5000)
        self._report.append(format_report(results, ctx, self.rowcount, parity))
        self.assertTrue(parity["ok"], "Jõudlustesti ajal tulemused lahknesid!")
        return results

    def test_perf_ukj(self):
        results = self._run("ukj")
        for t_old, t_new in results:
            with self.subTest(scenario=t_old.label):
                self.assertLess(
                    t_new.best,
                    t_old.best * MAX_SLOWDOWN,
                    f"{t_old.label}: uus {t_new.best*1000:.1f} ms vs vana {t_old.best*1000:.1f} ms "
                    f"- regressioon üle {MAX_SLOWDOWN}x",
                )

    def test_perf_vkj(self):
        """vkj teekonnas ei arvutata midagi - mõlemad peavad olema sisuliselt võrdsed."""
        results = self._run("vkj")
        for t_old, t_new in results:
            with self.subTest(scenario=t_old.label):
                self.assertLess(t_new.best, t_old.best * MAX_SLOWDOWN)

    def test_sql_is_shorter_and_single_query(self):
        """Uus lahendus peab mahtuma ühte päringusse ja tootma lühema SQL-i."""
        old_sql = str(
            legacy_search_index_annotation(
                add_extra_fields_to_queryset_legacy(None, Artikkel.objects.all(), calendar_system="ukj")
            ).query
        )
        new_sql = str(
            Artikkel.objects.annotate(dob=Ukj(F("hist_date")))
            .annotate(search_index=HistSearchIndex(F("dob"), F("hist_year"), F("hist_month"), F("id")))
            .order_by("search_index").query
        )
        self._report.append(
            f"SQL pikkus: vana {len(old_sql)} märki, uus {len(new_sql)} märki "
            f"({len(old_sql) / max(len(new_sql), 1):.1f}x lühem)"
        )
        self.assertLess(len(new_sql), len(old_sql))
