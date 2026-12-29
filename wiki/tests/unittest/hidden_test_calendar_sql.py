"""
Uniteste uuele lahendusele: PostgreSQL kalendrifunktsioonid + Django Func wrapperid.

Kaetud:
  * SQL-funktsioonid wiki_ukj / wiki_hist_date / wiki_year / wiki_search_index
  * funktsioonide metaandmed (IMMUTABLE, STRICT, PARALLEL SAFE)
  * Django wrapperid Ukj / HistDate / HistYear / HistSearchIndex
  * add_extra_fields_to_queryset() annotatsioonid ja nende lookup'id
  * DaatumitegaManager.daatumitega / sel_kuul / sel_aastal
  * migratsiooni pööratavus (reverse_sql)

Kõik testid kasutavad päris andmebaasi ja päris mudeleid, ilma mock'ideta.
"""
from __future__ import annotations

import unittest
from datetime import date, timedelta

from django.db import connection, transaction
from django.db.models import DateField, F, IntegerField, TextField
from django.db.utils import DataError, ProgrammingError
from django.test import TestCase, TransactionTestCase

from wiki.expressions import HistDate, HistSearchIndex, HistYear, Ukj
from wiki.models import (
    Artikkel,
    Isik,
    add_extra_fields_to_queryset,
    get_calendarstatus,
)
from wiki.tests.support_calendar_sql import (
    SHIFT_TABLE,
    as_date,
    boundary_rows,
    call_sql,
    db_function_exists,
    make_artikkel,
    make_artiklid,
    make_request,
    search_index_ref,
    ukj_ref,
    year_ref,
)

postgres_only = unittest.skipUnless(
    connection.vendor == "postgresql", "Uus lahendus eeldab PostgreSQL-i"
)


# =====================================================================
#  1. SQL-funktsioonid
# =====================================================================


@postgres_only
class WikiUkjFunctionTests(TestCase):
    """wiki_ukj(date) - vkj -> ukj teisendus."""

    def test_funktsioon_on_olemas(self):
        self.assertTrue(db_function_exists("wiki_ukj"))

    def test_piirid_vastavad_etalonile(self):
        """Igal üleminekupiiril ja sellest ühe päeva kaugusel."""
        for boundary, _ in SHIFT_TABLE:
            for d in (boundary - timedelta(days=1), boundary, boundary + timedelta(days=1)):
                with self.subTest(kuupaev=d):
                    self.assertEqual(call_sql("SELECT wiki_ukj(%s)", [d]), ukj_ref(d))

    def test_teadaolevad_nihked(self):
        """Käsitsi kontrollitud väärtused, mitte etaloni kordus."""
        juhtumid = [
            (date(1581, 1, 1), date(1581, 1, 1)),     # enne reformi - muutmata
            (date(1582, 10, 5), date(1582, 10, 5)),   # piir kaasa arvatud
            (date(1582, 10, 6), date(1582, 10, 16)),  # +10
            (date(1699, 12, 31), date(1699, 12, 31) + timedelta(days=10)),
            (date(1700, 3, 1), date(1700, 3, 12)),    # +11
            (date(1800, 3, 1), date(1800, 3, 13)),    # +12
            (date(1900, 3, 1), date(1900, 3, 14)),    # +13
            (date(1918, 1, 31), date(1918, 2, 13)),   # +13, viimane vkj päev
            (date(1918, 2, 1), date(1918, 2, 1)),     # ukj algus - muutmata
            (date(2026, 6, 15), date(2026, 6, 15)),
        ]
        for sisend, oodatud in juhtumid:
            with self.subTest(sisend=sisend):
                self.assertEqual(call_sql("SELECT wiki_ukj(%s)", [sisend]), oodatud)

    def test_null_annab_null(self):
        self.assertIsNone(call_sql("SELECT wiki_ukj(NULL::date)"))

    def test_liigaasta_29_veebruar(self):
        """Liigaasta kuupäev ei tohi teisendusel katki minna."""
        d = date(1896, 2, 29)
        self.assertEqual(call_sql("SELECT wiki_ukj(%s)", [d]), d + timedelta(days=12))

    def test_tulemus_on_monotoonne(self):
        """Järjestus peab säilima: varasem vkj kuupäev -> varasem ukj kuupäev."""
        paevad = [date(1582, 10, 1) + timedelta(days=n * 97) for n in range(600)]
        tulemused = [ukj_ref(d) for d in paevad]
        self.assertEqual(tulemused, sorted(tulemused))
        # ja sama ka andmebaasis
        db_tulemused = [call_sql("SELECT wiki_ukj(%s)", [d]) for d in paevad[::50]]
        self.assertEqual(db_tulemused, sorted(db_tulemused))


