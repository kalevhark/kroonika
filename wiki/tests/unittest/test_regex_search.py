"""
Regex-otsingu testid OLEMASOLEVATE andmete vastu.

Põhimõtted:
  * ridu ei looda, ei muudeta ega kustutata - testid on puhtalt lugevad;
  * baasklass on SimpleTestCase (koos `databases`), mitte TestCase:
    TestCase mähiks iga testi transaktsiooni ja ootaks fixture'eid,
    SimpleTestCase lubab päringuid, kuid ei kirjuta midagi;
  * ootused tuletatakse andmetest (nt sõna võetakse päris kirjeldusest),
    kõvakodeeritud väärtusi ei eeldata;
  * kui andmestikus pole sobivat rida, test SKIPITAKSE põhjendusega.

Käivitamine päris baasi vastu:
    python manage.py test wiki.tests.test_regex_search --keepdb
"""
from __future__ import annotations

import unittest

from django.core.exceptions import ValidationError
from django.db import connections
from django.db.models import F
from django.test import SimpleTestCase

from wiki.expressions import Haystack, RegexCount, RegexMark, RegexMatch
from wiki.models import Artikkel, validate_regex
from wiki.tests.support_regex import (
    DB, INDEX_MIN_ROWS, SAMPLE_SIZE,
    base_qs, existing_year, explain, fetch_all, fetch_one,
    find_artikkel, find_calendar_shift_pk, find_html_special_pk,
    find_word_and_article, function_exists, haystack_ref, html_escape,
    index_exists, make_request, pick_word, requires_rows, row_count,
    sample_pks, strip_marks,
)

postgres_only = unittest.skipUnless(
    connections[DB].vendor == "postgresql", "Vajab PostgreSQL-i"
)

class ReadOnlyTest(SimpleTestCase):
    """
    Lugev testibaas. `databases` lubab päringuid; transaktsiooni ei avata,
    seega EI TOHI siin midagi kirjutada - rollback'i ei tule.
    """
    databases = {DB}


# =====================================================================
#  1. Skeem: kas migratsioon on rakendatud
# =====================================================================

@postgres_only
class SchemaTests(ReadOnlyTest):

    def test_funktsioonid_olemas(self):
        for nimi in ("wiki_regex_valid", "wiki_regex_empty", "wiki_html_escape",
                     "wiki_haystack", "wiki_mark", "wiki_regex_count"):
            with self.subTest(funktsioon=nimi):
                self.assertTrue(function_exists(nimi), f"{nimi} puudub - migratsioon rakendamata?")

    def test_funktsioonid_on_immutable(self):
        """IMMUTABLE on eeldus funktsionaalsele indeksile."""
        read = fetch_all(
            "SELECT proname, provolatile FROM pg_proc "
            "WHERE proname IN ('wiki_haystack','wiki_html_escape','wiki_mark',"
            "'wiki_regex_count','wiki_regex_valid','wiki_regex_empty')"
        )
        self.assertTrue(read, "Funktsioone ei leitud.")
        for nimi, volatility in read:
            with self.subTest(funktsioon=nimi):
                self.assertEqual(volatility, "i", f"{nimi} ei ole IMMUTABLE")

    def test_pg_trgm_laiendus(self):
        self.assertTrue(fetch_one(
            "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')"
        ))

    def test_trigrammi_indeksid_olemas_ja_kehtivad(self):
        for nimi in ("wiki_artikkel_haystack_ukj_trgm_idx",
                     "wiki_artikkel_haystack_vkj_trgm_idx"):
            with self.subTest(indeks=nimi):
                self.assertTrue(index_exists(nimi), f"{nimi} puudub")
                self.assertTrue(
                    fetch_one(
                        "SELECT indisvalid FROM pg_index i "
                        "JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = %s",
                        [nimi],
                    ),
                    f"{nimi} on INVALID (katkenud CONCURRENTLY?)",
                )


# =====================================================================
#  2. Puhtad SQL-funktsioonid (ei vaja tabelit)
# =====================================================================

