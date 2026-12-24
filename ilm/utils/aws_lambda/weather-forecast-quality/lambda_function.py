"""
AWS Lambda: ilmaprognooside kvaliteedi hindamine.

Sisend : s3://valgalinn-logs/weather/...   (prognoosilogid + tegelikud vaatlused)
Väljund: s3://valgalinn-logs/reports/weather-forecast-quality.html
         s3://valgalinn-logs/reports/weather-forecast-quality.json
         (+ ajatempliga koopiad reports/history/)

Prognoosifaili veerud (CSV/TSV/semikoolon):
  1 timestamp | 2 yr.no temp | 3 yr.no sademed | 4 ignore | 5 ignore
  6 ilmateenistus temp | 7 ilmateenistus sademed
Vaatlusfaili veerud:
  1 timestamp | 2 temp | 3 sademed

Prognoosihorisont (6h / 12h / 24h) loetakse failinimest, nt:
  weather/2026/12/forecast-6h-2026-12-24.csv
  weather/2026/12/observations-2026-12-24.csv

Punktiarvestus (iga tunni kohta):
  100 - 10 * |dT|  (= -1 punkt iga 0.1 kraadi kohta)
      - 10 * |dP|  (= -1 punkt iga 0.1 mm kohta)
      - 10         (kui prognoos 0 mm, aga tegelikult sadas)
  Tulemus piiratud vahemikku 0..100.

Ajavöönd: kõik ajad kuvatakse Eesti ajas (Europe/Tallinn), formaadis dd.mmm.yyyy HH:MM.
"""

import csv
import gzip
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import boto3

try:
    from zoneinfo import ZoneInfo
except ImportError:                                        # väga vana runtime
    ZoneInfo = None

# --------------------------------------------------------------------------
# Seadistus
# --------------------------------------------------------------------------
BUCKET         = os.environ.get("BUCKET", "valgalinn-logs")
WEATHER_PREFIX = os.environ.get("WEATHER_PREFIX", "weather/")
REPORT_PREFIX  = os.environ.get("REPORT_PREFIX", "reports/valgalinn/")
REPORT_NAME    = os.environ.get("REPORT_NAME", "weather-forecast-quality")
KEEP_HISTORY   = os.environ.get("KEEP_HISTORY", "1") not in ("0", "false", "False")
MAX_DAYS       = int(os.environ.get("MAX_DAYS", "370"))
REPORT_TZ      = os.environ.get("REPORT_TZ", "Europe/Tallinn")   # kuvamise ajavöönd
LOG_TZ         = os.environ.get("LOG_TZ", "Europe/Tallinn")      # logide naive-aegade vöönd

HORIZONS  = (6, 12, 24)
PROVIDERS = ("yr.no", "ilmateenistus.ee")

ET_MONTHS = ("jaan", "veebr", "märts", "apr", "mai", "juuni",
             "juuli", "aug", "sept", "okt", "nov", "dets")

PENALTY_PER_UNIT_TEMP   = 10.0   # -1 p / 0.1 C
PENALTY_PER_UNIT_PRECIP = 10.0   # -1 p / 0.1 mm
ZERO_PRECIP_PENALTY     = 10.0   # lisatrahv "lubas kuiva, aga sadas"
MAX_SCORE               = 100.0

s3 = boto3.client("s3")


# --------------------------------------------------------------------------
# Ajavöönd (Europe/Tallinn). Kui tzdata puudub, kasutame EET/EEST reeglit ise.
# --------------------------------------------------------------------------
class _EstoniaTZ(timezone.__class__ if False else object):
    """Varulahendus: EET (UTC+2) / EEST (UTC+3), üleminek märtsi ja oktoobri
    viimasel pühapäeval kell 01:00 UTC."""

    @staticmethod
    def _last_sunday(year, month):
        d = datetime(year + (month == 12), (month % 12) + 1, 1, tzinfo=timezone.utc) - timedelta(days=1)
        return d - timedelta(days=(d.weekday() + 1) % 7)

    @classmethod
    def utcoffset_for(cls, dt_utc):
        y = dt_utc.year
        start = cls._last_sunday(y, 3).replace(hour=1)     # 01:00 UTC
        end = cls._last_sunday(y, 10).replace(hour=1)
        return timedelta(hours=3) if start <= dt_utc < end else timedelta(hours=2)