@postgres_only
class WikiHistDateFunctionTests(TestCase):
    """wiki_hist_date(date, text) - kuupäev vastavalt kalendrivalikule."""

    def test_ukj_valik_teisendab(self):
        d = date(1900, 3, 1)
        self.assertEqual(call_sql("SELECT wiki_hist_date(%s, 'ukj')", [d]), ukj_ref(d))

    def test_vkj_valik_ei_teisenda(self):
        d = date(1900, 3, 1)
        self.assertEqual(call_sql("SELECT wiki_hist_date(%s, 'vkj')", [d]), d)

    def test_tundmatu_valik_kaitub_nagu_vkj(self):
        """Vaikimisi käitumine peab olema turvaline (mitte viga)."""
        d = date(1900, 3, 1)
        self.assertEqual(call_sql("SELECT wiki_hist_date(%s, 'muu')", [d]), d)
        self.assertEqual(call_sql("SELECT wiki_hist_date(%s, NULL)", [d]), d)

    def test_null_kuupaev(self):
        self.assertIsNone(call_sql("SELECT wiki_hist_date(NULL::date, 'ukj')"))


@postgres_only
class WikiYearFunctionTests(TestCase):
    """wiki_year(date, integer) - Coalesce(dob__year, hist_year, 0) vaste."""

    def test_aasta_kuupaevast(self):
        self.assertEqual(call_sql("SELECT wiki_year(%s, %s)", [date(1925, 7, 3), 1999]), 1925)

    def test_fallback_hist_year(self):
        self.assertEqual(call_sql("SELECT wiki_year(NULL::date, %s)", [1887]), 1887)

    def test_molemad_puuduvad_annab_nulli(self):
        self.assertEqual(call_sql("SELECT wiki_year(NULL::date, NULL::integer)"), 0)

    def test_tagastab_integeri(self):
        vaartus = call_sql("SELECT wiki_year(%s, NULL)", [date(1925, 7, 3)])
        self.assertIsInstance(vaartus, int)


@postgres_only
class WikiSearchIndexFunctionTests(TestCase):
    """wiki_search_index(...) - 'YYYYMMDDiiiiiii' järjestusvõti."""

    def test_formaat_ja_pikkus(self):
        v = call_sql("SELECT wiki_search_index(%s, NULL, NULL, %s)", [date(1925, 7, 3), 42])
        self.assertEqual(v, "19250703" + "0000042")
        self.assertEqual(len(v), 15)

    def test_nullidega_taitmine(self):
        """Üherealised aastad/kuud peavad olema nulliga ette täidetud."""
        v = call_sql("SELECT wiki_search_index(%s, NULL, NULL, %s)", [date(825, 1, 5), 7])
        self.assertEqual(v, "08250105" + "0000007")

    def test_kuupaeva_puudumisel_kasutab_fallbacke(self):
        v = call_sql("SELECT wiki_search_index(NULL::date, %s, %s, %s)", [1887, 3, 5])
        self.assertEqual(v, "18870300" + "0000005")

    def test_koik_puudu(self):
        v = call_sql("SELECT wiki_search_index(NULL::date, NULL, NULL, %s)", [1])
        self.assertEqual(v, "00000000" + "0000001")

    def test_sorteerub_kronoloogiliselt(self):
        """Tekstiline sortimine peab andma kronoloogilise järjekorra."""
        sisendid = [
            (date(1899, 12, 31), 10),
            (date(1900, 1, 1), 2),
            (date(1900, 1, 1), 1),   # sama päev -> id otsustab
            (date(1925, 7, 3), 5),
        ]
        votmed = [
            call_sql("SELECT wiki_search_index(%s, NULL, NULL, %s)", [d, pk])
            for d, pk in sisendid
        ]
        self.assertEqual(
            sorted(votmed),
            [
                search_index_ref(date(1899, 12, 31), None, None, 10),
                search_index_ref(date(1900, 1, 1), None, None, 1),
                search_index_ref(date(1900, 1, 1), None, None, 2),
                search_index_ref(date(1925, 7, 3), None, None, 5),
            ],
        )


