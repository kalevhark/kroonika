# valgalinn nginx log analytics

Two parts:

1. **Log shipper** (systemd timer on the web server) — pushes `valgalinn.access.log` to S3 **every 10 minutes**.
2. **Lambda** (hourly) — reads the logs from S3, analyses the **last 24 h**, writes **HTML + JSON** reports back to S3.

```
nginx host                         AWS
----------                         ---
valgalinn.access.log
   | systemd timer, every 10 min
   v
s3://valgalinn-logs/nginx/*.gz --> Lambda (hourly) --> s3://valgalinn-logs/reports/valgalinn/
                                                         latest.html / latest.json
                                                         latest-per_5min.json
```

## Files

| File | Purpose |
|---|---|
| `lambda_function.py` | Lambda handler + parser + analytics + HTML renderer (stdlib + boto3 only) |
| `template.yaml` | AWS SAM template: function, hourly schedule, IAM, log group, error alarm |
| `valgalinn-log-to-s3.sh` | Log shipper script (incremental, logrotate-safe) |
| `valgalinn-log-to-s3.service` | systemd oneshot unit (hardened, unprivileged) |
| `valgalinn-log-to-s3.timer` | systemd timer — every 10 minutes |
| `valgalinn-log-to-s3.env` | `/etc/default/...` configuration |
| `install-logship.sh` | Installs user, script, units; enables the timer |
| `iam-logship-policy.json` | Minimal IAM policy for the instance role |

---

# Part 1 — Log shipper (systemd, every 10 min)

## Install

```bash
sudo ./install-logship.sh
sudo nano /etc/default/valgalinn-log-to-s3     # bucket, prefix, region
sudo systemctl start valgalinn-log-to-s3.service   # one-shot test
journalctl -u valgalinn-log-to-s3.service -n 30 --no-pager
systemctl list-timers valgalinn-log-to-s3.timer
```

Attach `iam-logship-policy.json` to the EC2 instance role (preferred) — avoid static keys.

## Timer

```ini
OnCalendar=*:0/10        # :00 :10 :20 :30 :40 :50
OnBootSec=2min           # no gap after a reboot
RandomizedDelaySec=45    # jitter, avoids API thundering herd
Persistent=true          # catch up once if the host was off
```

## How the shipper works

`MODE=incremental` (default) uploads **only the bytes appended since the last run**, gzipped:

```
nginx/valgalinn.access.log-20261223T094329Z.gz
nginx/valgalinn.access.log-20261223T094330Z.gz
nginx/valgalinn.access.log-20261223T094332Z-rotated.gz
```

* State (`byte offset` + `inode`) lives in `/var/lib/valgalinn-log-to-s3/offset`.
* **Logrotate safe** — if the inode changes or the file shrinks, the unflushed tail of
  `*.log.1` is uploaded first (suffix `-rotated`), then the offset resets to 0.
  Verified: 210 lines written across a rotation → exactly 210 lines in S3, no gaps, no duplicates.
* `flock` guard — a slow run can never overlap the next timer tick.
* `tail -c +N | gzip` is streamed, so RAM use is flat regardless of log size.
* ~10 % of the raw size on the wire thanks to gzip; typically a few hundred KB per run.

`MODE=full` uploads the whole file as `valgalinn.access.log.gz` each run — simpler, but
re-uploads everything 144×/day. Use only for small logs.

The Lambda matches any key starting with `LOG_BASENAME`, so both layouts work unchanged.

## Retention

The shipper never deletes. Add an S3 lifecycle rule for `nginx/`, e.g. expire after 30 days:

