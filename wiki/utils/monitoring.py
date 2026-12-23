
from datetime import datetime, timedelta, timezone
import json
import os
import re
import subprocess
from zoneinfo import ZoneInfo

import boto3
from django.http import HttpRequest
import redis

EST_TZ = ZoneInfo("Europe/Tallinn")
AWS_CPUCREDIT_BALANCE_MAX = 576

def get_aws_log_data_old(
    request: HttpRequest = None
) -> list:
    r = redis.Redis(host='localhost', port=6379, decode_responses=True)
    reports = [
        "aws_compute_resource_usage",
        "aws_cpucredit_balance",
        "valgalinn_access_log_requests_total",
        "valgalinn_access_log_requests_403",
        "valgalinn_access_log_requests_bots"
    ]
    aws_data = {}
    for report in reports:
        if report in ["aws_compute_resource_usage", "aws_cpucredit_balance"]:
            data = json.loads(r.get(report))
            aws_data[report] = {
                str(int(el['Timestamp'])): el
                for el
                in data
            }
        else:
            aws_data[report] = json.loads(r.get(report))

    monitoring_data = []

    for timestamp in sorted(aws_data["aws_compute_resource_usage"].keys(), reverse=True):
        dt_local = timestamp
        # dt_local = datetime.fromtimestamp(int(timestamp) / 1000).astimezone(ZoneInfo('Europe/Tallinn')).isoformat()

        try:
            aws_compute_resource_usage = aws_data["aws_compute_resource_usage"][timestamp]['Average']
        except:
            aws_compute_resource_usage = None

        try:
            aws_cpucredit_balance = aws_data["aws_cpucredit_balance"][timestamp][
                                        'Average'] / AWS_CPUCREDIT_BALANCE_MAX * 100
        except:
            aws_cpucredit_balance = None

        try:
            valgalinn_access_log_requests_total = aws_data["valgalinn_access_log_requests_total"][timestamp]['ip']
        except:
            valgalinn_access_log_requests_total = None

        try:
            valgalinn_access_log_requests_403 = aws_data["valgalinn_access_log_requests_403"][timestamp]['ip']
        except:
            valgalinn_access_log_requests_403 = None

        try:
            valgalinn_access_log_requests_bots = aws_data["valgalinn_access_log_requests_bots"][timestamp]['ip']
        except:
            valgalinn_access_log_requests_bots = None

        monitoring_data.append(
            [
                dt_local,
                aws_compute_resource_usage,
                aws_cpucredit_balance,
                valgalinn_access_log_requests_total,
                valgalinn_access_log_requests_403,
                valgalinn_access_log_requests_bots,
            ]
        )
    return monitoring_data

from pathlib import Path

def read_s3_bucket_file(
    s3_bucket_file: str
) -> str:
     # Create S3 client
    s3 = boto3.client("s3")
    # Store bucket name
    bucket_name = "valgalinn-logs"
    response = s3.get_object(
        Bucket=bucket_name, 
        Key=f"reports/valgalinn/{s3_bucket_file}.json"
    )
    # Read the object’s content as text
    content = response["Body"].read().decode("utf-8")
    return content


def load_cloudwatch(report: str) -> dict[int, float]:
    """CloudWatch-style list of {Timestamp (ms), Average, Unit} -> {epoch_seconds: Average}."""
    content = read_s3_bucket_file(report)
    raw = json.loads(content)

    out: dict[int, float] = {}
    for point in raw:
        ts = point.get("Timestamp")
        avg = point.get("Average")
        if ts is None or avg is None:
            continue
        ts = float(ts)
        # Timestamps are in milliseconds; normalise to whole seconds.
        epoch = int(round(ts / 1000.0)) if ts > 1e11 else int(round(ts))
        if report == "aws_cpucredit_balance":
            value = lambda x: x / AWS_CPUCREDIT_BALANCE_MAX * 100
        else:
            value = lambda x: x
        out[epoch] = float(value(avg))
    return out


def load_traffic(report: str) -> dict[int, tuple[int, int, int]]:
    """nginx report JSON -> {epoch_seconds: (total, http_403, bots)}."""
    content = read_s3_bucket_file(report)
    raw = json.loads(content)

    buckets = raw["per_5min"]["data"]
    out: dict[int, tuple[int, int, int]] = {}
    for b in buckets:
        epoch = b.get("epoch")
        if epoch is None:  # fall back to parsing the ISO timestamp
            epoch = int(datetime.fromisoformat(b["ts"]).timestamp())
        out[int(epoch)] = (
            int(b.get("total", 0)),
            int(b.get("http_403", 0)),
            int(b.get("bots", 0)),
        )
    return out