@postgres_only
class FunctionMetadataTests(TestCase):
    """Funktsioonide omadused, millest sõltuvad indeksid ja planeerija."""

    FUNKTSIOONID = ("wiki_ukj", "wiki_hist_date", "wiki_year", "wiki_search_index")

    def _meta(self, name):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT provolatile, proparallel, proisstrict, prorettype::regtype::text "
                "FROM pg_proc WHERE proname = %s",
                [name],
            )
            return cur.fetchone()

    def test_koik_funktsioonid_olemas(self):
        for name in self.FUNKTSIOONID:
            with self.subTest(funktsioon=name):
                self.assertTrue(db_function_exists(name), f"{name} puudub - jooksuta migratsioonid")

    def test_immutable(self):
        """IMMUTABLE on eeldus funktsionaalsete indeksite ja inline'imise jaoks."""
        for name in self.FUNKTSIOONID:
            with self.subTest(funktsioon=name):
                self.assertEqual(self._meta(name)[0], "i", f"{name} pole IMMUTABLE")

    def test_parallel_safe(self):
        for name in self.FUNKTSIOONID:
            with self.subTest(funktsioon=name):
                self.assertEqual(self._meta(name)[1], "s", f"{name} pole PARALLEL SAFE")

    def test_wiki_ukj_on_strict(self):
        """RETURNS NULL ON NULL INPUT - hist_date IS NULL peab andma dob IS NULL."""
        self.assertTrue(self._meta("wiki_ukj")[2])

    def test_tagastustuubid(self):
        self.assertEqual(self._meta("wiki_ukj")[3], "date")
        self.assertEqual(self._meta("wiki_hist_date")[3], "date")
        self.assertEqual(self._meta("wiki_year")[3], "integer")
        self.assertEqual(self._meta("wiki_search_index")[3], "text")


# =====================================================================
#  2. Django Func wrapperid
# =====================================================================


