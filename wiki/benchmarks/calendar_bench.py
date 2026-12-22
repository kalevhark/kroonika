"""
Jõudluse võrdlus: ORM Case/When (vana) vs PostgreSQL IMMUTABLE funktsioonid (uus).

Mõõdetakse nelja reaalset kasutusmustrit:
    annotate_fetch   - kogu queryset annoteerimine + materialiseerimine
    sel_kuul         - dob__month filter (DaatumitegaManager.sel_kuul)
    sel_aastal       - dob__year filter (DaatumitegaManager.sel_aastal)
    search_index     - järjestusvõtme arvutus + ORDER BY + LIMIT (lehitsemine)

Iga stsenaarium käivitatakse mõlema implementatsiooniga identsetel andmetel,
samas protsessis, sama DB-ühendusega. Lisaks kontrollitakse, et tulemused
oleksid *täpselt* samad (parity_check).
"""
from __future__ import annotations

import gc
import statistics
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db import connection, reset_queries
from django.db.models import F
from django.test.utils import CaptureQueriesContext

from wiki.expressions import HistSearchIndex, HistYear, Ukj
from wiki.models import Artikkel
from .legacy import (
    add_extra_fields_to_queryset_legacy,
    legacy_search_index_annotation,
)

BENCH_MARKER = "[[bench]]"  # seemnetud read märgistame, et need hiljem kustutada


# ---------------------------------------------------------------- abiklassid


class FakeRequest:
    """Minimaalne request-asendus get_calendarstatus() jaoks (ilma session middlewareta)."""

    class _User:
        is_authenticated = True
        is_staff = True

    def __init__(self, calendar_system="ukj", is_staff=True):
        self.session = {
            "calendar_system": calendar_system,
            "user_calendar_view_last": "1925-01",
        }
        self.user = self._User()
        self.user.is_staff = is_staff


@dataclass
class Timing:
    label: str
    variant: str          # "vana" | "uus"
    runs: list[float] = field(default_factory=list)
    rows: int = 0
    sql: str = ""

    @property
    def best(self) -> float:
        return min(self.runs) if self.runs else float("nan")

    @property
    def median(self) -> float:
        return statistics.median(self.runs) if self.runs else float("nan")

    @property
    def stdev(self) -> float:
        return statistics.pstdev(self.runs) if len(self.runs) > 1 else 0.0


@dataclass
class Ctx:
    """Testikontekst: andmemaht, korduste arv, kalendrivalik."""
    repeats: int = 7
    warmup: int = 2
    calendar_system: str = "ukj"
    limit: int | None = None      # LIMIT lehitsemise stsenaariumis
    page_size: int = 50

    @property
    def request(self):
        return FakeRequest(self.calendar_system)


# ------------------------------------------------------------------ mõõtmine


@contextmanager
def _timed():
    gc.collect()
    gc.disable()
    t0 = time.perf_counter()
    try:
        yield lambda: time.perf_counter() - t0
    finally:
        gc.enable()


def _run_once(fn):
    with _timed() as elapsed:
        rows = fn()
        dt = elapsed()
    return dt, rows


def measure(label, variant, fn, ctx: Ctx) -> Timing:
    """Käivita fn() warmup + repeats korda, tagasta Timing."""
    t = Timing(label=label, variant=variant)
    for _ in range(ctx.warmup):
        fn()
    for _ in range(ctx.repeats):
        dt, rows = _run_once(fn)
        t.runs.append(dt)
        t.rows = rows
    return t


# -------------------------------------------------------------- stsenaariumid
#
# Iga stsenaarium on (nimi, vana_callable_factory, uus_callable_factory).
# Factory saab ctx ja tagastab callable'i, mis teeb päringu ja tagastab ridade arvu.


def _base_qs():
    # ilma manageri filtrita - võrdleme puhast kalendriarvutust
    return Artikkel.objects.all()


# --- 1. annotate + fetch ---------------------------------------------------

def _old_annotate_fetch(ctx):
    def run():
        qs = add_extra_fields_to_queryset_legacy(
            None, _base_qs(), calendar_system=ctx.calendar_system
        ).values_list("id", "dob", "doe", "yob", "yoe")
        return len(list(qs))
    return run


def _new_annotate_fetch(ctx):
    def run():
        qs = _base_qs()
        if ctx.calendar_system == "ukj":
            qs = qs.annotate(dob=Ukj(F("hist_date")), doe=Ukj(F("hist_enddate")))
        else:
            qs = qs.annotate(dob=F("hist_date"), doe=F("hist_enddate"))
        qs = qs.annotate(
            yob=HistYear(F("dob"), F("hist_year")),
            yoe=HistYear(F("doe"), F("hist_endyear")),
        ).values_list("id", "dob", "doe", "yob", "yoe")
        return len(list(qs))
    return run


