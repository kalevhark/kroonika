## What's inside

```
wiki/
├── benchmarks/
│   ├── legacy.py            # frozen "before" implementation (Case/When + Concat/LPad)
│   └── calendar_bench.py    # timing harness, scenarios, parity check, seeding, EXPLAIN
├── management/commands/
│   └── bench_calendar.py    # python manage.py bench_calendar
└── tests/
    └── test_calendar_performance.py   # parity (always) + perf (tagged)
```

### `benchmarks/legacy.py`

A verbatim copy of the old `add_extra_fields_to_queryset()` and the old `search_index` annotation, kept as the "before" reference so both versions run **in the same process, same connection, same data**.

### `benchmarks/calendar_bench.py`

Four scenarios mirroring real usage:

| scenario | what it stresses |
| :---- | :---- |
| `annotate_fetch` | full-table annotate \+ materialise (`dob/doe/yob/yoe`) |
| `sel_kuul` | `dob__month=` filter — the index-eligible case |
| `sel_aastal` | `dob__year=` filter |
| `search_index` | sort key \+ `ORDER BY` \+ `LIMIT` (pagination) |

Plus: `seed_bench_rows()` (bulk\_create, bypasses `save()` so **no EstNLTK lemmatisation** skews timings — rows tagged `[[bench]]`), `cleanup_bench_rows()`, `explain_plan()` for `EXPLAIN (ANALYZE, BUFFERS)`, and `FakeRequest` so you don't need session middleware.

Timing uses `perf_counter`, GC disabled during the measured block, warmup runs, and reports **best** (min) — the standard way to suppress machine noise.

### Management command

```sh
python manage.py bench_calendar --seed 100000 --repeats 10 --explain
python manage.py bench_calendar --seed 250000 --json bench.json   # CI trend
python manage.py bench_calendar --cleanup
```

It first verifies `wiki_ukj` / `wiki_year` / `wiki_search_index` exist **and are `IMMUTABLE`** (warns loudly if not — that silently kills your functional indexes). Sample output:

```
stsenaarium         vana ms     uus ms      vahe     ridu
----------------------------------------------------------
annotate_fetch       412.70     318.40     1.30x   100000
sel_kuul             186.20      14.90    12.50x     8213
...
samaväärsus  : OK - tulemused identsed (100000 rida kontrollitud)
```
