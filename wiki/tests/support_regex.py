"""
Abifunktsioonid regex-otsingu testidele, mis kasutavad AINULT olemasolevaid
andmebaasi ridu - midagi ei looda, ei muudeta ega kustutata.

Testide loogika:
  * SQL-funktsioonide lepingut (wiki_mark, wiki_html_escape, ...) saab
    kontrollida ilma tabelita - need on puhtad avaldised;
  * andmesõltuvad testid tuletavad OOTUSE olemasolevast reast
    (nt võtavad sõna päris kirjeldusest) ja kontrollivad invariante,
    mitte kõvakodeeritud väärtusi;
  * kui sobivat rida ei leidu, test SKIPITAKSE selge põhjendusega,
    mitte ei kuku läbi.

Käivitamine päris baasi vastu (test-baasi ei looda):
    settings.py:
        DATABASES["wiki"]["TEST"] = {"NAME": DATABASES["wiki"]["NAME"]}
    seejärel:
        python manage.py test wiki.tests.test_regex_search --keepdb
"""
from __future__ import annotations

import re
import unittest

from django.db import connections

#: Andmebaasi silt
DB = "default"

#: Mitu rida maksimaalselt valimisse võtta (piirab Pythoni-poolset võrdlust)
SAMPLE_SIZE = 300

#: Alla selle reaarvu ei ole indeksi kasutamist mõtet eeldada
INDEX_MIN_ROWS = 10_000

#: Lubatud sõnamärgid eestikeelses tekstis (regexis ohutud, ei vaja varjestust)
WORD_RE = re.compile(r"[A-Za-zÕÄÖÜŠŽõäöüšž]{5,20}")

#: Sõnad, mis esinevad peaaegu igas artiklis - kehv testmuster
STOPWORDS = {
    "aasta", "aastal", "aastat", "aastas", "kokku", "juures", "juurde",
    "oleks", "olid", "ning", "kuid", "samuti", "jargi", "järgi", "mille",
    "millest", "kelle", "sellel", "selle", "need", "need", "siis",
}


# --------------------------------------------------------------- SQL abid

def fetch_one(sql, params=None):
    """Tagasta esimese rea esimene veerg."""
    with connections[DB].cursor() as cur:
        cur.execute(sql, params or [])
        row = cur.fetchone()
    return row[0] if row else None


def fetch_all(sql, params=None):
    with connections[DB].cursor() as cur:
        cur.execute(sql, params or [])
        return cur.fetchall()


def function_exists(name) -> bool:
    return bool(fetch_one(
        "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = %s)", [name]
    ))


def index_exists(name) -> bool:
    return bool(fetch_one(
        "SELECT EXISTS (SELECT 1 FROM pg_class WHERE relname = %s "
        "AND relkind = 'i')", [name]
    ))


def explain(queryset) -> str:
    """EXPLAIN tekstina (ilma ANALYZE-ta, et mitte päringut päriselt käivitada)."""
    sql, params = queryset.query.sql_with_params()
    with connections[DB].cursor() as cur:
        cur.execute("EXPLAIN " + sql, params)
        return "\n".join(r[0] for r in cur.fetchall())


# ------------------------------------------------------ Pythoni etalonid

def html_escape(txt):
    """wiki_html_escape() etalon. '&' PEAB olema esimene."""
    if txt is None:
        return None
    for a, b in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"),
                 ('"', "&quot;"), ("'", "&#39;")):
        txt = txt.replace(a, b)
    return txt


def haystack_ref(yob, kirjeldus):
    """wiki_haystack() etalon."""
    aasta = "" if not yob else str(yob)
    return f"{aasta}\n{kirjeldus or ''}"


def strip_marks(html, open_tag="<mark>", close_tag="</mark>"):
    """Eemalda märgised - alles peab jääma täpselt varjestatud algtekst."""
    return html.replace(open_tag, "").replace(close_tag, "")


# ------------------------------------------- olemasolevate andmete valim

def base_qs():
    """Kõik artiklid, ilma annotatsioonideta."""
    from wiki.models import Artikkel
    return Artikkel.objects.using(DB)


def row_count() -> int:
    return base_qs().count()


