
"""
Keskkonnaagentuur public API - hourly observation data.

    GET https://publicapi.envir.ee/v1/combinedWeatherData/observationDataHourly

Unlike the legacy ilmateenistus.ee observations.php feed (live round only), this
endpoint serves *hourly* observation data and is therefore the right source for
"what was measured on <date> at <hour>".

CAVEAT - the exact query-parameter names and response field names of this
endpoint could NOT be verified against published documentation. Everything below
is written defensively:

  * ``param_style`` picks the query-parameter spelling; ``PARAM_STYLES`` holds the
    candidates and ``probe_param_styles()`` finds the one the server accepts.
  * the response normaliser accepts list / {"data": [...]} / {"content": [...]}
    envelopes and maps field names through ``FIELD_ALIASES``.
  * ``raw=True`` returns the untouched upstream payload.

Run ``probe_param_styles()`` once against the live server, then pin the winning
style in your Lambda config instead of probing on every invocation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
from datetime import date as date_cls, datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

import requests
import django
import requests

if __name__ == "__main__":
    BASE_DIR = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(BASE_DIR))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'kroonika.settings'
    django.setup()

API_URL = "https://publicapi.envir.ee/v1/combinedWeatherData/observationDataHourly"

UTC = timezone.utc
try:                                              # DST-correct where available
    from zoneinfo import ZoneInfo
    EE = ZoneInfo("Europe/Tallinn")
except Exception:                                 # pragma: no cover
    EE = timezone(timedelta(hours=2))

DEFAULT_HEADERS = {
    "User-Agent": "valgalinn-weather-collector/1.0 (+https://valgalinn.ee)",
    "Accept": "application/json",
}

# candidate query-parameter spellings: style -> (from_key, to_key, station_key)
PARAM_STYLES: dict[str, tuple[str, str, str]] = {
    "from_to":        ("from", "to", "station"),
    "start_end":      ("start", "end", "station"),
    "startDate":      ("startDate", "endDate", "stationCode"),
    "dateFrom":       ("dateFrom", "dateTo", "stationName"),
    "startDateTime":  ("startDateTime", "endDateTime", "station"),
}

# upstream field name (lowercased, non-alnum stripped) -> our name
FIELD_ALIASES: dict[str, str] = {
    # timestamp
    # "hour": "time", "dt": "time",
    # station identity
    # "Jaam": "station", "station": "station",
    # measurements
    "tains": "airtemperature",
    "ta1hx": "airtemperature_max",
    "ta1hm": "airtemperature_min",
    "ccins": "cloudiness",
    "pr1hs": "precipitations",
    "ws10ma": "windspeed",
    "ws1hx": "windspeedmax",
    "wd10ma": "winddirection", 
    "wd": "wind_direction",
    "qffins": "airpressure", 
    "qffmuutus": "airpressure_delta", 
    "rhins": "relativehumidity",
    "pw15maEst": "phenomenon", 
    "pwm15maEst": "phenomenon_observer",
    "vis1ma": "visibility",
    # "snowcover": "snow_cover", 
    # "uvindex": "uv_index",
}

MEASUREMENT_KEYS = (
    "airtemperature", 
    "airtemperature_min",
    "airtemperature_max",
    "precipitations", 
    "windspeed",
    "windspeedmax", 
    "winddirection", 
    "airpressure", 
    "airpressure_delta",
    "relativehumidity", 
    "visibility",
)


class EnvirApiError(RuntimeError):
    """Network or payload failure."""


class ObservationsNotAvailable(EnvirApiError):
    """No observation row for the requested date/hour."""


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def get_hourly_observations(
    date: str | date_cls | datetime,
    hour: int | None = None,
    *,
    station: str | Iterable[str] | None = None,
    # tz: Any = EE,
    # param_style: str = "from_to",
    # extra_params: dict[str, Any] | None = None,
    # raw: bool = False,
    timeout: float = 15.0,
    retries: int = 3,
    backoff: float = 1.5,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Fetch hourly observations for ``date`` ``hour`` and return a JSON-ready dict.

    Parameters
    ----------
    date         : 'YYYY-MM-DD', ``date`` or ``datetime``.
    hour         : 0-23 in ``tz``; None with a plain date = whole day.
    station      : station name/code to keep (case-insensitive), or list; None = all.
    
    Returns
    -------
    {
      "source": "ilmateenistus",
      "url": "publicapi.envir.ee/combinedWeatherData/observationDataHourly",
      "time": "...",
      "requested": {"date": "2026-12-20", "hour": 14,},
      "retrieved_at": "...",
      "observations": [{"time": "2026-12-20T12:00:00+00:00", "station": "Valga",
                        "temperature": -1.4, "precipitation": 0.0, ...}]
    }
    """
    start, _ = _window(
        date, 
        hour, 
        # tz
    )

    params: dict[str, Any] = {
        'date': date,
        'hour': hour,
    }

    response = _http_json(
        session or requests.Session(), 
        params,
        timeout, 
        retries, 
        backoff
    )
    
    payload = response['entries']['entry']
    rows = _filter_stations(payload, station)
    rows = _normalise(rows)

    if not rows:
        raise ObservationsNotAvailable(
            f"no observations for {start.isoformat()}"
            + (f" for station {station!r}" if station else "")
        )

    return {
        "source": "ilmateenistus",
        "url": API_URL,
        "time": start.isoformat(),
        "requested": {
            "date": start.date().isoformat(),
            "hour": start.hour if hour is not None else None,
        },
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        # "row_count": len(rows),
        "observations": rows,
    }