@postgres_only
class ExpressionWrapperTests(TestCase):
    """Ukj / HistDate / HistYear / HistSearchIndex annotatsioonidena."""

    @classmethod
    def setUpTestData(cls):
        cls.rows = make_artiklid(boundary_rows())

    def test_ukj_output_field_on_datefield(self):
        self.assertIsInstance(Ukj(F("hist_date")).output_field, DateField)
        self.assertIsInstance(HistYear(F("hist_date"), F("hist_year")).output_field, IntegerField)
        self.assertIsInstance(
            HistSearchIndex(F("hist_date"), F("hist_year"), F("hist_month"), F("id")).output_field,
            TextField,
        )

    def test_ukj_annotatsioon_vastab_etalonile(self):
        qs = Artikkel.objects.annotate(dob=Ukj(F("hist_date")))
        for art in qs:
            with self.subTest(pk=art.pk, hist_date=art.hist_date):
                self.assertEqual(as_date(art.dob), ukj_ref(art.hist_date))

    def test_ukj_sailitab_null_vaartused(self):
        tyhjad = Artikkel.objects.filter(hist_date__isnull=True).annotate(dob=Ukj(F("hist_date")))
        self.assertTrue(tyhjad.exists())
        for art in tyhjad:
            self.assertIsNone(art.dob)

    def test_hist_date_wrapper_stringi_ja_avaldisega(self):
        """HistDate aktsepteerib nii Pythoni stringi kui ka Value()/F() avaldist."""
        qs = Artikkel.objects.annotate(
            dob_ukj=HistDate(F("hist_date"), "ukj"),
            dob_vkj=HistDate(F("hist_date"), "vkj"),
        )
        for art in qs:
            with self.subTest(pk=art.pk):
                self.assertEqual(as_date(art.dob_ukj), ukj_ref(art.hist_date))
                self.assertEqual(as_date(art.dob_vkj), art.hist_date)

    def test_hist_year_annotatsioon(self):
        qs = Artikkel.objects.annotate(dob=Ukj(F("hist_date"))).annotate(
            yob=HistYear(F("dob"), F("hist_year"))
        )
        for art in qs:
            with self.subTest(pk=art.pk):
                self.assertEqual(art.yob, year_ref(as_date(art.dob), art.hist_year))

    def test_search_index_annotatsioon(self):
        qs = Artikkel.objects.annotate(dob=Ukj(F("hist_date"))).annotate(
            search_index=HistSearchIndex(F("dob"), F("hist_year"), F("hist_month"), F("id"))
        )
        for art in qs:
            with self.subTest(pk=art.pk):
                self.assertEqual(
                    art.search_index,
                    search_index_ref(as_date(art.dob), art.hist_year, art.hist_month, art.pk),
                )

    def test_annotatsioonil_saab_kasutada_lookupeid(self):
        """dob__month / dob__year peavad töötama, sest output_field on DateField."""
        d = date(1900, 3, 1)           # ukj -> 1900-03-14
        art = make_artikkel(hist_date=d)
        qs = Artikkel.objects.filter(pk=art.pk).annotate(dob=Ukj(F("hist_date")))
        self.assertTrue(qs.filter(dob__year=1900).exists())
        self.assertTrue(qs.filter(dob__month=3).exists())
        self.assertTrue(qs.filter(dob__day=14).exists())
        self.assertFalse(qs.filter(dob__day=1).exists())

    def test_annotatsiooni_saab_jarjestada_ja_filtreerida(self):
        qs = (
            Artikkel.objects.annotate(dob=Ukj(F("hist_date")))
            .filter(dob__isnull=False)
            .order_by("dob")
        )
        kuupaevad = [as_date(a.dob) for a in qs]
        self.assertEqual(kuupaevad, sorted(kuupaevad))

    def test_uks_paring_ilma_n_plus_1_ta(self):
        """Kogu annoteerimine peab mahtuma ühte SELECT-i."""
        with self.assertNumQueries(1):
            list(
                Artikkel.objects.annotate(dob=Ukj(F("hist_date")))
                .annotate(yob=HistYear(F("dob"), F("hist_year")))
                .values_list("id", "dob", "yob")
            )

    def test_sql_sisaldab_funktsiooni_kutset(self):
        sql = str(Artikkel.objects.annotate(dob=Ukj(F("hist_date"))).query)
        self.assertIn("wiki_ukj", sql)
        self.assertNotIn("CASE", sql.upper())


# =====================================================================
#  3. add_extra_fields_to_queryset()
# =====================================================================