def sample_pks(n=SAMPLE_SIZE, **filters):
    """
    Deterministlik valim olemasolevatest ridadest.

    Järjestus pk järgi (mitte order_by('?')) - nii on ebaõnnestunud test
    korratav ja ei sõltu juhuslikkusest.
    """
    qs = base_qs()
    if filters:
        qs = qs.filter(**filters)
    return list(qs.order_by("pk").values_list("pk", flat=True)[:n])


def find_artikkel(min_kirjeldus=40, **filters):
    """Esimene sobiv olemasolev artikkel või None."""
    qs = base_qs().filter(**filters).exclude(kirjeldus__isnull=True)
    for art in qs.order_by("pk").iterator(chunk_size=200):
        if art.kirjeldus and len(art.kirjeldus) >= min_kirjeldus:
            return art
    return None


def pick_word(text, used=()):
    """
    Vali kirjeldusest sõna, mis sobib testmustriks:
      * ainult tähed (regexis ohutu, varjestust pole vaja),
      * piisavalt pikk (>= 5 märki, et pg_trgm indeks saaks tööle),
      * mitte stoppsõna.
    """
    for sona in WORD_RE.findall(text or ""):
        if sona.lower() in STOPWORDS or sona.lower() in used:
            continue
        return sona
    return None


def find_word_and_article(max_rows=SAMPLE_SIZE):
    """
    Leia (sõna, artikkel) paar olemasolevatest andmetest nii, et sõna
    esineks selles artiklis. Tagasta (None, None), kui ei leidu.
    """
    for art in base_qs().exclude(kirjeldus__isnull=True) \
                        .order_by("pk")[:max_rows].iterator(chunk_size=100):
        sona = pick_word(art.kirjeldus)
        if sona:
            return sona, art
    return None, None


def existing_year(calendar="ukj"):
    """
    Aasta (yob), mida olemasolevates andmetes kindlasti esineb.
    Arvutatakse SQL-is samade funktsioonidega, mida otsing kasutab.
    """
    kuupaev = "wiki_ukj(hist_date)" if calendar == "ukj" else "hist_date"
    return fetch_one(
        f"SELECT wiki_year({kuupaev}, hist_year) AS y FROM wiki_artikkel "
        f"WHERE wiki_year({kuupaev}, hist_year) > 0 "
        f"GROUP BY y ORDER BY count(*) DESC, y LIMIT 1"
    )


def find_calendar_shift_pk():
    """
    Leia rida, mille aasta ERINEB vkj ja ukj kalendris
    (nt 1899-12-31 vkj -> 1900-01-12 ukj). None, kui andmetes sellist pole.
    """
    return fetch_one(
        "SELECT id FROM wiki_artikkel "
        "WHERE hist_date IS NOT NULL "
        "  AND wiki_year(wiki_ukj(hist_date), hist_year) "
        "   <> wiki_year(hist_date, hist_year) "
        "ORDER BY id LIMIT 1"
    )


def find_html_special_pk():
    """Leia rida, mille kirjeldus sisaldab HTML-i erimärke (&, <, >, ")."""
    return fetch_one(
        "SELECT id FROM wiki_artikkel "
        "WHERE kirjeldus ~ '[&<>\"]' ORDER BY id LIMIT 1"
    )


# ------------------------------------------------------------ päringud

def make_request(calendar_system="ukj", staff=True):
    """
    Minimaalne request kalendrivaliku ja õiguste jaoks.
    Ei puuduta andmebaasi - kasutaja objekti ei looda.
    """
    from django.contrib.auth.models import AnonymousUser

    class _User(AnonymousUser):
        is_staff = staff
        is_active = True

        @property
        def is_authenticated(self):
            return staff

    class _Request:
        def __init__(self):
            self.session = {"calendar_system": calendar_system}
            self.user = _User()
            self.GET = {}

    return _Request()


# ------------------------------------------------------------- dekoraatorid

def requires_rows(n=1):
    """Skipi test, kui andmebaasis pole piisavalt ridu."""
    def deco(fn):
        def wrapper(self, *a, **kw):
            olemas = row_count()
            if olemas < n:
                raise unittest.SkipTest(
                    f"Vajab vähemalt {n} olemasolevat artiklit, baasis on {olemas}."
                )
            return fn(self, *a, **kw)
        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper
    return deco
