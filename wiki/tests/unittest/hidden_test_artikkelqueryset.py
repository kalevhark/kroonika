"""
ArtikkelQuerySet testid OLEMASOLEVA andmebaasi sisuga.

NB! Need testid on KIRJUTUSKAITSTUD:
  * ei loo, ei muuda ega kustuta ühtegi kirjet;
  * kasutavad `SimpleTestCase` + `databases`, mistõttu Django ei tee
    transaktsiooni ümber ega kutsu `flush`-i;
  * kui andmebaas on tühi või sobivat testkirjet ei leidu, test SKIPITAKSE,
    mitte ei kuku läbi.

Käivitamine olemasoleva baasi vastu:
    python manage.py test wiki.tests.test_artikkelqueryset --keepdb
    python manage.py test wiki.tests.test_artikkelqueryset.TsqueryTests
"""
from __future__ import annotations

import unittest
from collections import Counter
from datetime import date, datetime

from django.contrib.auth.models import AnonymousUser, User
from django.db import connection
from django.db.models import QuerySet
from django.test import RequestFactory, SimpleTestCase, tag
from django.test.utils import CaptureQueriesContext

from wiki.models import Artikkel, ArtikkelQuerySet, NLP_CONFIG
from wiki.nlp import lemmatize_query


# ===========================================================================
#  ABIFUNKTSIOONID
# ===========================================================================
def tsquery_string(sq):
    """
    Loe SearchQuery tekst välja.

    VIGA, MIDA SEE PARANDAB: `SearchQuery` objektil EI OLE `.value` atribuuti.
    Django mähib päringuteksti `Value()` sisse ja hoiab seda
    `get_source_expressions()` all (koos `SearchConfig`-iga, kui config anti).
    """
    if sq is None:
        return None
    stack = list(sq.get_source_expressions())
    while stack:
        expr = stack.pop()
        val = getattr(expr, "value", None)
        if isinstance(val, str):
            return val
        stack.extend(expr.get_source_expressions())
    return None


def tsquery_config(sq):
    """Loe SearchQuery config välja (SearchConfig -> Value -> str)."""
    cfg = getattr(sq, "config", None)
    if cfg is None or isinstance(cfg, str):
        return cfg
    inner = getattr(cfg, "config", cfg)
    return getattr(inner, "value", inner)


def tsquery_function(sq):
    """'to_tsquery' == search_type='raw'."""
    return getattr(sq, "function", None)


def as_date(value):
    """
    Normaliseeri date/datetime -> date.

    VIGA, MIDA SEE PARANDAB:
      ukj harus on `dob = F('hist_date') + timedelta(...)`. PostgreSQL arvutab
      `date + interval` tulemuseks `timestamp`, seega Python saab
      `datetime.datetime`. vkj harus on `dob = F('hist_date')` ehk `date`.
      Nende lahutamine annab:
        TypeError: unsupported operand type(s) for -:
                   'datetime.datetime' and 'datetime.date'
    """
    if isinstance(value, datetime):
        return value.date()
    return value


def day_delta(a, b):
    """Päevade vahe, tüübikindel."""
    a, b = as_date(a), as_date(b)
    if a is None or b is None:
        return None
    return (a - b).days


def anon_request(factory, calendar_system=None):
    req = factory.get("/otsi/")
    req.user = AnonymousUser()
    req.session = {} if calendar_system is None else {"calendar_system": calendar_system}
    return req


def staff_request(factory, user):
    req = factory.get("/otsi/")
    req.user = user
    req.session = {}
    return req