def get_station_hour(date: str | date_cls | datetime, hour: int,
                     station: str = "Valga", **kwargs: Any) -> dict[str, Any] | None:
    """One station, one hour -> single row (or None)."""
    try:
        data = get_hourly_observations(date, hour, station=station, **kwargs)
    except ObservationsNotAvailable:
        return None
    return data["observations"][0] if data["observations"] else None


# def probe_param_styles(date: str | date_cls | datetime, hour: int = 12,
#                        styles: Sequence[str] | None = None,
#                        **kwargs: Any) -> dict[str, str]:
#     """Try every parameter spelling once; report which returned usable rows.

#     Run this manually against the live API, then pin the winner in config.
#     """
#     report: dict[str, str] = {}
#     for name in (styles or list(PARAM_STYLES)):
#         try:
#             data = get_hourly_observations(date, hour, param_style=name, **kwargs)
#             report[name] = f"ok ({data['row_count']} rows)"
#         except Exception as exc:                        # noqa: BLE001
#             report[name] = f"{type(exc).__name__}: {exc}"
#     return report


def to_json(data: Any, *, indent: int | None = 2) -> str:
    return json.dumps(data, ensure_ascii=False, indent=indent)


# --------------------------------------------------------------------------- #
# internals
# --------------------------------------------------------------------------- #
# def _style(name: str) -> tuple[str, str, str]:
#     try:
#         return PARAM_STYLES[name]
#     except KeyError:
#         raise ValueError(
#             f"unknown param_style {name!r}; known: {', '.join(PARAM_STYLES)}"
#         ) from None


def _window(
    date: str | date_cls | datetime, 
    hour: int | None,
    # tz: Any
) -> tuple[datetime, datetime]:
    """Half-open [start, end) window in UTC for the requested date/hour."""
    if isinstance(date, datetime):
        utc = date # if date.tzinfo else date.replace(tzinfo=tz)
        if hour is not None:
            utc = utc.replace(hour=int(hour))
        utc = utc.replace(minute=0, second=0, microsecond=0)
        return utc.astimezone(UTC), (utc + timedelta(hours=1)).astimezone(UTC)

    if isinstance(date, str):
        try:
            day = date_cls.fromisoformat(date.strip())
        except ValueError as exc:
            raise ValueError(f"bad date {date!r}, expected YYYY-MM-DD") from exc
    elif isinstance(date, date_cls):
        day = date
    else:
        raise TypeError(f"unsupported date type: {type(date).__name__}")

    if hour is None:                                   # whole day
        start = datetime(
            day.year, 
            day.month, 
            day.day, 
            # tzinfo=tz
        )
        return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)

    if not 0 <= int(hour) <= 23:
        raise ValueError(f"hour must be 0-23, got {hour}")
    start = datetime(
        day.year, 
        day.month, 
        day.day, 
        int(hour), 
        # tzinfo=tz
    )
    return start.astimezone(UTC), (start + timedelta(hours=1)).astimezone(UTC)


def _fmt(dt: datetime, key: str) -> str:
    """Date-only params get a date; datetime params get ISO-8601."""
    return dt.date().isoformat() if key.lower().endswith("date") else \
        dt.isoformat(timespec="seconds")


