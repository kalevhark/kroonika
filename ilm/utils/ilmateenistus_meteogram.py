
"""
Ilmateenistus (Riigi Ilmateenistus / Estonian Weather Service) meteogram client.

Endpoint used by ilmateenistus.ee location forecast page:
    https://www.ilmateenistus.ee/wp-content/themes/ilm2020/meteogram.php
        ?lang=et&coordinates=<lat>,<lon>
        (or ?lang=et&locationId=<id>)

The endpoint answers with the hourly ECMWF-based point forecast. Depending on
the parameters it may answer with JSON or with XML, so both are handled here and
normalised into one plain-JSON structure.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Iterable
import xml.etree.ElementTree as ET

import django
import requests

if __name__ == "__main__":
    BASE_DIR = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(BASE_DIR))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'kroonika.settings'
    django.setup()

# from django.conf import settings

from ilm.const import (
    ASUKOHAD, 
)

METEOGRAM_URL = "https://publicapi.envir.ee/v1/modelForecast/meteogram"
DEFAULT_HEADERS = {
    "User-Agent": "valgalinn-weather-collector/1.0 (+https://valgalinn.ee)",
    "Accept": "application/json, text/xml;q=0.9, */*;q=0.8",
    "Referer": "https://www.ilmateenistus.ee/ilm/prognoosid/tunniprognoos/",
}

class IlmateenistusError(RuntimeError):
    """Raised when the meteogram endpoint cannot be read or parsed."""


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def get_meteogram(
    lat: float | None = None,
    lon: float | None = None,
    *,
    location_id: int | str | None = None,
    lang: str = "et",
    timeout: float = 10.0,
    retries: int = 3,
    backoff: float = 1.5,
    session: requests.Session | None = None,
    raw: bool = False,
) -> dict[str, Any]:
    """Fetch the Ilmateenistus meteogram forecast and return it as JSON-ready dict.

    Parameters
    ----------
    lat, lon      : WGS84 coordinates (e.g. 57.7776, 26.0319 for Valga).
    location_id   : alternative to coordinates - Ilmateenistus internal location id.
    lang          : 'et' or 'en' (affects phenomenon texts).
    raw           : if True, return the parsed upstream payload untouched.

    Returns
    -------
    {
      "source": "ilmateenistus",
      "url": "...",
      "retrieved_at": "2026-12-26T10:00:00+00:00",
      "location": {"lat": 57.7776, "lon": 26.0319, "location_id": None, "name": ...},
      "forecast": [
          {"time": "2026-12-26T11:00:00+00:00",
           "temperature": 1.4,          # °C
           "precipitation": 0.2,        # mm (per hour/period)
           "wind_speed": 3.1,           # m/s
           "wind_gust": 6.0,            # m/s or None
           "wind_direction": 215.0,     # degrees or None
           "pressure": 1011.0,          # hPa or None
           "humidity": 92.0,            # %
           "phenomenon": "Vähene vihm",
           "phenomenon_class": "LightRain"},
          ...
      ]
    }
    """
    if location_id is None and (lat is None or lon is None):
        raise ValueError("Give either lat+lon or location_id")

    params: dict[str, Any] = {"lang": lang}
    if location_id is not None:
        params["locationId"] = location_id
    else:
        params["coordinates"] = f"{float(lat):.5f},{float(lon):.5f}"

    sess = session or requests.Session()
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = sess.get(METEOGRAM_URL, params=params,
                            headers=DEFAULT_HEADERS, timeout=timeout)
            resp.raise_for_status()
            payload = _parse_payload(resp)
            break
        except Exception as exc:                       # noqa: BLE001
            last_exc = exc
            if attempt == retries - 1:
                raise IlmateenistusError(
                    f"meteogram request failed after {retries} attempts: {exc}"
                ) from exc
            time.sleep(backoff ** attempt)
    else:                                              # pragma: no cover
        raise IlmateenistusError(str(last_exc))

    if raw:
        return payload

    return {
        "source": "ilmateenistus",
        "url": resp.url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "location": {
            "lat": float(lat) if lat is not None else None,
            "lon": float(lon) if lon is not None else None,
            "location_id": location_id,
            "name": _dig(payload, "forecast", "@attributes", "name")
                    or payload.get("location"),
        },
        "forecast": _normalise(payload),
    }


def forecast_at(meteogram: dict[str, Any], hours_ahead: int,
                base: datetime | None = None) -> dict[str, Any] | None:
    """Pick the forecast row closest to `base + hours_ahead` (default base = now UTC)."""
    base = base or datetime.now(timezone.utc)
    target = base + timedelta(hours=hours_ahead)
    rows = [r for r in meteogram.get("forecast", []) if r.get("time")]
    if not rows:
        return None
    return min(rows, key=lambda r: abs(datetime.fromisoformat(r["time"]) - target))


# --------------------------------------------------------------------------- #
# internals
# --------------------------------------------------------------------------- #
def _parse_payload(resp: requests.Response) -> dict[str, Any]:
    text = resp.text.strip()
    if text.startswith("{") or text.startswith("["):
        return json.loads(text)
    if text.startswith("<"):
        if text[:400].lstrip().lower().startswith(("<html", "<!doctype")):
            raise IlmateenistusError(f"HTML error page instead of forecast: {text[:120]!r}")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise IlmateenistusError(f"malformed XML payload: {exc}") from exc
        if root.tag.lower() == "html":
            raise IlmateenistusError("HTML error page instead of forecast")
        payload = {"forecast": _xml_to_dict(root)}
        if not _iter_times(payload):
            raise IlmateenistusError("XML payload contained no forecast rows")
        return payload
    raise IlmateenistusError(f"unexpected payload: {text[:120]!r}")


def _xml_to_dict(el: ET.Element) -> dict[str, Any]:
    """XML -> dict in the same '@attributes' shape the PHP endpoint uses for JSON."""
    node: dict[str, Any] = {}
    if el.attrib:
        node["@attributes"] = dict(el.attrib)
    for child in el:
        child_dict = _xml_to_dict(child)
        if child.tag in node:
            if not isinstance(node[child.tag], list):
                node[child.tag] = [node[child.tag]]
            node[child.tag].append(child_dict)
        else:
            node[child.tag] = child_dict
    if not node and (el.text or "").strip():
        return {"#text": el.text.strip()}
    if (el.text or "").strip():
        node["#text"] = el.text.strip()
    return node


def _attr(node: Any, *keys: str) -> Any:
    """Read the first present key from a node's @attributes (or the node itself)."""
    if not isinstance(node, dict):
        return node
    attrs = node.get("@attributes", node)
    for key in keys:
        if isinstance(attrs, dict) and attrs.get(key) not in (None, ""):
            return attrs[key]
    return None