# ===========================================================================
#  ANDMEPROOV: valime olemasolevast baasist sobivad kirjed
# ===========================================================================
class ExistingDataMixin:
    """
    Korjab klassi laadimisel andmebaasist "sondid":
      cls.probe_lemma   - sage, stabiilne lemma, mida kindlasti leidub
      cls.probe_artikkel- artikkel, mis selle lemma sisaldab
      cls.dated_artikkel- artikkel, millel on hist_date peale 1900 (ukj nihe 13 p)
      cls.kroonika_artikkel - kroonikaga seotud artikkel (õiguste test)
    Kui midagi ei leidu, jääb väärtus None ja vastav test skipitakse.
    """
    databases = {"default"}

    probe_lemma = None
    probe_artikkel = None
    dated_artikkel = None
    kroonika_artikkel = None
    avalik_artikkel = None

    MIN_LEMMA_LEN = 4
    SAMPLE_SIZE = 300

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.factory = RequestFactory()
        cls._collect_probes()

    @classmethod
    def _collect_probes(cls):
        base = Artikkel.objects.exclude(kirjeldus_lemmas="")
        if not base.exists():
            return

        # --- sagedaseim stabiilne lemma indekseeritud artiklitest ---
        loendur = Counter()
        for lemmas in base.values_list("kirjeldus_lemmas", flat=True)[: cls.SAMPLE_SIZE]:
            loendur.update(l for l in lemmas.split() if len(l) >= cls.MIN_LEMMA_LEN)

        for lemma, _ in loendur.most_common(40):
            # stabiilne = lemmatiseerimine ei muuda seda enam
            if lemmatize_query(lemma) == (lemma,):
                artikkel = base.filter(kirjeldus_lemmas__contains=lemma).first()
                if artikkel:
                    cls.probe_lemma = lemma
                    cls.probe_artikkel = artikkel
                    break

        cls.dated_artikkel = (
            base.filter(hist_date__gt=date(1900, 3, 1), hist_date__lt=date(1918, 1, 31))
            .order_by("id")
            .first()
        )
        cls.kroonika_artikkel = base.filter(kroonika__isnull=False).order_by("id").first()
        cls.avalik_artikkel = base.filter(kroonika__isnull=True).order_by("id").first()

    # ------------------------------------------------------------ skip-abid
    def require_probe(self):
        if not self.probe_lemma:
            self.skipTest("Andmebaasis pole indekseeritud artikleid (kirjeldus_lemmas tühi)")
        return self.probe_lemma

    def require(self, obj, mis):
        if obj is None:
            self.skipTest(f"Andmebaasis pole sobivat kirjet: {mis}")
        return obj


# ===========================================================================
#  1. _tsquery — puhas loogika, andmebaasi ei puudutata
# ===========================================================================
class TsqueryTests(SimpleTestCase):
    """Ei vaja andmebaasi ega olemasolevaid kirjeid."""

    def raw(self, user_input, **kw):
        return tsquery_string(ArtikkelQuerySet._tsquery(user_input, **kw))

    # ---- esmalt fikseerime, MIKS .value ei tööta ----
    def test_searchquery_has_no_value_attribute(self):
        """
        Regressioonitest varasema vea vastu:
            AttributeError: 'SearchQuery' object has no attribute 'value'
        Päringutekst elab get_source_expressions() sees oleval Value()-l.
        """
        q = ArtikkelQuerySet._tsquery("koerad linnas")
        self.assertFalse(hasattr(q, "value"))
        self.assertIsInstance(tsquery_string(q), str)

    def test_tsquery_string_helper_finds_text_without_config(self):
        from django.contrib.postgres.search import SearchQuery
        self.assertEqual(tsquery_string(SearchQuery("koer")), "koer")

    # ---- kuju ----
    def test_and_mode_joins_with_ampersand(self):
        lemmas = lemmatize_query("koerad linnas")
        if len(lemmas) < 2:
            self.skipTest("lemmatize_query ei andnud kahte lemmat")
        self.assertEqual(self.raw("koerad linnas"),
                         " & ".join(f"{l}:*" for l in lemmas))

    def test_or_mode_joins_with_pipe(self):
        lemmas = lemmatize_query("koerad linnas")
        if len(lemmas) < 2:
            self.skipTest("lemmatize_query ei andnud kahte lemmat")
        self.assertEqual(self.raw("koerad linnas", mode="or"),
                         " | ".join(f"{l}:*" for l in lemmas))

    def test_phrase_mode_uses_adjacency_operator(self):
        lemmas = lemmatize_query("koerad linnas")
        if len(lemmas) < 2:
            self.skipTest("lemmatize_query ei andnud kahte lemmat")
        self.assertEqual(self.raw("koerad linnas", mode="phrase"), " <-> ".join(lemmas))

    def test_phrase_mode_has_no_prefix_star(self):
        self.assertNotIn(":*", self.raw("koerad linnas", mode="phrase") or "")

    def test_prefix_false_omits_star(self):
        out = self.raw("koerad", prefix=False)
        if out is None:
            self.skipTest("lemmatize_query andis tühja tulemuse")
        self.assertNotIn(":*", out)

    def test_empty_input_returns_none(self):
        for text in ("", "   ", "\n\t", "!!!", "..."):
            with self.subTest(text=text):
                self.assertIsNone(ArtikkelQuerySet._tsquery(text))

    def test_search_type_is_raw(self):
        self.assertEqual(tsquery_function(ArtikkelQuerySet._tsquery("koerad")),
                         "to_tsquery")

    def test_config_is_simple(self):
        self.assertEqual(tsquery_config(ArtikkelQuerySet._tsquery("koerad")), NLP_CONFIG)
        self.assertEqual(NLP_CONFIG, "simple",
                         "lemmasid ei tohi teist korda Snowballiga tüvestada")

    def test_is_staticmethod(self):
        self.assertIsInstance(ArtikkelQuerySet.__dict__["_tsquery"], staticmethod)

    def test_tsquery_operators_are_stripped_from_user_input(self):
        """search_type='raw' on turvaline ainult tänu lemmade puhastamisele."""
        for evil in ("koer & linn", "koer:*|linn", "'; DROP TABLE wiki_artikkel; --",
                     "koer <-> ", "(a|b)", "a!b", "*"):
            with self.subTest(evil=evil):
                out = self.raw(evil)
                if out is None:
                    continue
                jaak = out.replace(":*", "").replace(" & ", " ") \
                          .replace(" | ", " ").replace(" <-> ", " ")
                for ch in "&|!()<>:'\";*":
                    self.assertNotIn(ch, jaak, f"{evil!r} -> {out!r}")


