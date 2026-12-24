"""
AWS Lambda: hourly nginx access-log analytics for valgalinn.access.log
----------------------------------------------------------------------
Runs every hour (EventBridge). Reads the nginx access log(s) from S3,
analyses the last 24 hours and writes HTML + JSON reports back to S3.

Metrics
  * total requests per hour (24 buckets)
  * total / 403 / bot requests per 5-minute bucket (288 buckets, JSON)
  * HTTP 403 / 429 / 50x per hour
  * bot requests per hour (User-Agent heuristics)
  * top IPs by 200 and by 403
  * top /24 and /16 subnets
  * top URLs, top bots, status-code distribution, traffic volume

Only Python stdlib + boto3 (present in the Lambda runtime). No layers needed.
"""

from __future__ import annotations

import gzip
import io
import json
from json import JSONEncoder
import logging
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import Iterable, Iterator

import boto3
from botocore.config import Config

LOG = logging.getLogger()
LOG.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

# --------------------------------------------------------------------------
# Configuration (environment variables)
# --------------------------------------------------------------------------
SRC_BUCKET      = os.environ.get("SRC_BUCKET", "valgalinn-logs")
SRC_PREFIX      = os.environ.get("SRC_PREFIX", "nginx/")          # where logs live
LOG_BASENAME    = os.environ.get("LOG_BASENAME", "valgalinn.access.log")
DST_BUCKET      = os.environ.get("DST_BUCKET", SRC_BUCKET)
DST_PREFIX      = os.environ.get("DST_PREFIX", "reports/valgalinn/")
WINDOW_HOURS    = int(os.environ.get("WINDOW_HOURS", "24"))
TOP_N           = int(os.environ.get("TOP_N", "20"))
BUCKET_MINUTES  = int(os.environ.get("BUCKET_MINUTES", "5"))      # fine-grained series
SITE_NAME       = os.environ.get("SITE_NAME", "valgalinn.ee")
MAX_OBJECT_AGE_H = int(os.environ.get("MAX_OBJECT_AGE_HOURS", str(WINDOW_HOURS + 6)))
INSTANCE_ID     = os.environ.get("INSTANCE_ID", "")

s3 = boto3.client("s3", config=Config(retries={"max_attempts": 5, "mode": "standard"}))

# --------------------------------------------------------------------------
# Log parsing
# --------------------------------------------------------------------------
# nginx "combined" (+ optional trailing fields: request_time, upstream_time, XFF)
LINE_RE = re.compile(
    r'^(?P<remote>\S+)\s+\S+\s+(?P<user>\S+)\s+'
    r'\[(?P<time>[^\]]+)\]\s+'
    r'"(?P<request>[^"]*)"\s+'
    r'(?P<status>\d{3})\s+(?P<bytes>\d+|-)'
    r'(?:\s+"(?P<referer>[^"]*)"\s+"(?P<agent>[^"]*)")?'
    r'(?P<rest>.*)$'
)
REQUEST_RE = re.compile(r'^(?P<method>[A-Z_]+)\s+(?P<path>\S+)(?:\s+(?P<proto>\S+))?$')
XFF_RE = re.compile(r'"((?:\d{1,3}\.){3}\d{1,3}(?:\s*,\s*[^"]*)?)"')

MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}

BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|archiver|scrape|scraper|fetcher|monitor|"
    r"curl|wget|python-requests|python-urllib|httpx|aiohttp|go-http-client|java/|okhttp|"
    r"libwww|lwp::|scrapy|headlesschrome|phantomjs|puppeteer|playwright|selenium|"
    r"facebookexternalhit|whatsapp|telegrambot|discordbot|slackbot|twitterbot|linkedinbot|"
    r"semrush|ahrefs|mj12|dotbot|petalbot|bytespider|dataforseo|serpstat|blexbot|zoominfo|"
    r"gptbot|ccbot|claudebot|anthropic|perplexity|applebot|amazonbot|meta-externalagent|"
    r"uptimerobot|pingdom|statuscake|nagios|zabbix|prometheus|masscan|nmap|nuclei|zgrab|"
    r"censys|shodan|palo alto|expanse|internet-measurement",
    re.IGNORECASE,
)
# "Good" bots we want to break out separately in the report
KNOWN_BOTS = [
    ("Googlebot", r"googlebot|google-inspectiontool|apis-google|adsbot-google"),
    ("Bingbot", r"bingbot|adidxbot|bingpreview"),
    ("YandexBot", r"yandex"),
    ("DuckDuckBot", r"duckduck"),
    ("Applebot", r"applebot"),
    ("AhrefsBot", r"ahrefs"),
    ("SemrushBot", r"semrush"),
    ("MJ12bot", r"mj12"),
    ("PetalBot", r"petalbot"),
    ("Bytespider", r"bytespider"),
    ("GPTBot (OpenAI)", r"gptbot|oai-searchbot|chatgpt-user"),
    ("ClaudeBot (Anthropic)", r"claudebot|anthropic"),
    ("PerplexityBot", r"perplexity"),
    ("Meta / Facebook", r"facebookexternalhit|meta-externalagent"),
    ("Uptime monitor", r"uptimerobot|pingdom|statuscake|zabbix|prometheus|nagios"),
    ("CLI / script (curl, wget, python)", r"curl|wget|python-requests|python-urllib|httpx|go-http-client|java/|okhttp"),
    ("Security scanner", r"masscan|nmap|nuclei|zgrab|censys|shodan|internet-measurement|expanse"),
]
KNOWN_BOTS = [(name, re.compile(pat, re.IGNORECASE)) for name, pat in KNOWN_BOTS]