```bash
aws s3api put-bucket-lifecycle-configuration --bucket valgalinn-logs \
  --lifecycle-configuration '{"Rules":[{"ID":"nginx-logs-30d","Status":"Enabled",
    "Filter":{"Prefix":"nginx/"},"Expiration":{"Days":30}}]}'
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `cannot read ...access.log` | `chgrp -R adm /var/log/nginx && chmod 0750 /var/log/nginx` |
| `aws CLI not found` | set `AWS_BIN` in `/etc/default/valgalinn-log-to-s3` |
| `AccessDenied` | instance role missing `s3:PutObject` on `nginx/*` |
| Nothing uploaded | no new bytes since last run — normal on an idle site |
| Want a clean restart | `sudo rm /var/lib/valgalinn-log-to-s3/offset` (re-uploads whole file once) |

---

# Part 2 — Lambda (hourly analytics)

## Deploy (SAM)

```bash
sam build
sam deploy --guided \
  --parameter-overrides SrcBucket=valgalinn-logs SrcPrefix=nginx/ \
                        DstBucket=valgalinn-logs DstPrefix=reports/valgalinn/ \
                        BucketMinutes=5
```

## Environment variables

| Var | Default | Meaning |
|---|---|---|
| `SRC_BUCKET` | valgalinn-logs | bucket with nginx logs |
| `SRC_PREFIX` | nginx/ | key prefix |
| `LOG_BASENAME` | valgalinn.access.log | matches `*.log`, `*.log.1`, `*.log-*.gz` chunks |
| `DST_BUCKET` / `DST_PREFIX` | = src / reports/valgalinn/ | report destination |
| `WINDOW_HOURS` | 24 | analysis window |
| `BUCKET_MINUTES` | 5 | fine-grained resolution (288 buckets over 24 h) |
| `TOP_N` | 20 | rows per top-list |
| `MAX_OBJECT_AGE_HOURS` | 30 | skip objects not modified recently |
| `SITE_NAME` | valgalinn.ee | title in report |

## Output keys

```
s3://DST/PREFIX/latest.html                       # full report, newest
s3://DST/PREFIX/latest.json
s3://DST/PREFIX/latest-per_5min.json              # slim: only the 5-minute series
s3://DST/PREFIX/history/YYYY/MM/DD/HH/report.html
s3://DST/PREFIX/history/YYYY/MM/DD/HH/report.json
s3://DST/PREFIX/history/YYYY/MM/DD/HH/per_5min.json
```

## 5-minute series (JSON)

288 buckets over the last 24 h, bucket-start timestamps in UTC, two representations:

```jsonc
"per_5min": {
  "interval_minutes": 5, "interval_seconds": 300, "buckets": 288,
  "axis_start": "2026-12-22T13:00:00+00:00",
  "axis_end":   "2026-12-23T13:00:00+00:00",
  "timezone": "UTC",
  "peak": { "ts": "...", "total": 480, "http_403": 234, "bots": 469 },

  "data": [                              // one object per bucket
    { "ts": "2026-12-23T00:10:00+00:00", "epoch": 1797984600,
      "total": 9, "http_403": 2, "bots": 3, "rps": 0.03 }
  ],

  "series": {                            // parallel arrays, chart-friendly
    "ts": ["..."], "total": [...], "http_403": [...], "bots": [...]
  }
}
```

Guarantees: `sum(series.total) == summary.total_requests`,
`sum(series.http_403) == summary.requests_403`,
`sum(series.bots) == summary.bot_requests`.
Empty buckets are present with zeros, so the array always has exactly
`24*60/BUCKET_MINUTES` elements — safe to plot directly.

```bash
# busiest 5-minute windows
jq -r '.per_5min.data | sort_by(-.total)[:10][] | "\(.ts)  \(.total)  403=\(.http_403)"' latest.json

# 5-min windows where 403 exceeded 100 (possible attack / WAF trigger)
jq -r '.per_5min.data[] | select(.http_403 > 100) | "\(.ts) \(.http_403)"' latest.json
```

## JSON schema (top level)

`meta`, `summary`, `per_5min`, `hourly[]`, `status_distribution[]`,
`top.{ip_all,ip_200,ip_403,ip_429,ip_5xx,subnet_24,subnet_24_403,subnet_16,subnet_16_403,bot_ip,bot_agent,url,url_403,user_agent,method}`

## Notes

* Times are normalised to **UTC**; the window is `[now-24h, now)` aligned to full hours.
* `X-Forwarded-For` is used as the client IP when present (Cloudflare / ALB in front).
* Gzip logs are streamed, never fully buffered — memory stays flat on multi-GB files.
* Bucket index uses integer epoch arithmetic, so DST changes cannot shift or duplicate buckets.
* The shipper runs every 10 min but the Lambda runs hourly — reports are at most 1 h behind.
  Lower the EventBridge schedule to `rate(10 minutes)` if you want near-real-time.
* For >5 GB/hour consider S3 Select / Athena instead, or shard by invoking per object.