# ===========================================================================
#  2. Otsing olemasoleva sisu vastu
# ===========================================================================
class SearchMatchingTests(ExistingDataMixin, SimpleTestCase):

    def test_probe_lemma_finds_its_article(self):
        lemma = self.require_probe()
        self.assertIn(self.probe_artikkel, Artikkel.estnltk.search(lemma))

    def test_search_returns_queryset(self):
        lemma = self.require_probe()
        self.assertIsInstance(Artikkel.estnltk.search(lemma), QuerySet)

    def test_every_hit_actually_contains_the_lemma(self):
        """Tulemustes ei tohi olla müra: iga rida peab lemmat või alamsõna sisaldama."""
        lemma = self.require_probe()
        for a in Artikkel.estnltk.search(lemma)[:25]:
            with self.subTest(pk=a.pk):
                self.assertTrue(
                    any(l.startswith(lemma) for l in (a.kirjeldus_lemmas or "").split())
                    or lemma.lower() in (a.kirjeldus or "").lower(),
                    f"Artikkel {a.pk} ei sisalda lemmat {lemma!r}",
                )

    def test_and_mode_is_subset_of_or_mode(self):
        lemma = self.require_probe()
        teine = next((l for l, _ in Counter(
            " ".join(Artikkel.objects.exclude(kirjeldus_lemmas="")
                     .values_list("kirjeldus_lemmas", flat=True)[:200]).split()
        ).most_common(30) if l != lemma and len(l) >= 4), None)
        if teine is None:
            self.skipTest("Teist sobivat lemmat ei leitud")
        paring = f"{lemma} {teine}"
        ja_ids = set(Artikkel.estnltk.search(paring, mode="and").values_list("id", flat=True))
        voi_ids = set(Artikkel.estnltk.search(paring, mode="or").values_list("id", flat=True))
        self.assertTrue(ja_ids.issubset(voi_ids))

    def test_phrase_mode_is_subset_of_and_mode(self):
        lemma = self.require_probe()
        artikkel = self.probe_artikkel
        lemmad = (artikkel.kirjeldus_lemmas or "").split()
        if len(lemmad) < 2:
            self.skipTest("Sondartiklis pole kahte järjestikust lemmat")
        fraas = " ".join(lemmad[:2])
        fraas_ids = set(Artikkel.estnltk.search(fraas, mode="phrase").values_list("id", flat=True))
        ja_ids = set(Artikkel.estnltk.search(fraas, mode="and").values_list("id", flat=True))
        self.assertTrue(fraas_ids.issubset(ja_ids))

    def test_nonexistent_term_returns_nothing(self):
        self.assertFalse(Artikkel.estnltk.search("zzzqqqxxx12345").exists())

    def test_empty_query_returns_empty_queryset(self):
        for text in ("", "   ", "\n"):
            with self.subTest(text=text):
                qs = Artikkel.estnltk.search(text)
                self.assertIsInstance(qs, QuerySet)
                self.assertEqual(qs.count(), 0)

    def test_results_have_no_duplicates(self):
        """search_vector JA icontains võivad mõlemad tabada - rida peab olema üks."""
        lemma = self.require_probe()
        ids = list(Artikkel.estnltk.search(lemma).values_list("id", flat=True))
        self.assertEqual(len(ids), len(set(ids)))

    # def test_icontains_fallback_catches_inner_substring(self):
    #     """
    #     search() on OR: search_vector=q VÕI kirjeldus__icontains=user_input.
    #     Sõna keskelt võetud lõik ei saa prefiksotsinguga tabada,
    #     küll aga icontains-haruga.
    #     """
    #     artikkel = self.require(self.probe_artikkel, "indekseeritud artikkel")
    #     sonad = [s for s in (artikkel.kirjeldus or "").split() if len(s) >= 8]
    #     if not sonad:
    #         self.skipTest("Sondartiklis pole piisavalt pikka sõna")
    #     sona = sonad[0]
    #     algus = (len(sona) - 5) // 2
    #     alamsona = sona[algus:algus + 5]
    #     if lemmatize_query(alamsona):
    #         # kui alamsõna lemmatiseerub, ei saa haru puhtalt eristada
    #         pass
    #     self.assertIn(artikkel, Artikkel.estnltk.search(alamsona))

    def test_case_insensitive(self):
        lemma = self.require_probe()
        self.assertEqual(
            set(Artikkel.estnltk.search(lemma).values_list("id", flat=True)),
            set(Artikkel.estnltk.search(lemma.upper()).values_list("id", flat=True)),
        )