def parse_time(raw: str) -> datetime | None:
    """'10/Oct/2026:13:55:36 +0300' -> aware datetime (UTC). Locale independent."""
    try:
        d = int(raw[0:2]); mon = MONTHS[raw[3:6]]; y = int(raw[7:11])
        hh = int(raw[12:14]); mm = int(raw[15:17]); ss = int(raw[18:20])
        tzs = raw[21:26]
        off = timedelta(hours=int(tzs[1:3]), minutes=int(tzs[3:5]))
        if tzs[0] == "-":
            off = -off
        return datetime(y, mon, d, hh, mm, ss, tzinfo=timezone(off)).astimezone(timezone.utc)
    except Exception:
        return None


def classify_bot(agent: str) -> str | None:
    if not agent or agent == "-":
        return "Unknown / empty UA"
    for name, rx in KNOWN_BOTS:
        if rx.search(agent):
            return name
    if BOT_RE.search(agent):
        return "Other bot"
    return None


def client_ip(remote: str, rest: str) -> str:
    """Prefer the first public IP from X-Forwarded-For if the log carries it."""
    if rest:
        m = XFF_RE.search(rest)
        if m:
            first = m.group(1).split(",")[0].strip()
            if first and first != "-":
                return first
    return remote


def net24(ip: str) -> str:
    p = ip.split(".")
    return f"{p[0]}.{p[1]}.{p[2]}.0/24" if len(p) == 4 else "unknown/24"


def net16(ip: str) -> str:
    p = ip.split(".")
    return f"{p[0]}.{p[1]}.0.0/16" if len(p) == 4 else "unknown/16"


# --------------------------------------------------------------------------
# S3 helpers
# --------------------------------------------------------------------------
def list_log_objects(bucket: str, prefix: str, basename: str, since: datetime) -> list[dict]:
    """valgalinn.access.log, .log.1, .log.1.gz, .log-20261223.gz ... (recently modified only)."""
    keys, paginator = [], s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            name = obj["Key"].rsplit("/", 1)[-1]
            if not name.startswith(basename):
                continue
            if obj["LastModified"] < since:        # rotated long ago -> skip
                continue
            if obj["Size"] == 0:
                continue
            keys.append(obj)
    keys.sort(key=lambda o: o["LastModified"])
    LOG.info("Matched %d log object(s): %s", len(keys), [k["Key"] for k in keys])
    return keys


def stream_lines(bucket: str, key: str) -> Iterator[str]:
    body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    if key.endswith(".gz"):
        stream = gzip.GzipFile(fileobj=body)                      # streaming decompress
        reader = io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
    else:
        reader = io.TextIOWrapper(body, encoding="utf-8", errors="replace")
    for line in reader:
        yield line


# --------------------------------------------------------------------------
# Cloudwatch helpers
# --------------------------------------------------------------------------
# subclass JSONEncoder
class DateTimeEncoder(JSONEncoder):
        #Override the default method
        def default(self, obj):
            if isinstance(obj, (date, datetime)):
                # return obj.isoformat()
                return obj.timestamp() * 1000 # epoch millieconds


def get_compute_resource_usage(
    start_time: datetime.datetime, 
    end_time: datetime.datetime
):
    cloudwatch_client = boto3.client('cloudwatch')

    response = cloudwatch_client.get_metric_statistics(
        Namespace='AWS/EC2',
        MetricName='CPUUtilization',
        Dimensions=[
            {
                'Name': 'InstanceId',
                'Value': INSTANCE_ID
            },
        ],
        StartTime=start_time,
        EndTime=end_time,
        Period=300, # 5 min interval
        Statistics=['Average']
    )

    datapoints = response['Datapoints']
    return datapoints

