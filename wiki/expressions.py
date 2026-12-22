from django.contrib.postgres.fields import ArrayField
from django.db import migrations
from django.db.models import DateField, Func, TextField, Value, BooleanField, IntegerField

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