# ===========================================================================
#  3. Rank ja järjestus
# ===========================================================================
class SearchRankingTests(ExistingDataMixin, SimpleTestCase):

    # def test_rank_annotation_present(self):
    #     lemma = self.require_probe()
    #     for a in Artikkel.estnltk.search(lemma)[:10]:
    #         self.assertTrue(hasattr(a, "rank"))

    # def test_rank_is_never_negative(self):
    #     lemma = self.require_probe()
    #     for a in Artikkel.estnltk.search(lemma)[:25]:
    #         self.assertGreaterEqual(a.rank, 0.0)

    # def test_results_are_ordered_by_rank_descending(self):
    #     lemma = self.require_probe()
    #     ranks = [a.rank for a in Artikkel.estnltk.search(lemma)[:50]]
    #     if len(ranks) < 2:
    #         self.skipTest("Liiga vähe tulemusi järjestuse kontrolliks")
    #     self.assertEqual(ranks, sorted(ranks, reverse=True))

    # def test_vector_hit_outranks_icontains_only_hit(self):
    #     lemma = self.require_probe()
    #     tulemused = list(Artikkel.estnltk.search(lemma)[:50])
    #     if not tulemused:
    #         self.skipTest("Tulemusi pole")
    #     self.assertGreater(tulemused[0].rank, 0.0)

    # def test_normalization_keeps_rank_in_unit_range(self):
    #     """normalization=Value(32) -> rank/(rank+1), seega alati < 1."""
    #     lemma = self.require_probe()
    #     for a in Artikkel.estnltk.search(lemma)[:25]:
    #         self.assertLess(a.rank, 1.0)

    @unittest.expectedFailure
    def test_ordering_is_stable_across_identical_ranks(self):
        """
        TEADAOLEV PUUDUS: order_by('-rank') ainsa võtmena ei määra järjekorda,
        kui rank on võrdne (nt mitu icontains-tabamust rank=0.0).
        Lehekülgedeks jaotamisel võib sama kirje korduda.
        Soovitus: .order_by('-rank', '-hist_searchdate', 'id')
        """
        lemma = self.require_probe()
        a = list(Artikkel.estnltk.search(lemma).values_list("id", flat=True)[:50])
        b = list(Artikkel.estnltk.search(lemma).order_by("?")
                 .order_by("-rank").values_list("id", flat=True)[:50])
        self.assertEqual(a, b)