@postgres_only
class RegexValidationTests(ReadOnlyTest):

    def test_korrektne_muster(self):
        self.assertTrue(fetch_one("SELECT wiki_regex_valid(%s)", ["koolimaja"]))

    def test_vigane_muster_ei_vise_viga(self):
        for halb in ("(avamata", "[", "*algus", "a{2,1}"):
            with self.subTest(muster=halb):
                self.assertFalse(fetch_one("SELECT wiki_regex_valid(%s)", [halb]))

    def test_tyhi_ja_null(self):
        self.assertFalse(fetch_one("SELECT wiki_regex_valid(%s)", [""]))
        self.assertFalse(fetch_one("SELECT wiki_regex_valid(NULL::text)"))

    def test_tyhja_sobiv_muster_tuvastatakse(self):
        for muster in (".*", "a?", "(x)*", "^"):
            with self.subTest(muster=muster):
                self.assertTrue(fetch_one("SELECT wiki_regex_empty(%s)", [muster]))

    def test_normaalne_muster_pole_tyhi(self):
        self.assertFalse(fetch_one("SELECT wiki_regex_empty(%s)", ["kool"]))

    def test_validate_regex_viskab_valideerimisvea(self):
        for halb in ("(avamata", ".*", ""):
            with self.subTest(muster=halb):
                with self.assertRaises(ValidationError):
                    validate_regex(halb)

    def test_validate_regex_laseb_korrektse_labi(self):
        self.assertIsNone(validate_regex(r"\y19[0-2][0-9]\y"))

    def test_posix_are_sonapiir(self):
        """PostgreSQL kasutab \\y, mitte \\b - \\b on backspace."""
        self.assertTrue(fetch_one("SELECT %s ~ %s", ["uus kool siin", r"\ykool\y"]))
        self.assertFalse(fetch_one("SELECT %s ~ %s", ["koolimaja", r"\ykool\y"]))


@postgres_only
class HtmlEscapeTests(ReadOnlyTest):

    def test_amper_varjestatakse_esimesena(self):
        """Kui '&' poleks esimene, varjestaksime enda lisatud olemid uuesti."""
        self.assertEqual(fetch_one("SELECT wiki_html_escape(%s)", ["a & <b>"]),
                         "a &amp; &lt;b&gt;")

    def test_koik_viis_margid(self):
        self.assertEqual(
            fetch_one("SELECT wiki_html_escape(%s)", ["""&<>"'"""]),
            "&amp;&lt;&gt;&quot;&#39;",
        )

    def test_null_sisend(self):
        self.assertIsNone(fetch_one("SELECT wiki_html_escape(NULL::text)"))

    def test_vastab_pythoni_etalonile(self):
        proov = """Tekst <b>paks</b> & "jutt" ja 'ülakoma'"""
        self.assertEqual(fetch_one("SELECT wiki_html_escape(%s)", [proov]),
                         html_escape(proov))