def get_cpucredit_balance(
    start_time: datetime.datetime, 
    end_time: datetime.datetime
):
    cloudwatch_client = boto3.client('cloudwatch')

    response = cloudwatch_client.get_metric_statistics(
        Namespace='AWS/EC2',
        MetricName='CPUCreditBalance',
        Dimensions=[
            {
                'Name': 'InstanceId',
                'Value': INSTANCE_ID
            },
        ],
        StartTime=start_time,
        EndTime=end_time,
        Period=300, # 5 min interval
        Statistics=['Average']
    )

    datapoints = response['Datapoints']
    return datapoints


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------
def analyse(lines: Iterable[str], start: datetime, end: datetime) -> dict:
    hours = [start + timedelta(hours=i) for i in range(int((end - start).total_seconds() // 3600))]
    hkey = [h.strftime("%Y-%m-%d %H:00") for h in hours]
    idx = {k: i for i, k in enumerate(hkey)}
    n = len(hkey)

    # ---- fine-grained (default 5 min) axis: 288 buckets over 24 h --------
    bsec = max(60, BUCKET_MINUTES * 60)
    start_ep = int(start.timestamp())
    n5 = int((end - start).total_seconds() // bsec)
    fine_total = [0] * n5
    fine_403 = [0] * n5
    fine_bots = [0] * n5

    z = lambda: [0] * n
    per_hour = {k: z() for k in
                ("total", "s403", "s429", "s5xx", "s2xx", "s404", "bots", "humans", "bytes", "unique_ips")}
    hour_ips = [set() for _ in range(n)]

    status_dist = Counter()
    ip_total, ip_200, ip_403, ip_429, ip_5xx = (Counter() for _ in range(5))
    n24_total, n24_403, n16_total, n16_403 = (Counter() for _ in range(4))
    bot_names, bot_ips = Counter(), Counter()
    top_urls, top_403_urls, top_5xx_urls, methods = Counter(), Counter(), Counter(), Counter()
    ua_counter = Counter()

    parsed = skipped = out_of_window = 0

    for raw in lines:
        m = LINE_RE.match(raw.rstrip("\n"))
        if not m:
            skipped += 1
            continue
        ts = parse_time(m.group("time"))
        if ts is None:
            skipped += 1
            continue
        if ts < start or ts >= end:
            out_of_window += 1
            continue
        k = ts.strftime("%Y-%m-%d %H:00")
        i = idx.get(k)
        if i is None:
            out_of_window += 1
            continue

        parsed += 1
        status = int(m.group("status"))
        agent = m.group("agent") or "-"
        ip = client_ip(m.group("remote"), m.group("rest") or "")
        nbytes = int(m.group("bytes")) if m.group("bytes") not in (None, "-") else 0
        rq = REQUEST_RE.match(m.group("request") or "")
        path = rq.group("path") if rq else "-"
        method = rq.group("method") if rq else "-"
        path = path.split("?", 1)[0][:200]
        bot = classify_bot(agent)

        # fine-grained bucket (5 min by default)
        j = (int(ts.timestamp()) - start_ep) // bsec
        if 0 <= j < n5:
            fine_total[j] += 1
            if status == 403:
                fine_403[j] += 1
            if bot:
                fine_bots[j] += 1

        per_hour["total"][i] += 1
        per_hour["bytes"][i] += nbytes
        hour_ips[i].add(ip)
        status_dist[status] += 1
        ip_total[ip] += 1
        n24_total[net24(ip)] += 1
        n16_total[net16(ip)] += 1
        methods[method] += 1
        top_urls[path] += 1
        ua_counter[agent[:160]] += 1

        if bot:
            per_hour["bots"][i] += 1
            bot_names[bot] += 1
            bot_ips[ip] += 1
        else:
            per_hour["humans"][i] += 1

        if 200 <= status < 300:
            per_hour["s2xx"][i] += 1
            ip_200[ip] += 1
        elif status == 403:
            per_hour["s403"][i] += 1
            ip_403[ip] += 1
            n24_403[net24(ip)] += 1
            n16_403[net16(ip)] += 1
            top_403_urls[path] += 1
        elif status == 404:
            per_hour["s404"][i] += 1
        elif status == 429:
            per_hour["s429"][i] += 1
            ip_429[ip] += 1
        if 500 <= status < 600:
            per_hour["s5xx"][i] += 1
            ip_5xx[ip] += 1
            top_5xx_urls[path] += 1

    per_hour["unique_ips"] = [len(s) for s in hour_ips]

    tot = sum(per_hour["total"])
    top = lambda c: [{"key": k, "count": v} for k, v in c.most_common(TOP_N)]

    def fine_ts(j: int) -> str:
        """ISO-8601 UTC timestamp of fine bucket j (bucket start)."""
        return datetime.fromtimestamp(start_ep + j * bsec, tz=timezone.utc)\
                       .isoformat(timespec="seconds")

    peak_j = fine_total.index(max(fine_total)) if tot else 0
    fine_key = f"per_{BUCKET_MINUTES}min"

    return {
        "meta": {
            "site": SITE_NAME,
            "source": f"s3://{SRC_BUCKET}/{SRC_PREFIX}{LOG_BASENAME}",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "window_start": start.isoformat(timespec="seconds"),
            "window_end": end.isoformat(timespec="seconds"),
            "window_hours": WINDOW_HOURS,
            "bucket_minutes": BUCKET_MINUTES,
            "lines_parsed": parsed,
            "lines_unparseable": skipped,
            "lines_outside_window": out_of_window,
        },
        "summary": {
            "total_requests": tot,
            "requests_2xx": sum(per_hour["s2xx"]),
            "requests_403": sum(per_hour["s403"]),
            "requests_404": sum(per_hour["s404"]),
            "requests_429": sum(per_hour["s429"]),
            "requests_5xx": sum(per_hour["s5xx"]),
            "bot_requests": sum(per_hour["bots"]),
            "human_requests": sum(per_hour["humans"]),
            "bot_share_pct": round(100 * sum(per_hour["bots"]) / tot, 2) if tot else 0.0,
            "error_rate_pct": round(100 * (sum(per_hour["s403"]) + sum(per_hour["s429"]) +
                                           sum(per_hour["s5xx"])) / tot, 2) if tot else 0.0,
            "unique_ips": len(ip_total),
            "unique_subnets_24": len(n24_total),
            "unique_subnets_16": len(n16_total),
            "bytes_sent": sum(per_hour["bytes"]),
            "avg_requests_per_hour": round(tot / n, 1) if n else 0,
            "peak_hour": hkey[per_hour["total"].index(max(per_hour["total"]))] if tot else None,
            "peak_hour_requests": max(per_hour["total"]) if tot else 0,
            f"peak_{BUCKET_MINUTES}min": fine_ts(peak_j) if tot else None,
            f"peak_{BUCKET_MINUTES}min_requests": max(fine_total) if tot else 0,
            f"peak_{BUCKET_MINUTES}min_rps": round(max(fine_total) / bsec, 2) if tot else 0.0,
            f"peak_{BUCKET_MINUTES}min_403": max(fine_403) if tot else 0,
            f"peak_{BUCKET_MINUTES}min_bots": max(fine_bots) if tot else 0,
        },
        # ---- requested: last 24 h in 5-minute periods --------------------
        fine_key: {
            "interval_minutes": BUCKET_MINUTES,
            "interval_seconds": bsec,
            "buckets": n5,
            "axis_start": start.isoformat(timespec="seconds"),
            "axis_end": end.isoformat(timespec="seconds"),
            "timezone": "UTC",
            "peak": {
                "ts": fine_ts(peak_j) if tot else None,
                "total": max(fine_total) if tot else 0,
                "http_403": max(fine_403) if tot else 0,
                "bots": max(fine_bots) if tot else 0,
            },
            # verbose form: one object per bucket (easy to read / filter)
            "data": [
                {"ts": fine_ts(j),
                 "epoch": start_ep + j * bsec,
                 "total": fine_total[j],
                 "http_403": fine_403[j],
                 "bots": fine_bots[j],
                 "rps": round(fine_total[j] / bsec, 3)}
                for j in range(n5)
            ],
            # compact form: parallel arrays, convenient for charting
            "series": {
                "ts": [fine_ts(j) for j in range(n5)],
                "total": fine_total,
                "http_403": fine_403,
                "bots": fine_bots,
            },
        },
        "hourly": [
            {"hour": hkey[i],
             "total": per_hour["total"][i],
             "http_2xx": per_hour["s2xx"][i],
             "http_403": per_hour["s403"][i],
             "http_404": per_hour["s404"][i],
             "http_429": per_hour["s429"][i],
             "http_5xx": per_hour["s5xx"][i],
             "bots": per_hour["bots"][i],
             "humans": per_hour["humans"][i],
             "unique_ips": per_hour["unique_ips"][i],
             "bytes": per_hour["bytes"][i]}
            for i in range(n)
        ],
        "status_distribution": [{"status": s, "count": c} for s, c in sorted(status_dist.items())],
        "top": {
            "ip_all": top(ip_total),
            "ip_200": top(ip_200),
            "ip_403": top(ip_403),
            "ip_429": top(ip_429),
            "ip_5xx": top(ip_5xx),
            "subnet_24": top(n24_total),
            "subnet_24_403": top(n24_403),
            "subnet_16": top(n16_total),
            "subnet_16_403": top(n16_403),
            "bot_ip": top(bot_ips),
            "bot_agent": top(bot_names),
            "url": top(top_urls),
            "url_403": top(top_403_urls),
            "url_5xx": top(top_5xx_urls),
            "user_agent": top(ua_counter),
            "method": [{"key": k, "count": v} for k, v in methods.most_common()],
        },
    }


# --------------------------------------------------------------------------
# HTML rendering (self-contained, no external assets)
# --------------------------------------------------------------------------
def _bar(value: int, maximum: int, color: str) -> str:
    pct = (value / maximum * 100) if maximum else 0
    return f'<div class="bar"><span style="width:{pct:.1f}%;background:{color}"></span></div>'


def _table(title: str, rows: list[dict], col: str, note: str = "") -> str:
    if not rows:
        return f'<div class="card"><h3>{escape(title)}</h3><p class="muted">Andmeid ei ole</p></div>'
    mx = max(r["count"] for r in rows)
    body = "".join(
        f'<tr><td class="rank">{i}</td><td class="mono">{escape(str(r["key"]))}</td>'
        f'<td class="num">{r["count"]:,}</td><td class="barcell">{_bar(r["count"], mx, "#2f6fed")}</td></tr>'
        for i, r in enumerate(rows, 1)
    )
    n = f'<p class="muted">{escape(note)}</p>' if note else ""
    return (f'<div class="card"><h3>{escape(title)}</h3>{n}'
            f'<table><thead><tr><th>#</th><th>{escape(col)}</th><th class="num">Päringuid</th>'
            f'<th></th></tr></thead><tbody>{body}</tbody></table></div>')


def _fine_chart(fine: dict) -> str:
    """Dense SVG sparkline for the 288 five-minute buckets."""
    ser = fine["series"]
    tot, e403, bots = ser["total"], ser["http_403"], ser["bots"]
    n = len(tot)
    if not n:
        return '<p class="muted">Andmeid ei ole</p>'
    mx = max(max(tot), 1)
    W, H = 1200, 180
    bw = W / n

    def rects(vals, cls):
        out = []
        for j, v in enumerate(vals):
            if not v:
                continue
            h = v / mx * H
            out.append(f'<rect class="{cls}" x="{j*bw:.2f}" y="{H-h:.2f}" '
                       f'width="{max(bw-0.4, 0.6):.2f}" height="{h:.2f}"><title>'
                       f'{escape(ser["ts"][j][11:16])} UTC — kokku {tot[j]}, 403 {e403[j]}, bot {bots[j]}'
                       f'</title></rect>')
        return "".join(out)

    ticks = "".join(
        f'<text class="tick" x="{j*bw:.1f}" y="{H+14}">{escape(ser["ts"][j][11:16])}</text>'
        for j in range(0, n, max(1, n // 12))
    )
    return (f'<svg class="fine" viewBox="0 0 {W} {H+20}" preserveAspectRatio="none">'
            f'{rects(tot, "ft")}{rects(bots, "fb")}{rects(e403, "fe")}{ticks}</svg>')


def render_html(d: dict) -> str:
    s, meta, hourly = d["summary"], d["meta"], d["hourly"]
    bm = meta.get("bucket_minutes", 5)
    fine = d.get(f"per_{bm}min", {})
    mx = max([h["total"] for h in hourly] or [1]) or 1

    hrows = "".join(
        f'<tr><td class="mono">{escape(h["hour"])}</td>'
        f'<td class="num">{h["total"]:,}</td>'
        f'<td class="barcell">{_bar(h["total"], mx, "#2f6fed")}</td>'
        f'<td class="num {"warn" if h["http_403"] else ""}">{h["http_403"]:,}</td>'
        f'<td class="num {"warn" if h["http_429"] else ""}">{h["http_429"]:,}</td>'
        f'<td class="num {"bad" if h["http_5xx"] else ""}">{h["http_5xx"]:,}</td>'
        f'<td class="num">{h["bots"]:,}</td>'
        f'<td class="num">{h["unique_ips"]:,}</td></tr>'
        for h in hourly
    )
    spark = "".join(
        f'<div class="col" title="{escape(h["hour"])}: {h["total"]} päringut, '
        f'403={h["http_403"]}, 429={h["http_429"]}, 5xx={h["http_5xx"]}">'
        f'<i class="e5" style="height:{h["http_5xx"]/mx*100:.1f}%"></i>'
        f'<i class="e4" style="height:{h["http_429"]/mx*100:.1f}%"></i>'
        f'<i class="e3" style="height:{h["http_403"]/mx*100:.1f}%"></i>'
        f'<i class="b"  style="height:{h["bots"]/mx*100:.1f}%"></i>'
        f'<i class="t"  style="height:{h["total"]/mx*100:.1f}%"></i>'
        f'<label>{escape(h["hour"][11:13])}</label></div>'
        for h in hourly
    )
    sd = "".join(f'<tr><td class="mono">{r["status"]}</td><td class="num">{r["count"]:,}</td></tr>'
                 for r in d["status_distribution"])

    def kpi(label, value, sub="", cls=""):
        return (f'<div class="kpi {cls}"><div class="kpi-l">{escape(label)}</div>'
                f'<div class="kpi-v">{value}</div><div class="kpi-s">{escape(sub)}</div></div>')

    fine_block = ""
    if fine:
        pk = fine.get("peak", {})
        fine_block = f"""
<h2>{bm}-minutiline lahutus ({fine['buckets']} ajavahemikku)</h2>
<div class="card">{_fine_chart(fine)}</div>
<div class="legend">
<span><b style="background:#2f6fed"></b>kokku</span><span><b style="background:#6f4fe0"></b>botid</span>
<span><b style="background:#e0a300"></b>403</span>
<span class="muted">Tipp: {escape(str(pk.get('ts') or '-'))} — {pk.get('total', 0):,} päringut
({s.get(f'peak_{bm}min_rps', 0)} req/s), 403={pk.get('http_403', 0):,}, botid={pk.get('bots', 0):,}</span></div>
"""

    return f"""<!doctype html>
<html lang="et"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nginx logianalüüs — {escape(meta['site'])}</title>
<style>
:root{{--bg:#0f1420;--card:#161d2d;--line:#263047;--txt:#e6eaf3;--mut:#8d9ab5;--acc:#2f6fed}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--txt);font:14px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}}
.wrap{{max-width:1280px;margin:0 auto;padding:28px 18px 60px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin:34px 0 12px;color:#cdd6ea}}
h3{{font-size:15px;margin:0 0 10px}}
.muted{{color:var(--mut);font-size:12px;margin:2px 0 10px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:12px;margin-top:18px}}
.kpi{{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--acc);border-radius:10px;padding:12px 14px}}
.kpi.warn{{border-left-color:#e0a300}} .kpi.bad{{border-left-color:#e05260}} .kpi.ok{{border-left-color:#30b36b}}
.kpi-l{{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.5px}}
.kpi-v{{font-size:24px;font-weight:650;margin-top:4px}} .kpi-s{{color:var(--mut);font-size:11px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:14px;overflow:auto}}
.grid2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:14px}}
table{{width:100%;border-collapse:collapse}}
th,td{{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}}
th{{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.4px}}
td.num,th.num{{text-align:right;font-variant-numeric:tabular-nums}}
td.rank{{color:var(--mut);width:28px}} .mono{{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}}
.warn{{color:#f0b429}} .bad{{color:#ff6b7a;font-weight:600}}
.bar{{background:#0e1626;border-radius:3px;height:8px;width:160px}}
.bar span{{display:block;height:8px;border-radius:3px}}
.barcell{{width:170px}}
.chart{{display:flex;align-items:flex-end;gap:4px;height:220px;padding:10px 4px 0;background:var(--card);
border:1px solid var(--line);border-radius:10px}}
.col{{position:relative;flex:1;height:100%;display:flex;align-items:flex-end;justify-content:center}}
.col i{{position:absolute;bottom:18px;width:72%;border-radius:2px 2px 0 0}}
.col i.t{{background:#2f6fed;opacity:.85;z-index:1}} .col i.b{{background:#6f4fe0;z-index:2}}
.col i.e3{{background:#e0a300;z-index:3}} .col i.e4{{background:#e07b00;z-index:4}} .col i.e5{{background:#e05260;z-index:5}}
.col label{{position:absolute;bottom:0;font-size:10px;color:var(--mut)}}
svg.fine{{width:100%;height:200px;display:block}}
svg.fine rect.ft{{fill:#2f6fed;opacity:.85}} svg.fine rect.fb{{fill:#6f4fe0}} svg.fine rect.fe{{fill:#e0a300}}
svg.fine text.tick{{fill:#8d9ab5;font-size:10px}}
.legend{{display:flex;gap:16px;flex-wrap:wrap;color:var(--mut);font-size:12px;margin:8px 2px 0;align-items:center}}
.legend b{{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px}}
footer{{color:var(--mut);font-size:11px;margin-top:30px;border-top:1px solid var(--line);padding-top:12px}}
</style></head><body><div class="wrap">
<h1>Nginx access-log analüüs — {escape(meta['site'])}</h1>
<p class="muted">Allikas: <span class="mono">{escape(meta['source'])}</span> ·
Periood: <span class="mono">{escape(meta['window_start'])} → {escape(meta['window_end'])}</span> (UTC, {meta['window_hours']} h) ·
Genereeritud: <span class="mono">{escape(meta['generated_at'])}</span></p>

<div class="kpis">
{kpi("Päringuid kokku", f"{s['total_requests']:,}", f"keskm. {s['avg_requests_per_hour']}/h")}
{kpi("HTTP 2xx", f"{s['requests_2xx']:,}", "õnnestunud", "ok")}
{kpi("HTTP 403", f"{s['requests_403']:,}", "keelatud", "warn" if s['requests_403'] else "")}
{kpi("HTTP 429", f"{s['requests_429']:,}", "rate limit", "warn" if s['requests_429'] else "")}
{kpi("HTTP 50x", f"{s['requests_5xx']:,}", "serveri vead", "bad" if s['requests_5xx'] else "ok")}
{kpi("Botipäringud", f"{s['bot_requests']:,}", f"{s['bot_share_pct']}% kogumahust")}
{kpi("Unikaalsed IP-d", f"{s['unique_ips']:,}", f"/24: {s['unique_subnets_24']:,} · /16: {s['unique_subnets_16']:,}")}
{kpi("Tipptund", escape(str(s['peak_hour'] or '-')), f"{s['peak_hour_requests']:,} päringut")}
{kpi(f"Tipp {bm} min", escape(str(s.get(f'peak_{bm}min') or '-'))[11:16] or '-',
     f"{s.get(f'peak_{bm}min_requests', 0):,} päringut · {s.get(f'peak_{bm}min_rps', 0)} req/s", "warn")}
</div>

<h2>Päringud tundide lõikes</h2>
<div class="chart">{spark}</div>
<div class="legend">
<span><b style="background:#2f6fed"></b>kokku</span><span><b style="background:#6f4fe0"></b>botid</span>
<span><b style="background:#e0a300"></b>403</span><span><b style="background:#e07b00"></b>429</span>
<span><b style="background:#e05260"></b>50x</span></div>
{fine_block}
<div class="card" style="margin-top:14px">
<table><thead><tr><th>Tund (UTC)</th><th class="num">Kokku</th><th></th>
<th class="num">403</th><th class="num">429</th><th class="num">50x</th>
<th class="num">Botid</th><th class="num">Uniq IP</th></tr></thead><tbody>{hrows}</tbody></table></div>

<h2>Top IP-aadressid</h2>
<div class="grid2">
{_table("Top IP — HTTP 200 (õnnestunud)", d['top']['ip_200'], "IP-aadress")}
{_table("Top IP — HTTP 403 (keelatud)", d['top']['ip_403'], "IP-aadress", "Blokeerimise kandidaadid")}
{_table("Top IP — HTTP 429 (rate limit)", d['top']['ip_429'], "IP-aadress")}
{_table("Top IP — kõik päringud", d['top']['ip_all'], "IP-aadress")}
</div>

<h2>Alamvõrgud</h2>
<div class="grid2">
{_table("Top /24 võrgud (255.255.255.0)", d['top']['subnet_24'], "Alamvõrk")}
{_table("Top /24 võrgud — ainult 403", d['top']['subnet_24_403'], "Alamvõrk")}
{_table("Top /16 võrgud (255.255.0.0)", d['top']['subnet_16'], "Alamvõrk")}
{_table("Top /16 võrgud — ainult 403", d['top']['subnet_16_403'], "Alamvõrk")}
</div>

<h2>Botid ja kliendid</h2>
<div class="grid2">
{_table("Botid tüübi järgi", d['top']['bot_agent'], "Bot")}
{_table("Top boti IP-d", d['top']['bot_ip'], "IP-aadress")}
{_table("Top User-Agent", d['top']['user_agent'], "User-Agent")}
<div class="card"><h3>Staatuskoodide jaotus</h3>
<table><thead><tr><th>Kood</th><th class="num">Päringuid</th></tr></thead><tbody>{sd}</tbody></table></div>
</div>

<h2>URL-id</h2>
<div class="grid2">
{_table("Top URL-id", d['top']['url'], "Tee")}
{_table("Top URL-id — HTTP 403", d['top']['url_403'], "Tee")}
{_table("Top URL-id — HTTP 5xx", d['top']['url_5xx'], "Tee")}
</div>

<footer>Read: parsitud {meta['lines_parsed']:,} · akna välised {meta['lines_outside_window']:,} ·
parsimata {meta['lines_unparseable']:,}. Aegade arvestus UTC. Automaatselt genereeritud AWS Lambda poolt.</footer>
</div></body></html>"""


# --------------------------------------------------------------------------
# Handler
# --------------------------------------------------------------------------
def lambda_handler(event, context):
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    end = now                                  # exclusive, current full hour
    start = end - timedelta(hours=WINDOW_HOURS)
    since = end - timedelta(hours=MAX_OBJECT_AGE_H)

    objs = list_log_objects(SRC_BUCKET, SRC_PREFIX, LOG_BASENAME, since)
    if not objs:
        LOG.warning("No log objects matched s3://%s/%s%s*", SRC_BUCKET, SRC_PREFIX, LOG_BASENAME)

    def all_lines():
        for o in objs:
            LOG.info("Reading s3://%s/%s (%.1f MB)", SRC_BUCKET, o["Key"], o["Size"] / 1e6)
            yield from stream_lines(SRC_BUCKET, o["Key"])

    report = analyse(all_lines(), start, end)
    report["meta"]["source_objects"] = [{"key": o["Key"], "size": o["Size"]} for o in objs]

    html = render_html(report)
    payload = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
    # slim JSON for dashboards: just the 5-minute series
    fine_key = f"per_{BUCKET_MINUTES}min"
    fine_payload = json.dumps(
        {"meta": report["meta"], fine_key: report[fine_key]},
        ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    # stamp = end.strftime("%Y/%m/%d/%H")
    start_time = (
        datetime.datetime.combine(now, datetime.time.min) - 
        datetime.timedelta(hours=WINDOW_HOURS) # eelmise p2eva algusest
    )
    aws_compute_resource_usage = get_compute_resource_usage(start_time, now)
    aws_compute_resource_usage_payload = json.dumps(
        aws_compute_resource_usage,
        ensure_ascii=False, 
        indent=2, 
        cls=DateTimeEncoder
    ).encode("utf-8")
    aws_cpucredit_balance = get_cpucredit_balance(start_time, now)
    aws_cpucredit_balance_payload = json.dumps(
        aws_cpucredit_balance,
        ensure_ascii=False, 
        indent=2, 
        cls=DateTimeEncoder
    ).encode("utf-8")
    keys = {
        # f"{DST_PREFIX}history/{stamp}/report.json": (payload, "application/json; charset=utf-8"),
        # f"{DST_PREFIX}history/{stamp}/report.html": (html.encode("utf-8"), "text/html; charset=utf-8"),
        # f"{DST_PREFIX}history/{stamp}/{fine_key}.json": (fine_payload, "application/json; charset=utf-8"),
        f"{DST_PREFIX}latest.json": (payload, "application/json; charset=utf-8"),
        f"{DST_PREFIX}latest.html": (html.encode("utf-8"), "text/html; charset=utf-8"),
        f"{DST_PREFIX}latest-{fine_key}.json": (fine_payload, "application/json; charset=utf-8"),
        f"{DST_PREFIX}aws_compute_resource_usage.json": (aws_compute_resource_usage_payload, "application/json; charset=utf-8"),
        f"{DST_PREFIX}aws_cpucredit_balance.json": (aws_cpucredit_balance_payload, "application/json; charset=utf-8"),
    }
    for key, (body, ctype) in keys.items():
        s3.put_object(Bucket=DST_BUCKET, Key=key, Body=body, ContentType=ctype,
                      CacheControl="max-age=60", ServerSideEncryption="AES256")
        LOG.info("Wrote s3://%s/%s (%d bytes)", DST_BUCKET, key, len(body))

    LOG.info("Summary: %s", json.dumps(report["summary"]))
    return {
        "statusCode": 200,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "summary": report["summary"],
        "reports": [f"s3://{DST_BUCKET}/{k}" for k in keys],
    }