def _num(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _dig(obj: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _iter_times(payload: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Find the hourly rows regardless of which wrapper the endpoint used."""
    for path in (("forecast", "tabular", "time"),
                 ("tabular", "time"),
                 ("forecast", "time"),
                 ("time",), ("data",), ("hourly",), ("timeseries",)):
        node = _dig(payload, *path)
        if isinstance(node, list):
            return node
        if isinstance(node, dict):
            return [node]
    return []


def _normalise(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in _iter_times(payload):
        if not isinstance(item, dict):
            continue
        ts = (_attr(item, "from", "time", "@from", "datetime")
              or item.get("from") or item.get("time"))
        rows.append({
            "time": _iso(ts),
            "time_to": _iso(_attr(item, "to")),
            "temperature": _num(_attr(item.get("temperature", item), "value", "celsius", "temperature")),
            "precipitation": _num(_attr(item.get("precipitation", item), "value", "mm", "precipitation")),
            "wind_speed": _num(_attr(item.get("windSpeed", item), "mps", "value", "windSpeed")),
            "wind_gust": _num(_attr(item.get("windGust", item.get("windSpeed", item)), "mps", "value", "windGust")),
            "wind_direction": _num(_attr(item.get("windDirection", item), "deg", "value", "windDirection")),
            "pressure": _num(_attr(item.get("pressure", item), "value", "hPa", "pressure")),
            "humidity": _num(_attr(item.get("humidity", item), "value", "percent", "humidity")),
            "phenomenon": _attr(item.get("phenomen", item.get("phenomenon", item)), "et", "en", "value", "phenomenon"),
            "phenomenon_class": _attr(item.get("phenomen", item.get("phenomenon", item)), "class", "nr"),
        })
    rows.sort(key=lambda r: r["time"] or "")
    return rows


def _iso(ts: Any) -> str | None:
    """Normalise timestamps to ISO-8601 UTC strings."""
    if ts in (None, ""):
        return None
    s = str(ts).strip().replace("Z", "+00:00")
    for parser in (
        lambda v: datetime.fromisoformat(v),
        lambda v: datetime.strptime(v, "%Y-%m-%d %H:%M:%S"),
        lambda v: datetime.strptime(v, "%Y-%m-%dT%H:%M:%S"),
        lambda v: datetime.fromtimestamp(int(v), tz=timezone.utc),
    ):
        try:
            dt = parser(s)
        except (ValueError, TypeError, OverflowError):
            continue
        if dt.tzinfo is None:                      # endpoint returns local Estonian time
            dt = dt.replace(tzinfo=timezone(timedelta(hours=2)))
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    return str(ts)


if __name__ == "__main__":
    asukoht = ASUKOHAD["valgalinn"]
    lat = asukoht["lat"]
    lon = asukoht["lon"]
    data = get_meteogram(lat, lon)
    print(json.dumps(data, ensure_ascii=False, indent=2)[:2000])
    for h in (6, 12, 24):
        print(h, "h ->", forecast_at(data, h))