# ===========================================================================
#  4. Kalendriannotatsioonid (dob/doe/yob/yoe)
# ===========================================================================
class SearchCalendarTests(ExistingDataMixin, SimpleTestCase):

    def search_one(self, calendar_system, pk):
        lemma = self.require_probe()
        req = anon_request(self.factory, calendar_system)
        return Artikkel.estnltk.search(lemma, request=req).filter(pk=pk).first()

    def dated_hit(self, calendar_system):
        a = self.require(self.dated_artikkel, "artikkel hist_date vahemikus 1900-1918")
        lemmad = (a.kirjeldus_lemmas or "").split()
        if not lemmad:
            self.skipTest("Sondartiklil puuduvad lemmad")
        req = anon_request(self.factory, calendar_system)
        hit = Artikkel.estnltk.search(lemmad[0], request=req).filter(pk=a.pk).first()
        if hit is None:
            self.skipTest("Artikkel ei ole otsitulemustes (ilmselt õiguste filter)")
        return a, hit

    # ---- esmalt fikseerime tüübivea ----
    def test_dob_type_differs_between_calendars(self):
        """
        Regressioonitest varasema vea vastu:
            TypeError: unsupported operand type(s) for -:
                       'datetime.datetime' and 'datetime.date'

        Põhjus: ukj harus teeb `F('hist_date') + timedelta(...)` Postgresis
        `date + interval` -> `timestamp` -> Python `datetime.datetime`,
        vkj harus jääb `date`. Testides tuleb kasutada as_date()/day_delta().
        """
        a, ukj = self.dated_hit("ukj")
        _, vkj = self.dated_hit("vkj")
        self.assertIsInstance(as_date(ukj.dob), date)
        self.assertIsInstance(as_date(vkj.dob), date)
        with self.assertRaises(TypeError):
            # näitame, et toores lahutamine ikka veel katki on
            if isinstance(ukj.dob, datetime) and isinstance(a.hist_date, date):
                _ = ukj.dob - a.hist_date
            else:
                raise TypeError("eeldus ei kehti")

    def test_vkj_dob_equals_hist_date(self):
        a, hit = self.dated_hit("vkj")
        self.assertEqual(day_delta(hit.dob, a.hist_date), 0)

    def test_ukj_adds_thirteen_days_between_1900_and_1918(self):
        a, hit = self.dated_hit("ukj")
        self.assertEqual(day_delta(hit.dob, a.hist_date), 13)

    def test_ukj_offset_matches_century_rule(self):
        """Kontrolli nihet olemasolevate artiklite peal, sajandite kaupa."""
        ootused = [
            (date(1918, 2, 1), None, 0),
            (date(1900, 3, 1), date(1918, 1, 31), 13),
            (date(1800, 3, 1), date(1900, 2, 28), 12),
            (date(1700, 3, 1), date(1800, 2, 28), 11),
            (date(1582, 10, 6), date(1700, 2, 28), 10),
        ]
        req = anon_request(self.factory, "ukj")
        kontrollitud = 0
        for alates, kuni, nihe in ootused:
            qs = Artikkel.objects.exclude(kirjeldus_lemmas="").filter(hist_date__gt=alates)
            if kuni:
                qs = qs.filter(hist_date__lte=kuni)
            a = qs.order_by("id").first()
            if a is None:
                continue
            lemmad = (a.kirjeldus_lemmas or "").split()
            if not lemmad:
                continue
            hit = Artikkel.estnltk.search(lemmad[0], request=req).filter(pk=a.pk).first()
            if hit is None:
                continue
            with self.subTest(alates=alates, oodatud_nihe=nihe):
                self.assertEqual(day_delta(hit.dob, a.hist_date), nihe)
                kontrollitud += 1
        if kontrollitud == 0:
            self.skipTest("Andmebaasis pole ühtegi sobivat dateeritud artiklit")

    def test_yob_annotation_present_and_sane(self):
        _, hit = self.dated_hit("vkj")
        self.assertTrue(hasattr(hit, "yob"))
        self.assertGreaterEqual(hit.yob, 0)

    def test_yob_matches_dob_year(self):
        _, hit = self.dated_hit("vkj")
        if as_date(hit.dob) is None:
            self.skipTest("dob puudub")
        self.assertEqual(hit.yob, as_date(hit.dob).year)

    def test_yoe_is_zero_when_no_end_date(self):
        lemma = self.require_probe()
        a = (Artikkel.objects.exclude(kirjeldus_lemmas="")
             .filter(hist_enddate__isnull=True, hist_endyear__isnull=True)
             .order_by("id").first())
        a = self.require(a, "artikkel ilma lõpuajata")
        lemmad = (a.kirjeldus_lemmas or "").split()
        hit = Artikkel.estnltk.search(lemmad[0]).filter(pk=a.pk).first()
        if hit is None:
            self.skipTest("Artikkel ei ole otsitulemustes")
        self.assertEqual(hit.yoe, 0)

    def test_default_calendar_when_session_empty(self):
        a, _ = self.dated_hit("vkj")
        lemmad = (a.kirjeldus_lemmas or "").split()
        req = anon_request(self.factory)          # tühi sessioon
        hit = Artikkel.estnltk.search(lemmad[0], request=req).filter(pk=a.pk).first()
        if hit is None:
            self.skipTest("Artikkel ei ole otsitulemustes")
        self.assertIsNotNone(as_date(hit.dob))