# --- 2. sel_kuul (dob__month filter) --------------------------------------

def _old_sel_kuul(ctx, month=6):
    def run():
        qs = add_extra_fields_to_queryset_legacy(
            None, _base_qs(), calendar_system=ctx.calendar_system
        ).filter(dob__month=month).values_list("id", flat=True)
        return len(list(qs))
    return run


def _new_sel_kuul(ctx, month=6):
    def run():
        qs = _base_qs()
        if ctx.calendar_system == "ukj":
            qs = qs.annotate(dob=Ukj(F("hist_date")))
        else:
            qs = qs.annotate(dob=F("hist_date"))
        qs = qs.filter(dob__month=month).values_list("id", flat=True)
        return len(list(qs))
    return run


# --- 3. sel_aastal (dob__year filter) -------------------------------------

def _old_sel_aastal(ctx, year=1925):
    def run():
        qs = add_extra_fields_to_queryset_legacy(
            None, _base_qs(), calendar_system=ctx.calendar_system
        ).filter(dob__year=year).values_list("id", flat=True)
        return len(list(qs))
    return run


def _new_sel_aastal(ctx, year=1925):
    def run():
        qs = _base_qs()
        if ctx.calendar_system == "ukj":
            qs = qs.annotate(dob=Ukj(F("hist_date")))
        else:
            qs = qs.annotate(dob=F("hist_date"))
        qs = qs.filter(dob__year=year).values_list("id", flat=True)
        return len(list(qs))
    return run


# --- 4. search_index + ORDER BY + LIMIT (lehitsemine) ---------------------

def _old_search_index(ctx):
    def run():
        qs = add_extra_fields_to_queryset_legacy(
            None, _base_qs(), calendar_system=ctx.calendar_system
        )
        qs = legacy_search_index_annotation(qs).values_list("id", "search_index")
        return len(list(qs[: ctx.page_size]))
    return run


def _new_search_index(ctx):
    def run():
        qs = _base_qs()
        if ctx.calendar_system == "ukj":
            qs = qs.annotate(dob=Ukj(F("hist_date")))
        else:
            qs = qs.annotate(dob=F("hist_date"))
        qs = qs.annotate(
            search_index=HistSearchIndex(
                F("dob"), F("hist_year"), F("hist_month"), F("id")
            )
        ).order_by("search_index").values_list("id", "search_index")
        return len(list(qs[: ctx.page_size]))
    return run


SCENARIOS = {
    "annotate_fetch": (_old_annotate_fetch, _new_annotate_fetch),
    "sel_kuul":       (_old_sel_kuul,       _new_sel_kuul),
    "sel_aastal":     (_old_sel_aastal,     _new_sel_aastal),
    "search_index":   (_old_search_index,   _new_search_index),
}


# ------------------------------------------------------------------ parity


def parity_check(ctx: Ctx, limit: int | None = None) -> dict:
    """
    Kontrolli, et vana ja uus annaksid identsed väärtused.
    Tagastab {'ok': bool, 'checked': int, 'diff': [...]}.
    """
    old_qs = add_extra_fields_to_queryset_legacy(
        None, _base_qs(), calendar_system=ctx.calendar_system
    )
    old_qs = legacy_search_index_annotation(old_qs)

    new_qs = _base_qs()
    if ctx.calendar_system == "ukj":
        new_qs = new_qs.annotate(dob=Ukj(F("hist_date")), doe=Ukj(F("hist_enddate")))
    else:
        new_qs = new_qs.annotate(dob=F("hist_date"), doe=F("hist_enddate"))
    new_qs = new_qs.annotate(
        yob=HistYear(F("dob"), F("hist_year")),
        yoe=HistYear(F("doe"), F("hist_endyear")),
        search_index=HistSearchIndex(F("dob"), F("hist_year"), F("hist_month"), F("id")),
    )

    fields = ("id", "dob", "doe", "yob", "yoe", "search_index")
    if limit:
        old_rows = old_qs.order_by("id").values_list(*fields)[:limit]
        new_rows = new_qs.order_by("id").values_list(*fields)[:limit]
    else:
        old_rows = old_qs.order_by("id").values_list(*fields)
        new_rows = new_qs.order_by("id").values_list(*fields)

    old_map = {r[0]: r[1:] for r in old_rows}
    new_map = {r[0]: r[1:] for r in new_rows}

    diff = []
    for pk, old_val in old_map.items():
        new_val = new_map.get(pk)
        if new_val != old_val:
            diff.append({"id": pk, "vana": old_val, "uus": new_val})
            if len(diff) >= 20:
                break
    return {"ok": not diff, "checked": len(old_map), "diff": diff}


# ----------------------------------------------------------------- EXPLAIN


