
"""
Ilmateenistus (Estonian Weather Service / Keskkonnaagentuur) **observations** client.

Official open-data endpoint:
    https://www.ilmateenistus.ee/ilma_andmed/xml/observations.php

IMPORTANT - the documented feed is LIVE ONLY. A bare call returns the latest
measurement round for all stations; there is no documented date/hour query
parameter. Data refresh is hourly or every 10 minutes depending on parameter.

"Give me 2026-12-20 14:00" is therefore resolved here in this order:

  1. ``archive_loader`` - your own snapshot store (e.g. the valgalinn-logs S3
     bucket). THIS IS THE ONLY RELIABLE SOURCE FOR HISTORY.
  2. live endpoint, if the requested hour is the current round;
  3. ``?filename=observations-<unixts>.xml`` - an UNDOCUMENTED, UNVERIFIED
     snapshot pattern. Treat it as best-effort: it may 404 or be ignored by the
     server, in which case ObservationsNotAvailable is raised. Do not build the
     scoring pipeline on this step alone.

Attribution: when using the data you must credit Keskkonnaagentuur and link to
ilmateenistus.ee.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date as date_cls, datetime, timedelta, timezone
from typing import Any, Callable, Iterable

import requests

import django
import requests

if __name__ == "__main__":
    BASE_DIR = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(BASE_DIR))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'kroonika.settings'
    django.setup()

OBSERVATIONS_URL = "https://www.ilmateenistus.ee/ilma_andmed/xml/observations.php"
EET = timezone(timedelta(hours=2))          # Estonian standard time (winter)
UTC = timezone.utc

DEFAULT_HEADERS = {
    "User-Agent": "valgalinn-weather-collector/1.0 (+https://valgalinn.ee)",
    "Accept": "text/xml, application/xml;q=0.9, */*;q=0.8",
}

# station fields -> (output name, caster)
_FIELDS: dict[str, tuple[str, type | None]] = {
    "name":                ("name", None),
    "wmocode":             ("wmocode", None),
    "longitude":           ("lon", float),
    "latitude":            ("lat", float),
    "phenomenon":          ("phenomenon", None),
    "visibility":          ("visibility", float),          # km
    "precipitations":      ("precipitation", float),       # mm (last hour)
    "airpressure":         ("pressure", float),            # hPa
    "relativehumidity":    ("humidity", float),            # %
    "airtemperature":      ("temperature", float),         # °C
    "winddirection":       ("wind_direction", float),      # deg
    "windspeed":           ("wind_speed", float),          # m/s
    "windspeedmax":        ("wind_gust", float),           # m/s
    "waterlevel":          ("water_level", float),         # cm
    "waterlevel_eh2000":   ("water_level_eh2000", float),
    "watertemperature":    ("water_temperature", float),
    "uvindex":             ("uv_index", float),
}


class IlmateenistusError(RuntimeError):
    """Raised when observations cannot be fetched or parsed."""


class ObservationsNotAvailable(IlmateenistusError):
    """Raised when no observation round exists for the requested date/hour."""


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def get_observations(
    # date: str | date_cls | datetime,
    # hour: int | None = None,
    *,
    station: str | Iterable[str] | None = None,
    tz: timezone = EET,
    tolerance_minutes: int = 35,
    # archive_loader: Callable[[datetime], str | bytes | None] | None = None,
    allow_live: bool = True,
    timeout: float = 10.0,
    retries: int = 3,
    backoff: float = 1.5,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Return live observations as a JSON-ready dict.

    Parameters
    ----------
    station           : name or list of names to keep (case-insensitive);
                        None = all stations.
    tz                : timezone the date/hour are given in (default Estonian local).
    tolerance_minutes : how far the returned round may sit from the requested
                        hour before it is rejected.
    allow_live        : permit the live endpoint when the request is "now".

    Returns
    -------
    {
      "source": "ilmateenistus",
      "endpoint": "live" | "snapshot" | "archive",
      "observed_at": "2026-12-20T12:00:00+00:00",
      "retrieved_at": "2026-12-26T10:00:00+00:00",
      "station_count": 1,
      "stations": [{"name": "Valga", "wmocode": "26249", "lat": .., "lon": ..,
                    "temperature": -1.4, "precipitation": 0.0, "wind_speed": 3.1,
                    "wind_gust": 6.0, "wind_direction": 215.0, "pressure": 1011.0,
                    "humidity": 92.0, "phenomenon": "Light snowfall", ...}]
    }

    Raises
    ------
    IlmateenistusError       : network or payload failure.
    """
    # target = _target_utc(date, hour, tz)
    sess = session or requests.Session()
    now = datetime.now(UTC)

    attempts: list[tuple[str, Callable[[], str | bytes | None]]] = []

    attempts.append(("live", lambda: _http_get(sess, {}, timeout, retries, backoff)))
    
    errors: list[str] = []
    
    for endpoint, loader in attempts:
        try:
            payload = loader()
        except IlmateenistusError as exc:
            errors.append(f"{endpoint}: {exc}")
            continue
        if not payload:
            errors.append(f"{endpoint}: empty")
            continue

        observed_at, stations = _parse_observations(payload)
    
        stations = _filter_stations(stations, station)
        return {
            "source": "ilmateenistus",
            "endpoint": endpoint,
            "observed_at": observed_at.isoformat(timespec="seconds") if observed_at else None,
            "retrieved_at": now.isoformat(timespec="seconds"),
            "station_count": len(stations),
            "stations": stations,
        }


