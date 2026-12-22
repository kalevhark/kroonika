"""
Varasem (ORM Case/When) implementatsioon, hoitakse ainult jõudluse ja
samaväärsuse võrdlemiseks uue PostgreSQL-funktsioonidel põhineva lahendusega.

NB! Siin ei tohi midagi muuta - see on "enne" seisu referents.
"""
from datetime import date, timedelta

from django.db.models import (
    Case, CharField, DateField, F, IntegerField, Value, When,
)
from django.db.models.functions import Cast, Coalesce, Concat, LPad


def add_extra_fields_to_queryset_legacy(request, queryset, *, calendar_system=None):
    """Identne wiki.models.add_extra_fields_to_queryset vana versiooniga."""
    from wiki.models import get_calendarstatus

    if calendar_system is None:
        calendar_system = get_calendarstatus(request)

    if calendar_system == "ukj":
        queryset = queryset.annotate(
            dob=Case(
                When(hist_date__gt=date(1918, 1, 31), then=F("hist_date")),
                When(hist_date__gt=date(1900, 2, 28), then=F("hist_date") + timedelta(days=13)),
                When(hist_date__gt=date(1800, 2, 28), then=F("hist_date") + timedelta(days=12)),
                When(hist_date__gt=date(1700, 2, 28), then=F("hist_date") + timedelta(days=11)),
                When(hist_date__gt=date(1582, 10, 5), then=F("hist_date") + timedelta(days=10)),
                default=F("hist_date"),
                output_field=DateField(),
            ),
            doe=Case(
                When(hist_enddate__gt=date(1918, 1, 31), then=F("hist_enddate")),
                When(hist_enddate__gt=date(1900, 2, 28), then=F("hist_enddate") + timedelta(days=13)),
                When(hist_enddate__gt=date(1800, 2, 28), then=F("hist_enddate") + timedelta(days=12)),
                When(hist_enddate__gt=date(1700, 2, 28), then=F("hist_enddate") + timedelta(days=11)),
                When(hist_enddate__gt=date(1582, 10, 5), then=F("hist_enddate") + timedelta(days=10)),
                default=F("hist_enddate"),
                output_field=DateField(),
            ),
        )
    else:  # vkj
        queryset = queryset.annotate(
            dob=F("hist_date"),
            doe=F("hist_enddate"),
        )

    queryset = queryset.annotate(
        yob=Coalesce("dob__year", "hist_year", 0, output_field=IntegerField()),
        yoe=Coalesce("doe__year", "hist_endyear", 0, output_field=IntegerField()),
    )
    return queryset


def legacy_search_index_annotation(queryset):
    """Vana Concat(LPad(...)) järjestusvõti."""
    return queryset.annotate(
        search_index=Concat(
            LPad(Cast(Coalesce("dob__year", "hist_year", 0), output_field=CharField()), 4, fill_text=Value("0")),
            LPad(Cast(Coalesce("dob__month", "hist_month", 0), output_field=CharField()), 2, fill_text=Value("0")),
            LPad(Cast(Coalesce("dob__day", 0), output_field=CharField()), 2, fill_text=Value("0")),
            LPad(Cast("id", output_field=CharField()), 7, fill_text=Value("0")),
        )
    ).order_by("search_index")
