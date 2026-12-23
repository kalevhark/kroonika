"""
Abivahendid kalendritestidele.

Põhimõtted:
  * ilma mock'ideta - kasutame päris Django objekte ja päris andmebaasi;
  * Artikkel luuakse bulk_create'iga, et vältida save() sees olevat
    EstNLTK lemmatiseerimist (aeglane ja testi seisukohalt ebaoluline);
  * kuupäevateisenduse etalon on puhas Python (ukj_ref), mille vastu
    SQL-funktsiooni võrdleme.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from django.contrib.auth.models import AnonymousUser, User
from django.db import connection
from django.test import RequestFactory

from wiki.models import Artikkel

#: Kalendriüleminekute piirid - sama tabel, mis oli vanas Case/When ahelas.
#: (piirkuupäev, nihe päevades kuupäevadele, mis on sellest SUUREMAD)
SHIFT_TABLE = (
    (date(1918, 1, 31), 0),    # Eesti läks ukj-le 1918-02-01
    (date(1900, 2, 28), 13),
    (date(1800, 2, 28), 12),
    (date(1700, 2, 28), 11),
    (date(1582, 10, 5), 10),
)

TEST_MARKER = "[[test-kalender]]"


def ukj_ref(d: date | None) -> date | None:
    """Etalonteisendus vkj -> ukj puhtas Pythonis (SQL-funktsiooni oodatav vaste)."""
    if d is None:
        return None
    for boundary, shift in SHIFT_TABLE:
        if d > boundary:
            return d + timedelta(days=shift)
    return d


def year_ref(d: date | None, fallback_year: int | None) -> int:
    """Etalon Coalesce(dob__year, hist_year, 0) loogikale."""
    if d is not None:
        return d.year
    if fallback_year is not None:
        return fallback_year
    return 0


def search_index_ref(d: date | None, year: int | None, month: int | None, pk: int) -> str:
    """Etalon järjestusvõtmele 'YYYYMMDDiiiiiii'."""
    y = d.year if d else (year if year is not None else 0)
    m = d.month if d else (month if month is not None else 0)
    day = d.day if d else 0
    return f"{y:04d}{m:02d}{day:02d}{pk:07d}"


# --------------------------------------------------------------- request'id


def make_request(calendar_system="ukj", *, user=None, staff=False):
    """
    Päris HttpRequest (RequestFactory kaudu) lihtsa dict-sessiooniga.
    get_calendarstatus() vajab ainult request.session mapping-käitumist.
    """
    request = RequestFactory().get("/")
    request.session = {"calendar_system": calendar_system}
    if user is None:
        user = make_staff_user() if staff else AnonymousUser()
    request.user = user
    return request


def make_staff_user(username="kalendritestija"):
    user, _ = User.objects.get_or_create(
        username=username,
        defaults={"is_staff": True, "is_superuser": False},
    )
    if not user.is_staff:
        user.is_staff = True
        user.save(update_fields=["is_staff"])
    return user


# ------------------------------------------------------------------ andmed


def make_artikkel(**kwargs) -> Artikkel:
    """Üks Artikkel ilma save() kõrvalmõjudeta (bulk_create möödub save()-st)."""
    return make_artiklid([kwargs])[0]


def make_artiklid(rows: list[dict]) -> list[Artikkel]:
    """
    Loo artiklid bulk_create'iga.
    Iga rida on dict väljadega hist_date / hist_year / hist_month / hist_enddate / ...
    Puuduvad kohustuslikud väljad täidetakse mõistlike vaikeväärtustega.
    """
    objs = []
    for i, row in enumerate(rows):
        data = {
            "kirjeldus": f"{TEST_MARKER} rida {i}",
            "slug": f"kalendritest-{i}",
            "kirjeldus_lemmas": "",
            "kirjeldus_lemma_map": [],
        }
        data.update(row)
        # hoia hist_year/hist_month kooskõlas, nagu save() seda teeks
        d = data.get("hist_date")
        if d is not None:
            data.setdefault("hist_year", d.year)
            data.setdefault("hist_month", d.month)
        objs.append(Artikkel(**data))
    return Artikkel.objects.bulk_create(objs)


def boundary_rows() -> list[dict]:
    """Kuupäevad täpselt igal kalendripiiril ja sellest ühe päeva võrra üle."""
    rows = []
    for boundary, _ in SHIFT_TABLE:
        rows.append({"hist_date": boundary})
        rows.append({"hist_date": boundary + timedelta(days=1)})
    rows += [
        {"hist_date": date(1581, 1, 1)},                 # enne gregooriuse reformi
        {"hist_date": date(2026, 6, 15)},                # tänapäev
        {"hist_date": None, "hist_year": 1887},          # ainult aasta
        {"hist_date": None, "hist_year": 1887, "hist_month": 3},  # aasta + kuu
        {"hist_date": None, "hist_year": None},          # andmed puuduvad
    ]
    return rows


# -------------------------------------------------------------------- SQL


def call_sql(sql: str, params=None):
    """Käivita üks SELECT ja tagasta esimene veerg esimesest reast."""
    with connection.cursor() as cur:
        cur.execute(sql, params or [])
        row = cur.fetchone()
    return row[0] if row else None


def db_function_exists(name: str) -> bool:
    return bool(call_sql(
        "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE p.proname = %s",
        [name],
    ))


def as_date(value):
    """
    Normaliseeri datetime -> date võrdluseks.
    (Vajalik, sest osa välju tuleb DB-st datetime'ina, osa date'ina.)
    """
    if isinstance(value, datetime):
        return value.date()
    return value