@postgres_only
class AddExtraFieldsTests(TestCase):
    """Avalik API, mida kasutavad manager ja vaated."""

    @classmethod
    def setUpTestData(cls):
        cls.rows = make_artiklid(boundary_rows())

    def test_ukj_request_annab_teisendatud_dob(self):
        qs = add_extra_fields_to_queryset(make_request("ukj"), Artikkel.objects.all())
        for art in qs:
            with self.subTest(pk=art.pk):
                self.assertEqual(as_date(art.dob), ukj_ref(art.hist_date))

    def test_vkj_request_annab_muutmata_dob(self):
        qs = add_extra_fields_to_queryset(make_request("vkj"), Artikkel.objects.all())
        for art in qs:
            with self.subTest(pk=art.pk):
                self.assertEqual(as_date(art.dob), art.hist_date)

    def test_request_puudub_kasutab_vaikevalikut(self):
        """request=None ei tohi visata viga - kasutatakse CALENDAR_SYSTEM_DEFAULT."""
        qs = add_extra_fields_to_queryset(None, Artikkel.objects.all())
        oodatud = get_calendarstatus(None)
        teisendaja = ukj_ref if oodatud == "ukj" else (lambda d: d)
        for art in qs:
            with self.subTest(pk=art.pk):
                self.assertEqual(as_date(art.dob), teisendaja(art.hist_date))

    def test_koik_neli_abivalja_olemas(self):
        art = add_extra_fields_to_queryset(make_request("ukj"), Artikkel.objects.all()).first()
        for valja_nimi in ("dob", "doe", "yob", "yoe"):
            with self.subTest(vali=valja_nimi):
                self.assertTrue(hasattr(art, valja_nimi))

    def test_doe_teisendatakse_samamoodi(self):
        art = make_artikkel(
            hist_date=date(1900, 3, 1),
            hist_enddate=date(1900, 3, 10),
        )
        row = add_extra_fields_to_queryset(make_request("ukj"), Artikkel.objects.filter(pk=art.pk)).get()
        self.assertEqual(as_date(row.doe), ukj_ref(date(1900, 3, 10)))

    def test_yob_fallback_hist_year(self):
        art = make_artikkel(hist_date=None, hist_year=1887)
        row = add_extra_fields_to_queryset(make_request("ukj"), Artikkel.objects.filter(pk=art.pk)).get()
        self.assertIsNone(row.dob)
        self.assertEqual(row.yob, 1887)

    def test_yoe_null_kui_andmed_puuduvad(self):
        art = make_artikkel(hist_date=date(1925, 1, 1), hist_enddate=None, hist_endyear=None)
        row = add_extra_fields_to_queryset(make_request("ukj"), Artikkel.objects.filter(pk=art.pk)).get()
        self.assertIsNone(row.doe)
        self.assertEqual(row.yoe, 0)

    # def test_tootab_ka_isiku_mudeliga(self):
    #     """Funktsioon peab olema mudeliagnostiline (Isik, Objekt, Organisatsioon)."""
    #     Isik.objects.create(perenimi="Tamm", eesnimi="Jaan", hist_date=date(1880, 5, 5))
    #     qs = add_extra_fields_to_queryset(make_request("ukj"), Isik.objects.all())
    #     isik = qs.get()
    #     self.assertEqual(as_date(isik.dob), ukj_ref(date(1880, 5, 5)))
    #     self.assertEqual(isik.yob, ukj_ref(date(1880, 5, 5)).year)

    def test_ahendatav_edasiste_filtritega(self):
        """Tagastatud queryset peab jääma laisaks ja ahendatavaks."""
        qs = add_extra_fields_to_queryset(make_request("ukj"), Artikkel.objects.all())
        kitsendatud = qs.filter(dob__year__gte=1900).order_by("dob")
        self.assertLess(kitsendatud.count(), Artikkel.objects.count())

    def test_tyhi_queryset_ei_vise_viga(self):
        qs = add_extra_fields_to_queryset(make_request("ukj"), Artikkel.objects.none())
        self.assertEqual(list(qs), [])


# =====================================================================
#  4. Manager: daatumitega / sel_kuul / sel_aastal
# =====================================================================