def explain_plan(queryset, analyze=True) -> str:
    """Tagasta EXPLAIN (ANALYZE, BUFFERS) tekst antud querysetile."""
    sql, params = queryset.query.sql_with_params()
    opts = "ANALYZE, BUFFERS, COSTS, TIMING" if analyze else "COSTS"
    with connection.cursor() as cur:
        cur.execute(f"EXPLAIN ({opts}) {sql}", params)
        return "\n".join(row[0] for row in cur.fetchall())


def plan_uses_index(plan_text: str, index_name: str) -> bool:
    return index_name in plan_text


def count_queries(fn) -> int:
    with CaptureQueriesContext(connection) as cap:
        fn()
    return len(cap)


# -------------------------------------------------------------- seemneandmed


def seed_bench_rows(n: int, *, batch_size: int = 2000, start_year: int = 1850) -> int:
    """
    Lisa n sünteetilist Artikkel-rida bulk_create'iga (möödub save()-st,
    seega ilma EstNLTK lemmatiseerimiseta). Read märgistatakse BENCH_MARKERiga.
    """
    objs = []
    d0 = date(start_year, 1, 1)
    span = (date(1939, 12, 31) - d0).days
    for i in range(n):
        d = d0 + timedelta(days=(i * 7919) % span)  # algarv -> ühtlane hajutus
        has_date = i % 10 != 0                      # ~10% ainult aasta/kuu täpsus
        objs.append(
            Artikkel(
                kirjeldus=f"{BENCH_MARKER} jõudlustesti rida {i}",
                hist_date=d if has_date else None,
                hist_year=d.year,
                hist_month=d.month if (has_date or i % 20) else None,
                hist_enddate=(d + timedelta(days=i % 30)) if has_date and i % 3 == 0 else None,
                hist_endyear=None,
                slug=f"bench-{i}",
            )
        )
        if len(objs) >= batch_size:
            Artikkel.objects.bulk_create(objs, batch_size=batch_size)
            objs = []
    if objs:
        Artikkel.objects.bulk_create(objs, batch_size=batch_size)
    with connection.cursor() as cur:
        cur.execute(f"ANALYZE {Artikkel._meta.db_table}")
    return n


def cleanup_bench_rows() -> int:
    deleted, _ = Artikkel.objects.filter(kirjeldus__startswith=BENCH_MARKER).delete()
    return deleted


# -------------------------------------------------------------------- runner


def benchmark(ctx: Ctx, scenarios=None) -> list[tuple[Timing, Timing]]:
    """Käivita kõik stsenaariumid, tagasta [(vana, uus), ...]."""
    names = scenarios or list(SCENARIOS)
    results = []
    for name in names:
        old_factory, new_factory = SCENARIOS[name]
        # vaheldumisi, et masina koormuskõikumine mõjuks mõlemale võrdselt
        t_old = measure(name, "vana", old_factory(ctx), ctx)
        t_new = measure(name, "uus", new_factory(ctx), ctx)
        results.append((t_old, t_new))
    return results


def format_report(results, ctx: Ctx, rowcount: int, parity: dict | None = None) -> str:
    out = []
    out.append("=" * 78)
    out.append("KALENDRIARVUTUSE JÕUDLUSVÕRDLUS: ORM Case/When vs PostgreSQL funktsioonid")
    out.append("=" * 78)
    out.append(f"ridu tabelis : {rowcount}")
    out.append(f"kalender     : {ctx.calendar_system}")
    out.append(f"kordusi      : {ctx.repeats} (+{ctx.warmup} soojendus)")
    out.append(f"lehe suurus  : {ctx.page_size}")
    out.append("")
    hdr = f"{'stsenaarium':<16} {'vana ms':>10} {'uus ms':>10} {'vahe':>9} {'ridu':>8}"
    out.append(hdr)
    out.append("-" * len(hdr))
    for t_old, t_new in results:
        o, n = t_old.best * 1000, t_new.best * 1000
        if n > 0:
            ratio = o / n
            verdict = f"{ratio:.2f}x" if ratio >= 1 else f"-{1 / ratio:.2f}x"
        else:
            verdict = "n/a"
        out.append(f"{t_old.label:<16} {o:>10.2f} {n:>10.2f} {verdict:>9} {t_new.rows:>8}")
    out.append("")
    out.append("(aeg = parim mõõtmine; 'vahe' > 1x tähendab, et uus lahendus on kiirem)")
    if parity is not None:
        out.append("")
        status = "OK - tulemused identsed" if parity["ok"] else "VIGA - tulemused erinevad!"
        out.append(f"samaväärsus  : {status} ({parity['checked']} rida kontrollitud)")
        for d in parity["diff"][:5]:
            out.append(f"  id={d['id']}: vana={d['vana']} uus={d['uus']}")
    return "\n".join(out)