def _http_json(
    session: requests.Session, 
    params: dict[str, Any], 
    timeout: float,
    retries: int, 
    backoff: float
) -> Any:
    last: Exception | None = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            resp = session.get(API_URL, params=params,
                               headers=DEFAULT_HEADERS, timeout=timeout)
            resp.raise_for_status()
            text = (resp.text or "").strip()
            if not text:
                raise EnvirApiError("empty response body")
            try:
                return json.loads(text)
            except ValueError as exc:
                raise EnvirApiError(f"non-JSON response: {text[:120]!r}") from exc
        except Exception as exc:                        # noqa: BLE001
            last = exc
            if attempt < attempts - 1:
                time.sleep(backoff ** attempt)
    raise EnvirApiError(f"request failed after {attempts} attempts: {last}")


# def _records(payload: Any) -> list[dict[str, Any]]:
#     """Dig the row list out of whatever envelope the API used."""
#     if isinstance(payload, list):
#         return [r for r in payload if isinstance(r, dict)]
#     if isinstance(payload, dict):
#         for key in ("data", "entry"):
#             node = payload.get(key)
#             if isinstance(node, list):
#                 return [r for r in node if isinstance(r, dict)]
#             if isinstance(node, dict):
#                 return [node]
#         if any(_canon(k) in FIELD_ALIASES for k in payload):
#             return [payload]
#     return []


def _canon(key: str) -> str:
    return "".join(ch for ch in str(key).lower() if ch.isalnum())


def _normalise(payload: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in payload:
        flat = _flatten(record)
        row: dict[str, Any] = {}
        extra: dict[str, Any] = {}
        for key, value in flat.items():
            target = FIELD_ALIASES.get(_canon(key))
            if target is None:
                extra[key] = value
            elif row.get(target) in (None, ""):
                row[target] = value
        print(row)
        for key in MEASUREMENT_KEYS:
            if key in row:
                row[key] = _num(row[key])
        if extra:
            row["_extra"] = extra
        rows.append(row)
    return rows


def _flatten(record: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """One level of nesting (e.g. {"station": {"name": ...}}) folded into keys."""
    flat: dict[str, Any] = {}
    for key, value in record.items():
        if isinstance(value, dict):
            for sub, subval in value.items():
                if not isinstance(subval, (dict, list)):
                    flat.setdefault(f"{key}{sub.capitalize()}", subval)
                    flat.setdefault(sub, subval)
        elif not isinstance(value, list):
            flat[f"{prefix}{key}"] = value
    return flat


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip().replace(",", "."))   # 0.0 must survive
    except (TypeError, ValueError):
        return None


def _iso(ts: Any) -> str | None:
    if ts in (None, ""):
        return None
    if isinstance(ts, (int, float)) or (isinstance(ts, str) and ts.isdigit()):
        value = int(ts)
        if value > 10_000_000_000:                      # milliseconds
            value //= 1000
        try:
            return datetime.fromtimestamp(value, tz=UTC).isoformat(timespec="seconds")
        except (ValueError, OverflowError, OSError):
            return str(ts)
    text = str(ts).strip().replace("Z", "+00:00")
    for parse in (
        datetime.fromisoformat,
        lambda v: datetime.strptime(v, "%Y-%m-%d %H:%M:%S"),
        lambda v: datetime.strptime(v, "%Y-%m-%d %H:%M"),
        lambda v: datetime.strptime(v, "%d.%m.%Y %H:%M"),
        lambda v: datetime.strptime(v, "%Y-%m-%d"),
    ):
        try:
            dt = parse(text)
        except (ValueError, TypeError):
            continue
        # if dt.tzinfo is None:                           # API returns Estonian local time
        #     dt = dt.replace(tzinfo=EE)
        return dt.astimezone(UTC).isoformat(timespec="seconds")
    return str(ts)


def _in_window(row: dict[str, Any], start: datetime, end: datetime) -> bool:
    """Keep rows inside [start, end); rows without a parseable time are kept."""
    ts = row.get("time")
    if not ts:
        return True
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return start <= dt < end


def _filter_stations(rows: list[dict[str, Any]],
                     wanted: str | Iterable[str] | None) -> list[dict[str, Any]]:
    if wanted is None:
        return rows
    names = {wanted.casefold()} if isinstance(wanted, str) else {
        str(n).casefold() for n in wanted
    }
    return [
        r for r in rows
        if (r.get("Jaam") or "").casefold() in names
    ]


if __name__ == "__main__":
    print(to_json(get_hourly_observations("2026-12-20", 12, station="Valga")))