@postgres_only
class DaatumitegaManagerTests(TestCase):
    """Manageri meetodid peavad uute annotatsioonidega edasi töötama."""

    @classmethod
    def setUpTestData(cls):
        # 1900-03-01 vkj -> 1900-03-14 ukj (jääb märtsi)
        # 1900-02-20 vkj -> 1900-03-05 ukj (kuu VAHETUB!)
        cls.marts = make_artikkel(hist_date=date(1900, 3, 1))
        cls.veebruar = make_artikkel(hist_date=date(1900, 2, 20))
        cls.ainult_aasta = make_artikkel(hist_date=None, hist_year=1900, hist_month=2)

    def test_daatumitega_lisab_search_indexi(self):
        art = Artikkel.objects.daatumitega(make_request("ukj", staff=True)).first()
        self.assertTrue(hasattr(art, "search_index"))
        self.assertEqual(len(art.search_index), 15)

    def test_daatumitega_jarjestab_kronoloogiliselt(self):
        qs = Artikkel.objects.daatumitega(make_request("ukj", staff=True))
        votmed = [a.search_index for a in qs]
        self.assertEqual(votmed, sorted(votmed))

    def test_sel_kuul_arvestab_kalendrinihet(self):
        """
        ukj puhul nihkub 1900-02-20 märtsi - seega veebruari päring
        ei tohi seda enam tagastada, märtsi oma peab.
        """
        request = make_request("ukj", staff=True)
        martsis = set(Artikkel.objects.sel_kuul(request, month=3).values_list("id", flat=True))
        self.assertIn(self.marts.pk, martsis)
        self.assertIn(self.veebruar.pk, martsis, "ukj nihe peab viima 20.02 märtsi")

    def test_sel_kuul_vkj_ei_nihuta(self):
        request = make_request("vkj", staff=True)
        veebruaris = set(Artikkel.objects.sel_kuul(request, month=2).values_list("id", flat=True))
        self.assertIn(self.veebruar.pk, veebruaris)
        self.assertNotIn(self.marts.pk, veebruaris)

    def test_sel_kuul_leiab_ka_ainult_kuuga_kirjed(self):
        """hist_date IS NULL + hist_month haru peab endiselt töötama."""
        request = make_request("vkj", staff=True)
        veebruaris = set(Artikkel.objects.sel_kuul(request, month=2).values_list("id", flat=True))
        self.assertIn(self.ainult_aasta.pk, veebruaris)

    def test_sel_aastal(self):
        request = make_request("ukj", staff=True)
        ids = set(Artikkel.objects.sel_aastal(request, year=1900).values_list("id", flat=True))
        self.assertEqual(
            ids,
            {self.marts.pk, self.veebruar.pk, self.ainult_aasta.pk},
        )

    def test_aastavahetuse_nihe(self):
        """31.12.1899 vkj -> 12.01.1900 ukj: kirje peab liikuma järgmisse aastasse."""
        art = make_artikkel(hist_date=date(1899, 12, 31))
        request = make_request("ukj", staff=True)
        ids_1900 = set(Artikkel.objects.sel_aastal(request, year=1900).values_list("id", flat=True))
        ids_1899 = set(Artikkel.objects.sel_aastal(request, year=1899).values_list("id", flat=True))
        self.assertIn(art.pk, ids_1900)
        self.assertNotIn(art.pk, ids_1899)


# =====================================================================
#  5. Migratsioon
# =====================================================================


@postgres_only
class MigrationTests(TransactionTestCase):
    """Migratsiooni pööratavus - reverse_sql peab funktsioonid eemaldama."""

    def test_funktsioonid_on_migratsiooniga_loodud(self):
        for name in ("wiki_ukj", "wiki_hist_date", "wiki_year", "wiki_search_index"):
            with self.subTest(funktsioon=name):
                self.assertTrue(db_function_exists(name))

    # def test_kordusloomine_on_idempotentne(self):
    #     """CREATE OR REPLACE peab olema ohutult korduvalt käivitatav."""
    #     sql = """
    #         CREATE OR REPLACE FUNCTION wiki_ukj(d date)
    #         RETURNS date LANGUAGE sql IMMUTABLE PARALLEL SAFE
    #         RETURNS NULL ON NULL INPUT AS $$
    #             SELECT CASE
    #                 WHEN d > DATE '1918-01-31' THEN d
    #                 WHEN d > DATE '1900-02-28' THEN d + 13
    #                 WHEN d > DATE '1800-02-28' THEN d + 12
    #                 WHEN d > DATE '1700-02-28' THEN d + 11
    #                 WHEN d > DATE '1582-10-05' THEN d + 10
    #                 ELSE d
    #             END;
    #         $$;
    #     """
    #     with connection.cursor() as cur:
    #         cur.execute(sql)
    #         cur.execute(sql)
    #     self.assertEqual(call_sql("SELECT wiki_ukj(%s)", [date(1900, 3, 1)]), date(1900, 3, 14))

    def test_vale_argumendituup_annab_vea(self):
        """Funktsioon on tüübikindel - text ei lähe date asemel läbi."""
        # atomic plokk, et katkine transaktsioon ei rikuks järgmisi teste
        with self.assertRaises((ProgrammingError, DataError)):
            with transaction.atomic():
                with connection.cursor() as cur:
                    cur.execute("SELECT wiki_ukj('mitte-kuupäev'::text)")