def get_station(
    station: str = "Valga",
    **kwargs: Any,
) -> dict[str, Any] | None:
    """Convenience wrapper: observations for one station, or None if absent."""
    data = get_observations(
        station=station, 
        **kwargs
    )
    return data["stations"][0] if data["stations"] else None


def to_json(data: dict[str, Any], *, indent: int | None = 2) -> str:
    """Serialise the result (UTF-8 safe, keeps Estonian characters readable)."""
    return json.dumps(data, ensure_ascii=False, indent=indent)


# --------------------------------------------------------------------------- #
# internals
# --------------------------------------------------------------------------- #


def _http_get(session: requests.Session, params: dict[str, Any], timeout: float,
              retries: int, backoff: float, *, soft: bool = False) -> str | None:
    last: Exception | None = None
    for attempt in range(max(1, retries)):
        try:
            resp = session.get(OBSERVATIONS_URL, params=params,
                               headers=DEFAULT_HEADERS, timeout=timeout)
            if soft and resp.status_code == 404:
                return None
            resp.raise_for_status()
            text = resp.text.strip()
            if not text:
                raise IlmateenistusError("empty body")
            return text
        except Exception as exc:                        # noqa: BLE001
            last = exc
            if attempt < max(1, retries) - 1:
                time.sleep(backoff ** attempt)
    if soft:
        return None
    raise IlmateenistusError(f"request failed after {retries} attempts: {last}")


def _parse_observations(payload: str | bytes) -> tuple[datetime | None, list[dict[str, Any]]]:
    text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
    text = text.strip()
    if text[:400].lstrip().lower().startswith(("<html", "<!doctype")):
        raise IlmateenistusError("HTML error page instead of observations")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise IlmateenistusError(f"malformed XML: {exc}") from exc
    if root.tag.lower() == "html":
        raise IlmateenistusError("HTML error page instead of observations")

    observed_at = None
    ts = root.attrib.get("timestamp")
    if ts:
        try:
            observed_at = datetime.fromtimestamp(int(ts), tz=UTC)
        except (ValueError, OverflowError, OSError):
            observed_at = None

    stations = [_station_row(node) for node in root.findall("station")]
    if not stations:
        raise IlmateenistusError("XML contained no <station> rows")
    return observed_at, stations


def _station_row(node: ET.Element) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for tag, (key, caster) in _FIELDS.items():
        child = node.find(tag)
        raw = (child.text or "").strip() if child is not None and child.text else None
        if raw in (None, "", "-"):
            row[key] = None
        elif caster is float:
            try:
                row[key] = float(raw.replace(",", "."))   # 0.0 must survive, not become None
            except ValueError:
                row[key] = None
        else:
            row[key] = raw
    return row


def _filter_stations(stations: list[dict[str, Any]],
                     wanted: str | Iterable[str] | None) -> list[dict[str, Any]]:
    if wanted is None:
        return stations
    names = {wanted.casefold()} if isinstance(wanted, str) else {
        str(n).casefold() for n in wanted
    }
    return [s for s in stations
            if (s.get("name") or "").casefold() in names
            or str(s.get("wmocode") or "") in names]


if __name__ == "__main__":
    print(
        to_json(
            get_observations(
                station="Valga"
            )
        )
    )