@postgres_only
class WikiMarkTests(ReadOnlyTest):

    def mark(self, txt, pattern, *args):
        kohad = ", ".join(["%s"] * (2 + len(args)))
        return fetch_one(f"SELECT wiki_mark({kohad})", [txt, pattern, *args])

    def test_margistab_koik_vasted(self):
        self.assertEqual(self.mark("koolimaja ja koolimaja", "koolimaja"),
                         "<mark>koolimaja</mark> ja <mark>koolimaja</mark>")

    def test_tostutundetu_vaikimisi(self):
        self.assertEqual(self.mark("Koolimaja", "koolimaja"), "<mark>Koolimaja</mark>")

    def test_tostutundlik_lipuga_g(self):
        self.assertEqual(self.mark("Koolimaja koolimaja", "koolimaja", "g"),
                         "Koolimaja <mark>koolimaja</mark>")

    def test_puuduv_g_lipp_lisatakse(self):
        """Ilma 'g'-ta märgistaks ainult esimese vaste."""
        self.assertEqual(self.mark("kool kool", "kool", "i"),
                         "<mark>kool</mark> <mark>kool</mark>")

    def test_xss_kaitse_tekstis(self):
        v = self.mark("<script>alert(1)</script> koolimaja", "koolimaja")
        self.assertNotIn("<script>", v)
        self.assertIn("&lt;script&gt;", v)
        self.assertIn("<mark>koolimaja</mark>", v)

    def test_xss_kaitse_margistatud_osas(self):
        """Ka vaste ise peab jääma varjestatuks."""
        self.assertEqual(self.mark("<b>kool</b>", "<b>kool</b>"),
                         "<mark>&lt;b&gt;kool&lt;/b&gt;</mark>")

    def test_margiste_eemaldamisel_saab_varjestatud_algteksti(self):
        """Invariant: strip_marks(wiki_mark(t, p)) == html_escape(t)."""
        proov = 'Kool & <b>maja</b> "siin"'
        self.assertEqual(strip_marks(self.mark(proov, "maja")), html_escape(proov))

    def test_sentinel_baidid_sisendis(self):
        """Kasutaja tekstis olevad \\x01/\\x02 ei tohi tekitada valesilte."""
        v = self.mark("kool\x01\x02maja kool", "kool")
        self.assertEqual(v.count("<mark>"), 2)
        self.assertNotIn("\x01", v)
        self.assertNotIn("\x02", v)

    def test_vigane_muster_tagastab_varjestatud_teksti(self):
        self.assertEqual(self.mark("<b>kool</b>", "(avamata"), "&lt;b&gt;kool&lt;/b&gt;")

    def test_tyhja_sobiv_muster_ei_margista(self):
        self.assertEqual(self.mark("kool", ".*"), "kool")

    def test_null_sisend(self):
        self.assertIsNone(fetch_one("SELECT wiki_mark(NULL::text, %s)", ["kool"]))

    def test_oma_sildid(self):
        self.assertEqual(self.mark("kool", "kool", "gi", "<em>", "</em>"), "<em>kool</em>")

    def test_kasutaja_grupid_tootavad(self):
        self.assertEqual(self.mark("vabrik ja tehas", "(vabrik|tehas)"),
                         "<mark>vabrik</mark> ja <mark>tehas</mark>")

    def test_tapitahed(self):
        self.assertEqual(self.mark("Jõgi ja mägi", "[jm][õä]gi"),
                         "<mark>Jõgi</mark> ja <mark>mägi</mark>")

    def test_tundmatud_lipud_filtreeritakse(self):
        """Lubamatu lipp ei tohi päringut katkestada."""
        self.assertEqual(self.mark("kool", "kool", "giZ!"), "<mark>kool</mark>")


@postgres_only
class HaystackTests(ReadOnlyTest):

    def test_aasta_ja_tekst_koos(self):
        self.assertEqual(fetch_one("SELECT wiki_haystack(%s, %s)", [1925, "kool"]),
                         "1925\nkool")

    def test_nullaasta_jaetakse_valja(self):
        self.assertEqual(fetch_one("SELECT wiki_haystack(%s, %s)", [0, "kool"]), "\nkool")

    def test_null_argumendid(self):
        self.assertEqual(fetch_one("SELECT wiki_haystack(NULL::integer, %s)", ["kool"]),
                         "\nkool")
        self.assertEqual(fetch_one("SELECT wiki_haystack(%s, NULL::text)", [1925]), "1925\n")

    def test_vastab_pythoni_etalonile(self):
        for yob, kirjeldus in ((1925, "kool"), (0, "kool"), (None, None), (1800, "")):
            with self.subTest(yob=yob):
                self.assertEqual(
                    fetch_one("SELECT wiki_haystack(%s, %s)", [yob, kirjeldus]),
                    haystack_ref(yob, kirjeldus),
                )


@postgres_only
class RegexCountTests(ReadOnlyTest):

    def test_loeb_vasted(self):
        self.assertEqual(fetch_one("SELECT wiki_regex_count(%s, %s)",
                                   ["kool kool KOOL", "kool"]), 3)

    def test_tostutundlik(self):
        self.assertEqual(fetch_one("SELECT wiki_regex_count(%s, %s, %s)",
                                   ["kool kool KOOL", "kool", "g"]), 2)

    def test_vigane_muster_annab_nulli(self):
        self.assertEqual(fetch_one("SELECT wiki_regex_count(%s, %s)", ["kool", "(katki"]), 0)

    def test_null_tekst(self):
        self.assertEqual(fetch_one("SELECT wiki_regex_count(NULL::text, %s)", ["kool"]), 0)


# =====================================================================
#  3. Olemasolevad andmed: haystack ja märgistamine päris ridadel
# =====================================================================

