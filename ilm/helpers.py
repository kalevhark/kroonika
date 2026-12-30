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
            resp = requests.get(
                url, 
                params=params,
                headers=headers, 
                timeout=timeout
            )
            # resp.raise_for_status()
            print(resp)
            # payload = _parse_payload(resp)
            return resp
        except Exception as exc:                       # noqa: BLE001
            last_exc = exc
            if attempt == retries - 1:
                raise RuntimeError(
                    f"meteogram request failed after {retries} attempts: {exc}"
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
    time: datetime, # tz utc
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

def ilman2htus_yrnosymboliks(
    phenomenon: str, 
    time: datetime, # tz utc
) -> str:
    """
    Tagastab symboli väärtuse vastavalt tabelile:
    https://cdn.jsdelivr.net/gh/YR/weather-symbols@7.0.0/dist/svg/
    prognoosi sümbolile lisatakse vastavalt päeva- või ööajale 'd' või 'n'
    """
    if phenomenon == None:
        # return None
        phenomenon = 'nähtusteta'
    phenomenon = phenomenon.lower()
    phenomenons = {
        'clear': '01',
        'selge': '01',
        'nähtusteta': '01',
        'few clouds': '02',
        'vähene pilvisus': '02',
        'variable clouds': '03',
        'poolpilves': '03',
        'cloudy with clear spells': '03',
        'peamiselt pilves': '03',
        'cloudy': '04',
        'pilves': '04',
        'light snow shower': '44',
        'nõrk hooglumi': '44',
        'moderate snow shower': '08',
        'mõõdukas hooglumi': '08',
        'heavy snow shower': '45',
        'tugev hooglumi': '08',
        'light shower': '46',
        'nõrk hoogvihm': '46',
        'moderate shower': '09',
        'mõõdukas hoogvihm': '09',
        'heavy shower': '10',
        'tugev hoogvihm': '10',
        'uduvihm': '46',
        'light rain': '46',
        'nõrk vihm': '46',
        'moderate rain': '09',
        'mõõdukas vihm': '09',
        'vihm': '09',
        'heavy rain': '10',
        'tugev vihm': '10',
        'glaze': '15',
        'jäide': '15',
        'jäätuv uduvihm': '15',
        'jääkruubid': '15',
        'light sleet': '47',
        'nõrk lörtsisadu': '47',
        'nõrk vihm koos lumega': '47',
        'sademed': '47',
        'moderate sleet': '12',
        'mõõdukas lörtsisadu': '12',
        'light snowfall': '44',
        'nõrk lumesadu': '44',
        'nõrk lumi': '44',
        'moderate snowfall': '08',
        'mõõdukas lumesadu': '08',
        'lumi': '08',
        'heavy snowfall': '45',
        'tugev lumesadu': '45',
        'blowing snow': '45',
        'üldtuisk': '45',
        'drifting snow': '44',
        'pinnatuisk': '44',
        'hail': '48',
        'rahe': '48',
        'mist': '15',
        'uduvine': '15',
        'fog': '15',
        'udu': '15',
        'thunder': '06',
        'äike': '06',
        'thunderstorm': '25',
        'äikesevihm': '25'
    }
    if phenomenon in phenomenons:
        symbol = phenomenons[phenomenon]
    else:
        symbol = None

    # Kas lisada d või n vastavalt valgele või pimedale ajale
    if symbol == None or symbol in [
        '04', '09', '10', '11', '12', '13', '14', '15',
        '22', '23', '30', '31', '32', '33', '34',
        '46', '47', '48', '49', '50'
    ]:
        return symbol
    
    dayornight = get_dayornight(time)
    symbol = symbol + dayornight[0] # symbol + 'd' or 'n'
    return symbol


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