def _get_zone(name):
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:                                  # tzdata puudub
            pass
    return None


REPORT_ZONE = _get_zone(REPORT_TZ)
LOG_ZONE    = _get_zone(LOG_TZ)


def to_local(dt_utc):
    """UTC datetime -> kohalik aeg (Europe/Tallinn)."""
    if REPORT_ZONE is not None:
        return dt_utc.astimezone(REPORT_ZONE)
    off = _EstoniaTZ.utcoffset_for(dt_utc)
    return dt_utc.astimezone(timezone(off))


def local_naive_to_utc(dt_naive):
    """Logi naive ajatempel (eeldame Eesti aega) -> UTC."""
    if LOG_ZONE is not None:
        return dt_naive.replace(tzinfo=LOG_ZONE).astimezone(timezone.utc)
    guess = dt_naive.replace(tzinfo=timezone.utc)
    off = _EstoniaTZ.utcoffset_for(guess)
    return (dt_naive - off).replace(tzinfo=timezone.utc)


def tz_abbr(dt_utc):
    """'EET' või 'EEST'."""
    loc = to_local(dt_utc)
    name = loc.tzname()
    if name and name.isalpha():
        return name
    return "EEST" if loc.utcoffset() == timedelta(hours=3) else "EET"


def et_date(d):
    """date/datetime -> '24.dets.2026'"""
    return f"{d.day:02d}.{ET_MONTHS[d.month - 1]}.{d.year}"


def et_datetime(dt):
    """datetime -> '24.dets.2026 14:00'"""
    return f"{et_date(dt)} {dt.hour:02d}:{dt.minute:02d}"


# --------------------------------------------------------------------------
# Parsimise abifunktsioonid
# --------------------------------------------------------------------------
NUM_RE   = re.compile(r"[-+]?\d+(?:[.,]\d+)?")
HOR_RE   = re.compile(r"(?:^|[^0-9])(6|12|24)\s*h(?:our|_|-|\.|$)", re.I)
OBS_RE   = re.compile(r"(obs|observ|actual|real|measur|vaatlus|tegelik)", re.I)
DATE_RE  = re.compile(r"(20\d{2})[-_/]?(\d{2})[-_/]?(\d{2})")

TS_FORMATS = (
    "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H", "%Y/%m/%d %H:%M", "%d.%m.%Y %H:%M", "%d.%m.%Y %H",
    "%Y%m%d%H%M", "%Y%m%d%H", "%Y-%m-%dT%H",
)


def parse_ts(value):
    """Tekst -> UTC datetime (täistunnile ümardatud). Naive aeg loetakse Eesti ajaks."""
    if value is None:
        return None
    s = str(value).strip().strip('"').strip("'")
    if not s:
        return None
    if s.isdigit() and len(s) in (10, 13):                 # unix epoch (alati UTC)
        v = int(s)
        if len(s) == 13:
            v //= 1000
        return datetime.fromtimestamp(v, tz=timezone.utc).replace(
            minute=0, second=0, microsecond=0)
    s2 = s.replace("Z", "+0000")
    dt = None
    for fmt in TS_FORMATS:
        try:
            dt = datetime.strptime(s2, fmt)
            break
        except ValueError:
            continue
    if dt is None:
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = local_naive_to_utc(dt)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.replace(minute=0, second=0, microsecond=0)


def parse_temp(value):
    """Temperatuur kraadides; vahemiku korral esimene väärtus."""
    if value is None:
        return None
    s = str(value).replace("\u2212", "-")
    m = NUM_RE.search(s)
    return float(m.group(0).replace(",", ".")) if m else None