@postgres_only
class ExistingDataHaystackTests(ReadOnlyTest):
    """SQL-i wiki_haystack() peab langema kokku Pythoni etaloniga päris ridadel."""

    @requires_rows(1)
    def test_haystack_vastab_etalonile_valimil(self):
        pks = sample_pks(SAMPLE_SIZE)
        read = (
            base_qs().filter(pk__in=pks)
            .annotate(**{"yob_": F("hist_year")})
            .values_list("pk", "hist_year", "kirjeldus")
        )
        oodatud = {pk: haystack_ref(y, k) for pk, y, k in read}

        saadud = dict(fetch_all(
            "SELECT id, wiki_haystack(hist_year, kirjeldus) "
            "FROM wiki_artikkel WHERE id = ANY(%s)", [pks]
        ))
        self.assertEqual(saadud, oodatud)

    @requires_rows(1)
    def test_haystack_algab_alati_aasta_voi_reavahetusega(self):
        read = fetch_all(
            "SELECT wiki_haystack(wiki_year(wiki_ukj(hist_date), hist_year), kirjeldus) "
            "FROM wiki_artikkel ORDER BY id LIMIT %s", [SAMPLE_SIZE]
        )
        self.assertTrue(read, "Valim on tühi.")
        for (h,) in read:
            self.assertIn("\n", h)
            esiosa = h.split("\n", 1)[0]
            self.assertTrue(esiosa == "" or esiosa.isdigit(), f"Vigane aastaosa: {esiosa!r}")

    @requires_rows(1)
    def test_haystack_ei_ole_kunagi_null(self):
        """COALESCE peab katma kõik NULL-kombinatsioonid."""
        katteta = fetch_one(
            "SELECT count(*) FROM wiki_artikkel "
            "WHERE wiki_haystack(wiki_year(wiki_ukj(hist_date), hist_year), "
            "                    kirjeldus) IS NULL"
        )
        self.assertEqual(katteta, 0)


@postgres_only
class ExistingDataMarkTests(ReadOnlyTest):
    """Märgistamine päris kirjelduste peal."""

    @requires_rows(1)
    def test_margistus_sailitab_algteksti(self):
        """Invariant kõigil valimi ridadel: märgised maha -> varjestatud algtekst."""
        sona, art = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")

        read = fetch_all(
            "SELECT kirjeldus, wiki_mark(kirjeldus, %s) FROM wiki_artikkel "
            "WHERE kirjeldus IS NOT NULL ORDER BY id LIMIT %s",
            [sona, SAMPLE_SIZE],
        )
        self.assertTrue(read)
        for algne, margitud in read:
            self.assertEqual(strip_marks(margitud), html_escape(algne))

    @requires_rows(1)
    def test_valitud_sona_margistatakse_omas_artiklis(self):
        sona, art = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")

        margitud = fetch_one(
            "SELECT wiki_mark(kirjeldus, %s) FROM wiki_artikkel WHERE id = %s",
            [sona, art.pk],
        )
        self.assertIn("<mark>", margitud,
                      f"Sõna {sona!r} pidi esinema artiklis {art.pk}")

    @requires_rows(1)
    def test_vastete_arv_kattub_margiste_arvuga(self):
        """wiki_regex_count() ja wiki_mark() peavad olema kooskõlas."""
        sona, _ = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")

        read = fetch_all(
            "SELECT wiki_regex_count(kirjeldus, %s), wiki_mark(kirjeldus, %s) "
            "FROM wiki_artikkel WHERE kirjeldus IS NOT NULL ORDER BY id LIMIT %s",
            [sona, sona, SAMPLE_SIZE],
        )
        for arv, margitud in read:
            self.assertEqual(arv, margitud.count("<mark>"))

    def test_html_erimargid_paris_andmetes(self):
        """Kui andmetes on &/</> sisaldav kirjeldus, peab see jääma varjestatuks."""
        pk = find_html_special_pk()
        if pk is None:
            self.skipTest("Andmetes pole HTML-erimärkidega kirjeldust.")

        algne, margitud = fetch_all(
            "SELECT kirjeldus, wiki_mark(kirjeldus, %s) FROM wiki_artikkel WHERE id = %s",
            [r".*", pk],   # tühja sobiv muster -> ainult varjestus, ilma märgisteta
        )[0]
        self.assertEqual(margitud, html_escape(algne))
        self.assertNotIn("<b>", margitud)


# =====================================================================
#  4. Otsing ORM-i kaudu olemasolevate ridade vastu
# =====================================================================