def join_metrics(
    usage_path: str,
    credit_path: str,
    traffic_path: str,
    iso_timestamps: bool = False,
) -> list[list]:
    usage = load_cloudwatch(usage_path)
    credits = load_cloudwatch(credit_path)
    traffic = load_traffic(traffic_path)

    common = sorted(usage.keys() & credits.keys() & traffic.keys())

    rows: list[list] = []
    for epoch in common:
        total, http_403, bots = traffic[epoch]
        ts = (
            datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
            if iso_timestamps
            else epoch
        )
        rows.append([ts, usage[epoch], credits[epoch], total, http_403, bots])
    return rows

def get_aws_log_data(
    request: HttpRequest = None
) -> list:
    """
    loe andmed json failidest ja tekita list:
    [
        [
            timestamp,
            aws_compute_resource_usage,
            aws_cpucredit_balance,
            valgalinn_access_log_requests_total,
            valgalinn_access_log_requests_403,
            valgalinn_access_log_requests_bots,
        ],
        [...]
    ]
    """
    rows = join_metrics(
        "aws_compute_resource_usage",
        "aws_cpucredit_balance",
        "latest-per_5min",
        iso_timestamps = False,
    )

    return rows


# --------------------------------------------------------------------------
# journalctl --list-boots
# --------------------------------------------------------------------------
ENV = {**os.environ, "LC_ALL": "C", "TZ": "UTC", "SYSTEMD_COLORS": "0"}
BOOT_TEXT_RE = re.compile(
    r"^\s*(?P<idx>-?\d+)\s+(?P<bid>[0-9a-f]{32})\s+"
    r"\w{3}\s+(?P<first>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+\S+"
    r"\s*[—–-]+\s*"
    r"(?:\w{3}\s+)?(?P<last>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"
)

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def run(cmd: list[str], timeout: int = 30) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, env=ENV, timeout=timeout)
        return p.returncode, p.stdout
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return 127, ""
    
def list_boots() -> list[dict]:
    """Return boots newest-last: [{index, boot_id, first, last}] with epoch seconds."""
    # systemd >= 250 can emit JSON directly
    rc, outp = run(["journalctl", "--list-boots", "-o", "json", "--utc", "--no-pager"])
    if rc == 0 and outp.strip().startswith("["):
        try:
            boots = []
            for b in json.loads(outp):
                boots.append({
                    "index": b.get("index"),
                    "boot_id": b.get("boot_id"),
                    "first": (b.get("first_entry") or 0) / 1e6 or None,
                    "last": (b.get("last_entry") or 0) / 1e6 or None,
                })
            return sorted(boots, key=lambda x: x["first"] or 0)
        except (ValueError, TypeError):
            pass

    # older systemd: parse the table
    rc, outp = run(["journalctl", "--list-boots", "--utc", "--no-pager"])
    boots = []
    if rc == 0:
        for line in outp.splitlines():
            m = BOOT_TEXT_RE.match(line)
            if not m:
                continue
            def p(s):
                return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=timezone.utc).timestamp()
            boots.append({"index": int(m.group("idx")), "boot_id": m.group("bid"),
                          "first": p(m.group("first")), "last": p(m.group("last"))})
    return sorted(boots, key=lambda x: x["first"] or 0)

def get_aws_restarts_data(
    request: HttpRequest = None,
    hours: int = 24
) -> list:
    # r = redis.Redis(host='localhost', port=6379, decode_responses=True)
    # report = 'restarts_from_journal'
    # data = json.loads(r.get(report))
    # data.sort(reverse=True)
    # return data
    # now = datetime.now(EST_TZ)
    # try:
    #     # --list-boots shows all boots; --no-pager prevents the UI hang
    #     cmd = ['journalctl', '--list-boots', '--no-pager']
    #     output = subprocess.check_output(cmd, text=True)
        
    #     lines = output.strip().split('\n')
    #     restarts = []
    #     for line in lines:        
    #         # Example line format:
    #         # 0 8c2b53... Mon 2023-10-23 14:05:00 UTC—Mon 2023-10-23 15:00:00 UTC
            
    #         # Regex to find the first timestamp in the line
    #         match = re.search(r'\w{3} (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \w+)', line)
            
    #         if match:
    #             dt_str = match.group(1)[:19]
    #             dt_aware = datetime.strptime(dt_str, '%Y-%m-%d %H:%M:%S').astimezone(tz=EST_TZ)
    #             if now - dt_aware < timedelta(hours=hours):
    #                 restarts.append(dt_aware.isoformat())
    #                 # restarts.append(dt.datetime.strptime(dt_str, '%Y-%m-%d %H:%M:%S').timestamp() * 1000)
    #     return restarts.sort(reverse=True)
    # except Exception as e:
    #     return [f'Last restart status: error {e}']
    reboots = list_boots() 
    return [
        el["first"]
        for el
        in reboots
    ]