def parse_precip(value):
    """Sademed mm. Vahemikust (0.5-1.2, '1 - 3 mm') võetakse VÄIKSEIM väärtus."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s or s in ("-", "--", "none", "null", "nan", "n/a"):
        return None
    if s.startswith("<"):                                  # "<0.1 mm" -> 0.0
        return 0.0
    nums = [float(n.replace(",", ".")) for n in NUM_RE.findall(s.replace("\u2212", "-"))]
    nums = [n for n in nums if n >= 0]
    return min(nums) if nums else None


def split_row(line):
    """Rea tükeldamine: eelista ; tab | , muidu tühik."""
    for sep in (";", "\t", "|"):
        if sep in line:
            return [c.strip() for c in line.split(sep)]
    if "," in line:
        row = next(csv.reader([line]))
        if len(row) >= 3:
            return [c.strip() for c in row]
    return [c for c in re.split(r"\s{1,}", line.strip()) if c != ""]


def classify_key(key):
    """Failinimest -> ('obs', None) või ('fc', horisont) või (None, None)."""
    base = key.rsplit("/", 1)[-1]
    if OBS_RE.search(base):
        return "obs", None
    m = HOR_RE.search(base)
    if m:
        return "fc", int(m.group(1))
    return None, None


def key_date(key):
    m = DATE_RE.search(key)
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# S3 lugemine
# --------------------------------------------------------------------------
def list_log_keys(bucket, prefix, cutoff):
    paginator = s3.get_paginator("list_objects_v2")
    keys = []
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.endswith("/") or obj["Size"] == 0:
                continue
            if not re.search(r"\.(csv|log|txt|tsv|dat)(\.gz)?$", key, re.I):
                continue
            kd = key_date(key)
            if kd is not None and kd < cutoff - timedelta(days=2):
                continue
            if kd is None and obj["LastModified"] < cutoff - timedelta(days=2):
                continue
            keys.append(key)
    return sorted(keys)


def read_lines(bucket, key):
    body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    if key.endswith(".gz"):
        body = gzip.decompress(body)
    text = body.decode("utf-8-sig", errors="replace")
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            yield line


# --------------------------------------------------------------------------
# Logide parsimine
# --------------------------------------------------------------------------
def parse_forecast_lines(lines, horizon, forecasts):
    """
    Veerud: 1 ts | 2 yr temp | 3 yr sademed | 4 ignore | 5 ignore
            6 ilmateenistus temp | 7 ilmateenistus sademed
    forecasts[(provider, horizon)][dt] = (temp, precip)
    """
    n = 0
    for line in lines:
        c = split_row(line)
        if len(c) < 3:
            continue
        ts = parse_ts(c[0])
        if ts is None:
            continue                                        # päis vms
        t = parse_temp(c[1])
        p = parse_precip(c[2])
        if t is not None or p is not None:
            forecasts[("yr.no", horizon)][ts] = (t, p)
            n += 1
        # veerud 4 ja 5 ignoreeritakse
        if len(c) >= 7:
            t2 = parse_temp(c[5])
            p2 = parse_precip(c[6])
            if t2 is not None or p2 is not None:
                forecasts[("ilmateenistus.ee", horizon)][ts] = (t2, p2)
                n += 1
    return n


def parse_observation_lines(lines, observations):
    """Veerud: 1 ts | 2 temp | 3 sademed"""
    n = 0
    for line in lines:
        c = split_row(line)
        if len(c) < 2:
            continue
        ts = parse_ts(c[0])
        if ts is None:
            continue
        t = parse_temp(c[1])
        p = parse_precip(c[2]) if len(c) > 2 else None
        if t is None and p is None:
            continue
        observations[ts] = (t, p)
        n += 1
    return n


def load_data(bucket, prefix, cutoff):
    forecasts = defaultdict(dict)
    observations = {}
    stats = {"files": 0, "forecast_files": 0, "observation_files": 0, "skipped": 0}
    for key in list_log_keys(bucket, prefix, cutoff):
        kind, horizon = classify_key(key)
        if kind is None:
            stats["skipped"] += 1
            continue
        lines = read_lines(bucket, key)
        if kind == "obs":
            parse_observation_lines(lines, observations)
            stats["observation_files"] += 1
        else:
            parse_forecast_lines(lines, horizon, forecasts)
            stats["forecast_files"] += 1
        stats["files"] += 1
    return forecasts, observations, stats


# --------------------------------------------------------------------------
# Punktiarvestus
# --------------------------------------------------------------------------
def score_pair(ft, fp, ot, op):
    """(score, dT, dP, zero_miss) või None."""
    penalty = 0.0
    dT = dP = None
    zero_miss = False
    if ft is not None and ot is not None:
        dT = ft - ot
        penalty += abs(dT) * PENALTY_PER_UNIT_TEMP
    if fp is not None and op is not None:
        dP = fp - op
        penalty += abs(dP) * PENALTY_PER_UNIT_PRECIP
        if fp <= 0.0 and op > 0.0:
            penalty += ZERO_PRECIP_PENALTY
            zero_miss = True
    if dT is None and dP is None:
        return None
    return max(0.0, min(MAX_SCORE, MAX_SCORE - penalty)), dT, dP, zero_miss


def build_pairs(forecasts, observations):
    pairs = []
    for (provider, horizon), series in forecasts.items():
        for ts, (ft, fp) in series.items():
            obs = observations.get(ts)
            if obs is None:
                continue
            ot, op = obs
            res = score_pair(ft, fp, ot, op)
            if res is None:
                continue
            score, dT, dP, zero_miss = res
            pairs.append({
                "ts": ts,
                "provider": provider,
                "horizon": horizon,
                "score": round(score, 1),
                "fc_temp": ft, "fc_precip": fp,
                "obs_temp": ot, "obs_precip": op,
                "d_temp": None if dT is None else round(dT, 2),
                "d_precip": None if dP is None else round(dP, 2),
                "zero_precip_miss": zero_miss,
            })
    pairs.sort(key=lambda r: (r["ts"], r["provider"], r["horizon"]))
    return pairs


def aggregate(rows):
    if not rows:
        return {"n": 0, "score": None, "mae_temp": None, "mae_precip": None,
                "bias_temp": None, "bias_precip": None, "zero_precip_misses": 0,
                "perfect": 0}
    sc = [r["score"] for r in rows]
    dt = [r["d_temp"] for r in rows if r["d_temp"] is not None]
    dp = [r["d_precip"] for r in rows if r["d_precip"] is not None]
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    return {
        "n": len(rows),
        "score": round(sum(sc) / len(sc), 1),
        "mae_temp": avg([abs(x) for x in dt]),
        "mae_precip": avg([abs(x) for x in dp]),
        "bias_temp": avg(dt),
        "bias_precip": avg(dp),
        "zero_precip_misses": sum(1 for r in rows if r["zero_precip_miss"]),
        "perfect": sum(1 for r in rows if r["score"] >= 100.0),
    }


def matrix(rows):
    out = {}
    for p in PROVIDERS:
        out[p] = {}
        for h in HORIZONS:
            out[p][str(h)] = aggregate([r for r in rows
                                        if r["provider"] == p and r["horizon"] == h])
    return out


def build_report(pairs, now):
    periods = {}
    for label, days in (("last_24h", 1), ("last_30d", 30), ("last_365d", 365)):
        since = now - timedelta(days=days)
        periods[label] = matrix([r for r in pairs if r["ts"] > since])

    by_hour = defaultdict(list)
    for r in pairs:
        by_hour[r["ts"]].append(r)

    # viimased 24 tundi, UUSIM ESIMESENA
    hourly = []
    for i in range(0, 24):
        hour = (now - timedelta(hours=i)).replace(minute=0, second=0, microsecond=0)
        loc = to_local(hour)
        hourly.append({
            "hour": et_datetime(loc),                       # 24.dets.2026 14:00 (Eesti aeg)
            "hour_iso": loc.isoformat(),
            "hour_utc": hour.strftime("%Y-%m-%dT%H:00Z"),
            "cells": matrix(by_hour.get(hour, [])),
        })

    # päevad kohaliku aja järgi, uusim esimesena
    by_day = defaultdict(list)
    for r in pairs:
        by_day[to_local(r["ts"]).date()].append(r)
    daily = []
    for day in sorted(by_day, reverse=True):
        daily.append({
            "date": et_date(day),                           # 24.dets.2026
            "date_iso": day.isoformat(),
            "year": day.year, "month": day.month, "day": day.day,
            "cells": matrix(by_day[day]),
        })
    return periods, hourly, daily


# --------------------------------------------------------------------------
# Väljund
# --------------------------------------------------------------------------
PERIOD_LABELS = {"last_24h": "Viimased 24h", "last_30d": "Viimased 30 päeva",
                 "last_365d": "Viimane aasta (365 p)"}


def _fmt(v):
    return "&ndash;" if v is None else f"{v}"


def _score_class(v):
    if v is None:
        return "na"
    if v >= 90:
        return "s90"
    if v >= 75:
        return "s75"
    if v >= 50:
        return "s50"
    return "s0"


def render_period_table(periods):
    head = ["<tr><th>Periood</th><th>Aken</th>"]
    for p in PROVIDERS:
        head.append(f'<th colspan="5">{p}</th>')
    head.append("</tr><tr><th></th><th></th>")
    for _ in PROVIDERS:
        head.append("<th>Punktid</th><th>MAE T °C</th><th>MAE P mm</th>"
                    "<th>0mm eksim.</th><th>n</th>")
    head.append("</tr>")
    body = []
    for pl, pdata in periods.items():
        for i, h in enumerate(HORIZONS):
            cells = [f'<td rowspan="3" class="period">{PERIOD_LABELS[pl]}</td>'] if i == 0 else []
            cells.append(f"<td>{h}h</td>")
            for prov in PROVIDERS:
                a = pdata[prov][str(h)]
                cells.append(f'<td class="score {_score_class(a["score"])}">{_fmt(a["score"])}</td>')
                cells.append(f'<td>{_fmt(a["mae_temp"])}</td>')
                cells.append(f'<td>{_fmt(a["mae_precip"])}</td>')
                cells.append(f'<td>{a["zero_precip_misses"]}</td>')
                cells.append(f'<td>{a["n"]}</td>')
            body.append("<tr>" + "".join(cells) + "</tr>")
    return ("<table class='grid'><thead>" + "".join(head) +
            "</thead><tbody>" + "".join(body) + "</tbody></table>")


def render_wide_table(rows, key, key_label, table_id):
    head = [f'<tr><th rowspan="2">{key_label}</th>']
    for p in PROVIDERS:
        head.append(f'<th colspan="{len(HORIZONS)}">{p}</th>')
    head.append('<th rowspan="2">n</th></tr><tr>')
    for _ in PROVIDERS:
        for h in HORIZONS:
            head.append(f"<th>{h}h</th>")
    head.append("</tr>")
    body = []
    for row in rows:
        tds = [f'<td class="key">{row[key]}</td>']
        total = 0
        for p in PROVIDERS:
            for h in HORIZONS:
                a = row["cells"][p][str(h)]
                total += a["n"]
                title = ""
                if a["n"]:
                    title = (f' title="MAE T {a["mae_temp"]} °C / MAE P {a["mae_precip"]} mm'
                             f' / n={a["n"]}"')
                tds.append(f'<td class="score {_score_class(a["score"])}"{title}>'
                           f'{_fmt(a["score"])}</td>')
        tds.append(f"<td>{total}</td>")
        attrs = ""
        if key == "date":
            attrs = (f' data-year="{row["year"]}" data-month="{row["month"]:02d}"'
                     f' data-day="{row["day"]:02d}" data-iso="{row["date_iso"]}"')
        body.append(f"<tr{attrs}>" + "".join(tds) + "</tr>")
    return (f"<table class='grid' id='{table_id}'><thead>" + "".join(head) +
            "</thead><tbody>" + "".join(body) + "</tbody></table>")


def render_html(report):
    periods = report["periods"]
    meta = report["meta"]
    years = sorted({d["year"] for d in report["daily"]}, reverse=True)
    year_opts = "".join(f'<option value="{y}">{y}</option>' for y in years)
    month_opts = "".join(f'<option value="{m:02d}">{ET_MONTHS[m - 1]}</option>'
                         for m in range(1, 13))
    day_opts = "".join(f'<option value="{d:02d}">{d:02d}</option>' for d in range(1, 32))
    tz = meta["timezone_abbr"]
    return f"""<!DOCTYPE html>
