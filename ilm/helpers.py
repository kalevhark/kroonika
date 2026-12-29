from datetime import datetime, timedelta, timezone
import time
from typing import Any, Iterable

from ephem import Observer, Sun
import requests


#
# session template
#
def get_payload_from_url(
    url: str,
    params: dict,
    headers: dict,
    timeout: float = 10.0,
    retries: int = 3,
    backoff: float = 1.5,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    sess = session or requests.Session()
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = sess.get(
                url, 
                params=params,
                headers=headers, 
                timeout=timeout
            )
            resp.raise_for_status()
            # payload = _parse_payload(resp)
            return resp
        except Exception as exc:                       # noqa: BLE001
            last_exc = exc
            if attempt == retries - 1:
                raise RuntimeError(
                    f"meteogram request failed after {retries} attempts: {resp}"
                ) from exc
            time.sleep(backoff ** attempt)
    else:                                              # pragma: no cover
        raise RuntimeError(str(last_exc))

#
# ephem helpers
#
def _get_observer(
    time: datetime # tz utc
) -> Observer:
    LON, LAT, ELEV = '26:3:30.23', '57:46:13.08', 75 # TODO: get from const or param
    HORIZON = '-6' # Civil twilight uses the value –6 degrees.
    # date_utc = date_loc.astimezone(utc)
    observer = Observer()
    observer.lon = LON
    observer.lat = LAT
    observer.elevation = ELEV
    observer.horizon = HORIZON
    observer.date = time
    return observer

def get_dayornight(
    time, # tz utc
    observer=None
) -> str:
    """tagastab tuple, kujul ('D|N', date_utc), D-day, N-night, date_utc-järgmise päikesetõusu kuupäev"""
    if not observer:
        observer = _get_observer(time)
    s = Sun()
    s.compute(observer)
    alt, next_rizing = s.alt, observer.next_rising(s)
    daytime = 'day' if alt > 0 else 'night'
    # print(daytime, next_rizing)
    return daytime

#
# forecast helpers
#
def get_precipitation_color(
    precipitation: float
) -> str:
    """for intensivity color schema"""
    if type(precipitation) in (int, float):
        if precipitation > 2:
            return 'heavy'
        elif precipitation > 1:
            return 'moderate'
        elif precipitation > 0:
            return 'light'
    return 'none'

def get_forecast_at(
    meteogram: dict[str, Any], 
    hours_ahead: int,
    base: datetime | None = None
) -> dict[str, Any] | None:
    """Pick the forecast row closest to `base + hours_ahead` (default base = now UTC)."""
    base = base or datetime.now(timezone.utc)
    target = base + timedelta(hours=hours_ahead)
    rows = [r for r in meteogram.get("forecast", []) if r.get("time")]
    if not rows:
        return None
    return min(rows, key=lambda r: abs(datetime.fromisoformat(r["time"]) - target))

#
# internals for formatting
#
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
    for path in (
        ("forecast", "tabular", "time"),
        ("properties", "timeseries"),
    ):
        node = _dig(payload, *path)
        if isinstance(node, list):
            return node
        if isinstance(node, dict):
            return [node]
    return []