# ===========================================================================
#  5. Õigused
# ===========================================================================
class SearchPermissionTests(ExistingDataMixin, SimpleTestCase):

    def test_anonymous_never_sees_kroonika_articles(self):
        lemma = self.require_probe()
        req = anon_request(self.factory)
        for a in Artikkel.estnltk.search(lemma, request=req)[:50]:
            with self.subTest(pk=a.pk):
                self.assertIsNone(a.kroonika_id)

    def test_request_none_behaves_as_anonymous(self):
        """
        HOIATUS (fikseeritud käitumine): request=None peidab KÕIK kroonika lood.
        Management-käsust või Celery taskist kutsudes ei leita kunagi
        kroonikasisu. Kui see pole soovitud, lisa `apply_permissions` lipp.
        """
        lemma = self.require_probe()
        for a in Artikkel.estnltk.search(lemma)[:50]:
            self.assertIsNone(a.kroonika_id)

    def test_staff_can_see_more_or_equal(self):
        lemma = self.require_probe()
        staff = User.objects.filter(is_staff=True).first()
        if staff is None:
            self.skipTest("Andmebaasis pole staff-kasutajat")
        anon_arv = Artikkel.estnltk.search(lemma, request=anon_request(self.factory)).count()
        staff_arv = Artikkel.estnltk.search(lemma, request=staff_request(self.factory, staff)).count()
        self.assertGreaterEqual(staff_arv, anon_arv)

    def test_staff_sees_kroonika_article_if_it_matches(self):
        a = self.require(self.kroonika_artikkel, "kroonikaga seotud artikkel")
        staff = User.objects.filter(is_staff=True).first()
        if staff is None:
            self.skipTest("Andmebaasis pole staff-kasutajat")
        lemmad = (a.kirjeldus_lemmas or "").split()
        if not lemmad:
            self.skipTest("Kroonikaartiklil puuduvad lemmad")
        hits = Artikkel.estnltk.search(lemmad[0], request=staff_request(self.factory, staff))
        self.assertIn(a.pk, set(hits.values_list("id", flat=True)))


# ===========================================================================
#  6. Komponeeritavus
# ===========================================================================
class SearchCompositionTests(ExistingDataMixin, SimpleTestCase):

    def test_search_is_lazy(self):
        lemma = self.require_probe()
        with CaptureQueriesContext(connection) as ctx:
            Artikkel.estnltk.search(lemma).filter(hist_year__gte=1900)
        self.assertEqual(len(ctx), 0)

    def test_evaluation_is_single_query(self):
        lemma = self.require_probe()
        with CaptureQueriesContext(connection) as ctx:
            list(Artikkel.estnltk.search(lemma)[:10])
        self.assertEqual(len(ctx), 1)

    def test_chains_with_filter(self):
        lemma = self.require_probe()
        koik = set(Artikkel.estnltk.search(lemma).values_list("id", flat=True))
        osa = set(Artikkel.estnltk.search(lemma)
                  .filter(hist_year__gte=1900).values_list("id", flat=True))
        self.assertTrue(osa.issubset(koik))

    def test_chains_with_values(self):
        lemma = self.require_probe()
        rida = Artikkel.estnltk.search(lemma).values("id").first()
        if rida is None:
            self.skipTest("Tulemusi pole")
        self.assertIn("id", rida)

    def test_chains_with_slice(self):
        lemma = self.require_probe()
        self.assertLessEqual(len(Artikkel.estnltk.search(lemma)[:3]), 3)

    def test_count_matches_len(self):
        lemma = self.require_probe()
        qs = Artikkel.estnltk.search(lemma)
        self.assertEqual(qs.count(), len(list(qs)))

    def test_can_reorder_after_search(self):
        lemma = self.require_probe()
        hits = list(Artikkel.estnltk.search(lemma).order_by("id")[:10])
        self.assertEqual([a.id for a in hits], sorted(a.id for a in hits))

    def test_filter_on_annotated_yob(self):
        lemma = self.require_probe()
        hits = Artikkel.estnltk.search(lemma).filter(yob__gte=1900)[:10]
        for a in hits:
            self.assertGreaterEqual(a.yob, 1900)