@postgres_only
class RegexSearchTests(ReadOnlyTest):

    def qs(self, muster, calendar="ukj", **kw):
        kw.setdefault("request", make_request(calendar, staff=True))
        return Artikkel.estnltk.using(DB).regex_search(muster, **kw)

    @requires_rows(1)
    def test_leiab_sona_olemasolevast_tekstist(self):
        sona, art = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")
        leitud = set(self.qs(sona).values_list("id", flat=True))
        self.assertIn(art.pk, leitud)

    @requires_rows(1)
    def test_tulemus_vastab_sql_loendurile(self):
        """ORM-i tulemushulk peab kattuma otse SQL-is arvutatuga."""
        sona, _ = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")

        orm = self.qs(sona).count()
        sql = fetch_one(
            "SELECT count(*) FROM wiki_artikkel WHERE "
            "wiki_haystack(wiki_year(wiki_ukj(hist_date), hist_year), kirjeldus) ~* %s",
            [sona],
        )
        self.assertEqual(orm, sql)

    @requires_rows(1)
    def test_leiab_aasta_jargi(self):
        aasta = existing_year("ukj")
        if not aasta:
            self.skipTest("Andmetes pole ühtegi aastaga artiklit.")
        self.assertGreater(self.qs(rf"^{aasta}\n").count(), 0)

    @requires_rows(1)
    def test_aasta_ja_tekst_korraga(self):
        """Ühendatud muster ei tohi anda rohkem vasteid kui kumbki osa eraldi."""
        sona, art = find_word_and_article()
        aasta = existing_year("ukj")
        if not sona or not aasta:
            self.skipTest("Andmetest ei leitud sõna/aasta paari.")

        ainult_sona = self.qs(sona).count()
        ainult_aasta = self.qs(rf"^{aasta}\n").count()
        koos = self.qs(rf"^{aasta}\n.*{sona}").count()
        self.assertLessEqual(koos, min(ainult_sona, ainult_aasta))

    def test_kalendrivalik_mojutab_aastat(self):
        """Nihkuva kuupäevaga rida leitakse ukj-mustriga, aga mitte vkj-ga."""
        pk = find_calendar_shift_pk()
        if pk is None:
            self.skipTest("Andmetes pole kalendrinihkega (aastat muutvat) rida.")

        ukj_aasta, vkj_aasta = fetch_all(
            "SELECT wiki_year(wiki_ukj(hist_date), hist_year), "
            "       wiki_year(hist_date, hist_year) "
            "FROM wiki_artikkel WHERE id = %s", [pk]
        )[0]

        muster = rf"^{ukj_aasta}\n"
        self.assertIn(pk, set(self.qs(muster, "ukj").values_list("id", flat=True)))
        self.assertNotIn(pk, set(self.qs(muster, "vkj").values_list("id", flat=True)))
        self.assertNotEqual(ukj_aasta, vkj_aasta)

    @requires_rows(1)
    def test_tostutundlikkus(self):
        sona, _ = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")
        tundetu = self.qs(sona.upper()).count()
        tundlik = self.qs(sona.upper(), case_sensitive=True).count()
        self.assertGreaterEqual(tundetu, tundlik)

    def test_vigane_muster_viskab_valideerimisvea(self):
        with self.assertRaises(ValidationError):
            self.qs("(katki")

    def test_sql_kasutab_operaatorit_mitte_funktsiooni(self):
        """Ainult operaator ~* saab kasutada pg_trgm GIN indeksit."""
        sql = str(self.qs("koolimaja").query)
        self.assertIn("~*", sql)

    @requires_rows(1)
    def test_uks_paring(self):
        with self.assertNumQueries(1, using=DB):
            list(self.qs("koolimaja")[:5])

    @requires_rows(1)
    def test_jarjestus_vastete_arvu_jargi_on_kahanev(self):
        sona, _ = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")
        hits = list(self.qs(sona, order_by_hits=True)
                    .values_list("hits", flat=True)[:50])
        if len(hits) < 2:
            self.skipTest("Liiga vähe vasteid järjestuse kontrolliks.")
        self.assertEqual(hits, sorted(hits, reverse=True))


