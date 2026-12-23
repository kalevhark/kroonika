from __future__ import annotations

from django.contrib.postgres.fields import ArrayField
from django.db import migrations
from django.db.models import DateField, Func, TextField, Value, BooleanField, IntegerField
from django.db.models.fields import FloatField

# PostgreSQL põhine lahendus kuupäevateisendustele
# Eelduseks SQL funktsioonid 
# - wiki_ukj
# - wiki_hist_date, 
# - wiki_year
# - wiki_search_index 
# andmebaasiserveris kroonika_db andmebaasis

class Ukj(Func):
    """wiki_ukj(hist_date) -> ukj kuupäev."""
    function = "wiki_ukj"
    arity = 1
    output_field = DateField()


class HistDate(Func):
    """wiki_hist_date(hist_date, 'ukj'|'vkj') -> kuupäev kasutaja kalendris."""
    function = "wiki_hist_date"
    arity = 2
    output_field = DateField()

    def __init__(self, expression, calendar_system, **extra):
        if not hasattr(calendar_system, "resolve_expression"):
            calendar_system = Value(calendar_system, output_field=TextField())
        super().__init__(expression, calendar_system, **extra)


class HistYear(Func):
    """wiki_year(dob, hist_year) -> aasta, 0 kui teadmata."""
    function = "wiki_year"
    arity = 2
    output_field = IntegerField()


class HistSearchIndex(Func):
    """wiki_search_index(dob, hist_year, hist_month, id) -> 'YYYYMMDDiiiiiii'."""
    function = "wiki_search_index"
    arity = 4
    output_field = TextField()


# PostgreSQL põhine lahendus tekstiotsingule
# Eelduseks SQL funktsioonid 
# - estnltk_headline
# - estnltk_esc, 
# - estnltk_mark 
# andmebaasiserveris kroonika_db andmebaasis

class EstnltkHeadline(Func):
    function = "estnltk_headline"
    output_field = TextField()

class EstnltkMark(Func):
    """Full text with every query-matching lemma span wrapped in <mark>."""
    function = "estnltk_mark"
    output_field = TextField()

    def __init__(self, text_field, map_field, q_lemmas, *,
                 start_sel="<mark>", stop_sel="</mark>",
                 gap=1, escape=True, prefix=True):
        super().__init__(
            text_field, map_field,
            Value(list(q_lemmas), output_field=ArrayField(TextField())),
            Value(start_sel), Value(stop_sel),
            Value(gap, output_field=IntegerField()),
            Value(escape, output_field=BooleanField()),
            Value(prefix, output_field=BooleanField()),
        )


# """
# regex-otsingu avaldised.
# """

# class Haystack(Func):
#     """wiki_haystack(yob, kirjeldus) -> üks otsinguväli."""
#     function = "wiki_haystack"
#     arity = 2
#     output_field = TextField()


# class RegexMatch(Func):
#     """
#     Renderdab PostgreSQL operaatori:  (<avaldis> ~* '<muster>')

#     NB! Tahtlikult operaator, mitte funktsioonimähis - ainult operaatori
#     kujul saab planeerija kasutada pg_trgm GIN indeksit.
#     """
#     template = "(%(expressions)s)"
#     output_field = BooleanField()
#     conditional = True              # lubab kasutamist .filter() sees

#     def __init__(self, expression, pattern, *, case_sensitive=False, **extra):
#         self.arg_joiner = " ~ " if case_sensitive else " ~* "
#         if not hasattr(pattern, "resolve_expression"):
#             pattern = Value(pattern, output_field=TextField())
#         super().__init__(expression, pattern, **extra)


# class RegexMark(Func):
#     """wiki_mark(tekst, muster, lipud, avasilt, sulgsilt) -> HTML."""
#     function = "wiki_mark"
#     output_field = TextField()

#     def __init__(self, expression, pattern, *, flags="gi",
#                  open_tag="<mark>", close_tag="</mark>", **extra):
#         args = [expression] + [
#             Value(v, output_field=TextField())
#             for v in (pattern, flags, open_tag, close_tag)
#         ]
#         super().__init__(*args, **extra)


# class RegexCount(Func):
#     """wiki_regex_count(tekst, muster, lipud) -> vastete arv."""
#     function = "wiki_regex_count"
#     output_field = IntegerField()

#     def __init__(self, expression, pattern, *, flags="gi", **extra):
#         super().__init__(
#             expression,
#             Value(pattern, output_field=TextField()),
#             Value(flags, output_field=TextField()),
#             **extra,
#         )

# """
# Django Func-mähised wiki_headline() ja wiki_headline_rank() jaoks.

# Need lisanduvad olemasolevatele (Ukj, HistDate, HistYear, HistSearchIndex,
# Haystack, RegexCount, RegexMark, RegexMatch) wiki/expressions.py failis.
# """


# class Headline(Func):
#     """
#     Kontekstiväljavõte märgistatud vastetega.

#         Artikkel.objects.annotate(
#             vaade=Headline("kirjeldus", muster, radius=80, fragments=2)
#         )

#     Väljund on ALATI HTML-varjestatud - ainsad sildid on open_tag/close_tag.
#     Mallis tuleb kasutada `|safe`, mujal mitte kunagi.
#     """
#     function = "wiki_headline"
#     output_field = TextField()

#     def __init__(self, expression, pattern, flags="gi", radius=60,
#                  fragments=3, open_tag="<mark>", close_tag="</mark>",
#                  ellipsis="…", **extra):
#         super().__init__(
#             expression,
#             Value(pattern),
#             Value(flags),
#             Value(radius, output_field=IntegerField()),
#             Value(fragments, output_field=IntegerField()),
#             Value(open_tag),
#             Value(close_tag),
#             Value(ellipsis),
#             **extra,
#         )


# class HeadlineRank(Func):
#     """
#     Asjakohasuse hinne järjestamiseks: vastete arv + boonus varase vaste eest.

#     Odav heuristika, mitte ts_rank() - regexi puhul pole lemma-statistikat,
#     millele päris pingerida ehitada.
#     """
#     function = "wiki_headline_rank"
#     output_field = FloatField()

#     def __init__(self, expression, pattern, flags="gi", **extra):
#         super().__init__(expression, Value(pattern), Value(flags), **extra)