<html lang="et"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ilmaprognooside kvaliteet &ndash; Valga</title>
<style>
 :root {{ --bg:#f6f7f9; --fg:#1d2733; --line:#d7dde5; }}
 body {{ font-family:-apple-system,"Segoe UI",Roboto,Arial,sans-serif; margin:0;
        background:var(--bg); color:var(--fg); }}
 header {{ background:#143d5e; color:#fff; padding:18px 24px; }}
 header h1 {{ margin:0; font-size:20px; }}
 header p {{ margin:4px 0 0; font-size:13px; opacity:.85; }}
 main {{ padding:20px 24px 60px; max-width:1200px; }}
 h2 {{ font-size:16px; margin:28px 0 8px; }}
 table.grid {{ border-collapse:collapse; background:#fff; font-size:13px;
              box-shadow:0 1px 2px rgba(0,0,0,.08); }}
 table.grid th, table.grid td {{ border:1px solid var(--line); padding:4px 8px;
              text-align:right; white-space:nowrap; }}
 table.grid th {{ background:#eef2f6; font-weight:600; text-align:center; }}
 td.key, td.period {{ text-align:left; font-weight:600; }}
 td.score {{ font-variant-numeric:tabular-nums; }}
 .s90 {{ background:#d8f3dc; }} .s75 {{ background:#f2f7cf; }}
 .s50 {{ background:#fde8cd; }} .s0 {{ background:#f8d2d2; }}
 .na  {{ background:#f4f4f4; color:#999; }}
 .filters {{ margin:10px 0; font-size:13px; }}
 .filters select, .filters input {{ padding:4px 6px; margin-right:6px;
              border:1px solid var(--line); border-radius:4px; }}
 .legend {{ font-size:12px; color:#52606d; margin-top:6px; line-height:1.5; }}
 .wrap {{ overflow-x:auto; }}
</style></head><body>
<header>
  <h1>Ilmaprognooside kvaliteet</h1>
  <p>Koostatud {meta['generated_at']} &middot; ajavöönd {meta['timezone']} ({tz})
     &middot; allikas s3://{meta['bucket']}/{meta['weather_prefix']}
     &middot; võrreldud tunde: {meta['pairs']} &middot; faile: {meta['files']}</p>
</header>
<main>

<h2>1. Koondtabel perioodide kaupa</h2>
<div class="wrap">{render_period_table(periods)}</div>
<p class="legend">100 punkti = prognoos langes vaatlusega kokku. &minus;1 punkt iga 0,1 °C ja iga
0,1 mm erinevuse eest, lisaks &minus;10 punkti, kui prognoositi 0 mm, kuid sademeid tuli.
Punktid on piiratud vahemikku 0&ndash;100. Sademete vahemikust (nt 1&ndash;3 mm) kasutatakse väikseimat väärtust.</p>

<h2>2. Viimased 24 tundi (uusim esimesena)</h2>
<div class="wrap">{render_wide_table(report['hourly'], 'hour', f'Aeg ({tz})', 'hourly')}</div>

<h2>3. Päevade kaupa (uusim esimesena)</h2>
<div class="filters">
  <select id="fYear"><option value="">Aasta (kõik)</option>{year_opts}</select>
  <select id="fMonth"><option value="">Kuu (kõik)</option>{month_opts}</select>
  <select id="fDay"><option value="">Päev (kõik)</option>{day_opts}</select>
  <input id="fText" type="search" placeholder="otsi kuupäeva, nt dets.2026">
  <button id="fReset">Lähtesta</button>
  <span id="fCount"></span>
</div>
<div class="wrap">{render_wide_table(report['daily'], 'date', 'Kuupäev', 'daily')}</div>

</main>
<script>
(function () {{
  var rows = Array.prototype.slice.call(document.querySelectorAll('#daily tbody tr'));
  var y = document.getElementById('fYear'), m = document.getElementById('fMonth'),
      d = document.getElementById('fDay'), t = document.getElementById('fText'),
      c = document.getElementById('fCount');
  function apply() {{
    var q = t.value.trim().toLowerCase(), shown = 0;
    rows.forEach(function (r) {{
      var hay = (r.cells[0].textContent + ' ' + (r.dataset.iso || '')).toLowerCase();
      var ok = (!y.value || r.dataset.year === y.value)
            && (!m.value || r.dataset.month === m.value)
            && (!d.value || r.dataset.day === d.value)
            && (!q || hay.indexOf(q) !== -1);
      r.style.display = ok ? '' : 'none';
      if (ok) shown++;
    }});
    c.textContent = shown + ' / ' + rows.length + ' päeva';
  }}
  [y, m, d].forEach(function (el) {{ el.addEventListener('change', apply); }});
  t.addEventListener('input', apply);
  document.getElementById('fReset').addEventListener('click', function () {{
    y.value = m.value = d.value = ''; t.value = ''; apply();
  }});
  apply();
}})();
</script>
</body></html>"""


def put_report(bucket, key, body, content_type):
    s3.put_object(Bucket=bucket, Key=key, Body=body.encode("utf-8"),
                  ContentType=content_type, CacheControl="max-age=300")
    return f"s3://{bucket}/{key}"


# --------------------------------------------------------------------------
# Handler
# --------------------------------------------------------------------------
def lambda_handler(event=None, context=None):
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    cutoff = now - timedelta(days=MAX_DAYS)

    forecasts, observations, fstats = load_data(BUCKET, WEATHER_PREFIX, cutoff)
    pairs = [p for p in build_pairs(forecasts, observations) if p["ts"] >= cutoff]
    periods, hourly, daily = build_report(pairs, now)

    now_local = to_local(now)
    report = {
        "meta": {
            "generated_at": et_datetime(now_local),          # 24.dets.2026 10:00
            "generated_at_iso": now_local.isoformat(),
            "generated_at_utc": now.isoformat(),
            "timezone": REPORT_TZ,
            "timezone_abbr": tz_abbr(now),
            "log_timezone": LOG_TZ,
            "date_format": "dd.mmm.yyyy HH:MM",
            "bucket": BUCKET,
            "weather_prefix": WEATHER_PREFIX,
            "providers": list(PROVIDERS),
            "horizons_h": list(HORIZONS),
            "forecast_columns": ["timestamp", "yr.no temp", "yr.no precip",
                                 "ignore", "ignore",
                                 "ilmateenistus.ee temp", "ilmateenistus.ee precip"],
            "scoring": {
                "base": MAX_SCORE,
                "penalty_per_0.1C": 1,
                "penalty_per_0.1mm": 1,
                "zero_precip_miss_penalty": ZERO_PRECIP_PENALTY,
                "clamped": [0, 100],
                "precip_range_rule": "lowest",
            },
            "pairs": len(pairs),
            "files": fstats["files"],
            "forecast_files": fstats["forecast_files"],
            "observation_files": fstats["observation_files"],
        },
        "periods": periods,
        "hourly": hourly,
        "daily": daily,
    }

    html = render_html(report)
    js = json.dumps(report, ensure_ascii=False, indent=2)

    written = [
        put_report(BUCKET, f"{REPORT_PREFIX}{REPORT_NAME}.json", js, "application/json"),
        put_report(BUCKET, f"{REPORT_PREFIX}{REPORT_NAME}.html", html, "text/html; charset=utf-8"),
    ]
    # if KEEP_HISTORY:
    #     stamp = now_local.strftime("%Y%m%dT%H%M")
    #     written.append(put_report(BUCKET, f"{REPORT_PREFIX}history/{REPORT_NAME}-{stamp}.json",
    #                               js, "application/json"))
    #     written.append(put_report(BUCKET, f"{REPORT_PREFIX}history/{REPORT_NAME}-{stamp}.html",
    #                               html, "text/html; charset=utf-8"))

    return {"statusCode": 200, "pairs": len(pairs), "files": fstats, "written": written}


if __name__ == "__main__":
    print(json.dumps(lambda_handler(), ensure_ascii=False, indent=2))