@postgres_only
class RegexMarkQuerySetTests(ReadOnlyTest):
    """regex_mark() annotatsioonid olemasolevatel ridadel."""

    def marked(self, muster, pk):
        return (
            Artikkel.estnltk.using(DB)
            .with_haystack(make_request(staff=True))
            .filter(pk=pk)
            .regex_mark(muster)
            .get()
        )

    @requires_rows(1)
    def test_kirjeldus_margistatud(self):
        sona, art = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")
        row = self.marked(sona, art.pk)
        self.assertIn("<mark>", row.kirjeldus_marked)
        self.assertEqual(strip_marks(row.kirjeldus_marked), html_escape(art.kirjeldus))

    @requires_rows(1)
    def test_aasta_margistatud(self):
        aasta = existing_year("ukj")
        pk = fetch_one(
            "SELECT id FROM wiki_artikkel "
            "WHERE wiki_year(wiki_ukj(hist_date), hist_year) = %s ORDER BY id LIMIT 1",
            [aasta],
        )
        if pk is None:
            self.skipTest("Andmetes pole aastaga artiklit.")
        row = self.marked(str(aasta), pk)
        self.assertEqual(row.yob_marked, f"<mark>{aasta}</mark>")

    @requires_rows(1)
    def test_hits_vastab_margiste_arvule(self):
        sona, art = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")
        row = self.marked(sona, art.pk)
        self.assertEqual(row.hits, row.kirjeldus_marked.count("<mark>"))

    @requires_rows(1)
    def test_margistamine_ei_muuda_andmeid(self):
        """Annotatsioon on päringupõhine - veerg andmebaasis peab jääma samaks."""
        sona, art = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")
        enne = fetch_one("SELECT kirjeldus FROM wiki_artikkel WHERE id = %s", [art.pk])
        self.marked(sona, art.pk)
        parast = fetch_one("SELECT kirjeldus FROM wiki_artikkel WHERE id = %s", [art.pk])
        self.assertEqual(enne, parast)


# =====================================================================
#  5. Päringuplaan: kas indeks läheb käiku
# =====================================================================

@postgres_only
class QueryPlanTests(ReadOnlyTest):

    def test_pikk_konstantne_muster_kasutab_trigrammi_indeksit(self):
        """
        pg_trgm GIN aitab ainult siis, kui mustris on >= 3-täheline
        konstantne osa JA tabel on piisavalt suur, et planeerija
        seq scan'ist loobuks.
        """
        ridu = row_count()
        if ridu < INDEX_MIN_ROWS:
            self.skipTest(
                f"Ainult {ridu} rida - planeerija eelistab õigustatult seq scan'i "
                f"(indeksitest on kasu alates ~{INDEX_MIN_ROWS} reast)."
            )
        sona, _ = find_word_and_article()
        if not sona:
            self.skipTest("Andmetest ei leitud sobivat testsõna.")

        plaan = explain(Artikkel.estnltk.using(DB).regex_search(
            sona, request=make_request(staff=True)))
        self.assertIn("haystack_ukj_trgm_idx", plaan,
                      f"Indeksit ei kasutatud. Plaan:\n{plaan}")

    def test_ankurdatud_muster_ei_pea_indeksit_kasutama(self):
        """
        Dokumenteeriv test: '^1925\\n' ei sisalda 3-tähelist sõnalist osa,
        seega trigrammi-indeks ei aita. See on ootuspärane, mitte viga.
        """
        aasta = existing_year("ukj")
        if not aasta or row_count() < 1:
            self.skipTest("Andmetes pole aastaga artiklit.")
        plaan = explain(Artikkel.estnltk.using(DB).regex_search(
            rf"^{aasta}\n", request=make_request(staff=True)))
        self.assertTrue(plaan)   # plaan on olemas; indeksi kasutust ei nõuta


# =====================================================================
#  6. Kaitse: testid ise ei tohi andmeid muuta
# =====================================================================

@postgres_only
class ReadOnlyGuardTests(ReadOnlyTest):

    def test_reaarv_ei_muutu_testide_jooksul(self):
        """
        Kui mõni test siin failis midagi loob, jääb see baasi alles
        (SimpleTestCase ei tee rollback'i). See test on valvur.
        """
        enne = row_count()
        list(Artikkel.estnltk.using(DB).regex_search(
            "koolimaja", request=make_request(staff=True))[:10])
        self.assertEqual(row_count(), enne)
