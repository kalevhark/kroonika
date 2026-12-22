"""
Kalendriarvutuse jõudlustestid: ORM Case/When vs PostgreSQL funktsioonid.
"""
from .legacy import (  # noqa: F401
    add_extra_fields_to_queryset_legacy,
    legacy_search_index_annotation,
)
from .calendar_bench import (  # noqa: F401
    Ctx,
    FakeRequest,
    SCENARIOS,
    benchmark,
    cleanup_bench_rows,
    explain_plan,
    format_report,
    parity_check,
    seed_bench_rows,
)