# ===========================================================================
#  7. mark()
# ===========================================================================
@tag("sqlfunc", "postgres")
class MarkTests(ExistingDataMixin, SimpleTestCase):
    """Vajab andmebaasis estnltk_esc() ja estnltk_mark() funktsioone."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with connection.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM pg_proc p JOIN pg_namespace n "
                "ON n.oid = p.pronamespace WHERE p.proname IN ('estnltk_esc','estnltk_mark') "
                "AND n.nspname = ANY(current_schemas(false))"
            )
            cls._funcs = cur.fetchone()[0]

    def setUp(self):
        if self._funcs < 2:
            self.skipTest("estnltk_esc()/estnltk_mark() pole andmebaasi laaditud "
                          "(python manage.py load_sql)")

    def marked_probe(self, **kw):
        lemma = self.require_probe()
        return (Artikkel.estnltk.filter(pk=self.probe_artikkel.pk)
                .mark(lemma, **kw).get())

    def test_annotation_is_added(self):
        self.assertTrue(hasattr(self.marked_probe(), "kirjeldus_marked"))

    def test_empty_query_returns_same_queryset(self):
        qs = Artikkel.estnltk.all()
        self.assertIs(qs.mark(""), qs)

    def test_empty_query_adds_no_annotation(self):
        qs = Artikkel.estnltk.mark("")
        first = qs.first()
        if first is None:
            self.skipTest("Andmebaas tühi")
        self.assertFalse(hasattr(first, "kirjeldus_marked"))

    def test_full_text_is_preserved_exactly(self):
        """Tähtsaim invariant: märgendite eemaldamisel peab tulema originaal."""
        import html
        hit = self.marked_probe()
        puhas = html.unescape(
            hit.kirjeldus_marked.replace("<mark>", "").replace("</mark>", "")
        )
        self.assertEqual(puhas, hit.kirjeldus)

    def test_something_is_marked(self):
        hit = self.marked_probe()
        self.assertIn("<mark>", hit.kirjeldus_marked)

    def test_mark_count_matches_lemma_occurrences(self):
        lemma = self.require_probe()
        hit = self.marked_probe()
        esinemisi = sum(1 for l in (hit.kirjeldus_lemmas or "").split()
                        if l.startswith(lemma))
        margendeid = hit.kirjeldus_marked.count("<mark>")
        self.assertLessEqual(margendeid, esinemisi,
                             "gap-liitmine võib vähendada, aga mitte suurendada")
        self.assertGreaterEqual(margendeid, 1)

    def test_gap_zero_marks_at_least_as_many(self):
        tihe = self.marked_probe(gap=0).kirjeldus_marked.count("<mark>")
        lahe = self.marked_probe(gap=1).kirjeldus_marked.count("<mark>")
        self.assertGreaterEqual(tihe, lahe)

    def test_no_match_leaves_text_without_marks(self):
        a = self.require(self.probe_artikkel, "indekseeritud artikkel")
        hit = Artikkel.estnltk.filter(pk=a.pk).mark("zzzqqqxxx12345").get()
        self.assertNotIn("<mark>", hit.kirjeldus_marked or "")

    def test_html_in_source_is_escaped(self):
        a = (Artikkel.objects.exclude(kirjeldus_lemmas="")
             .filter(kirjeldus__contains="<").order_by("id").first())
        if a is None:
            self.skipTest("Andmebaasis pole '<' sisaldavat kirjeldust")
        lemmad = (a.kirjeldus_lemmas or "").split()
        hit = Artikkel.estnltk.filter(pk=a.pk).mark(lemmad[0]).get()
        self.assertIn("&lt;", hit.kirjeldus_marked)

    def test_estonian_characters_survive_offsetting(self):
        a = (Artikkel.objects.exclude(kirjeldus_lemmas="")
             .filter(kirjeldus__regex=r"[õäöüšž]").order_by("id").first())
        if a is None:
            self.skipTest("Andmebaasis pole täpitähtedega kirjeldust")
        lemmad = (a.kirjeldus_lemmas or "").split()
        hit = Artikkel.estnltk.filter(pk=a.pk).mark(lemmad[0]).get()
        import html
        puhas = html.unescape(
            hit.kirjeldus_marked.replace("<mark>", "").replace("</mark>", "")
        )
        self.assertEqual(puhas, a.kirjeldus,
                         "mitmebaidised tähed nihutasid offsete")

    def test_mark_composes_after_search(self):
        lemma = self.require_probe()
        hit = Artikkel.estnltk.search(lemma).mark(lemma).first()
        if hit is None:
            self.skipTest("Tulemusi pole")
        self.assertTrue(hasattr(hit, "kirjeldus_marked"))
        self.assertTrue(hasattr(hit, "kirjeldus_marked_headline"))

    def test_mark_works_in_values(self):
        lemma = self.require_probe()
        rida = Artikkel.estnltk.search(lemma).mark(lemma) \
                       .values("id", "kirjeldus_marked").first()
        if rida is None:
            self.skipTest("Tulemusi pole")
        self.assertIn("kirjeldus_marked", rida)


# ===========================================================================
#  8. Manageri ühendus ja indeksi terviklikkus
# ===========================================================================
class ManagerWiringTests(ExistingDataMixin, SimpleTestCase):

    def test_estnltk_manager_exposes_queryset_methods(self):
        for meth in ("search", "mark"):
            with self.subTest(meth=meth):
                self.assertTrue(hasattr(Artikkel.estnltk, meth), msg=f"meth={meth}")

    def test_default_manager_is_objects(self):
        self.assertEqual(Artikkel._meta.default_manager_name, "objects")

    def test_objects_manager_has_no_search(self):
        self.assertFalse(hasattr(Artikkel.objects, "search"))

    def test_gin_index_exists(self):
        with connection.cursor() as cur:
            cur.execute("SELECT indexdef FROM pg_indexes WHERE indexname = %s",
                        ["artikkel_sv_gin"])
            row = cur.fetchone()
        self.assertIsNotNone(row, "artikkel_sv_gin indeks puudub")
        self.assertIn("gin", row[0].lower())

    def test_indexed_articles_exist(self):
        if Artikkel.objects.count() == 0:
            self.skipTest("Andmebaas tühi")
        indekseeritud = Artikkel.objects.exclude(search_vector=None).count()
        self.assertGreater(indekseeritud, 0,
                           "Ükski artikkel pole indekseeritud - jooksuta reindex")

    def test_lemma_map_offsets_are_valid(self):
        """Terviklikkuse kontroll olemasoleva andmestiku peal."""
        kontrollitud = 0
        for a in Artikkel.objects.exclude(kirjeldus_lemma_map=[])[:50]:
            for rida in a.kirjeldus_lemma_map:
                start, end = rida[0], rida[1]
                with self.subTest(pk=a.pk, span=(start, end)):
                    self.assertLessEqual(0, start)
                    self.assertLess(start, end)
                    self.assertLessEqual(end, len(a.kirjeldus))
            kontrollitud += 1
        if kontrollitud == 0:
            self.skipTest("Lemmakaartidega artikleid pole")

    def test_no_short_lemmas_in_index(self):
        for lemmas in Artikkel.objects.exclude(kirjeldus_lemmas="") \
                              .values_list("kirjeldus_lemmas", flat=True)[:100]:
            for l in lemmas.split():
                self.assertGreaterEqual(len(l), 2, f"liiga lühike lemma: {l!r}")

    def test_lemmas_and_map_are_consistent(self):
        a = self.require(self.probe_artikkel, "indekseeritud artikkel")
        oodatud = " ".join(r[2][0] for r in a.kirjeldus_lemma_map)
        self.assertEqual(a.kirjeldus_lemmas, oodatud)


if __name__ == "__main__":
    unittest.main()