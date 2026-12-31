"""
yr.no (Riigi Ilmateenistus / Estonian Weather Service) api client.

Endpoint used by yr.no location forecast page:
    https://api.met.no/weatherapi/locationforecast/2.0/complete
        ?alt=<altitude>&lat=<lat>&lon=<lon>

The endpoint answers with the hourly ECMWF-based point forecast. 
Normalised into one plain-JSON structure.
Browse: https://api.met.no/weatherapi/locationforecast/2.0/complete?lat=57.77781&lon=26.0473&altitude=64
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import sys
import time
from typing import Any, Iterable

import django
from django.conf import settings

if __name__ == "__main__":
    BASE_DIR = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(BASE_DIR))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'kroonika.settings'
    django.setup()

    logging.basicConfig(
        level=logging.INFO,
        filename=settings.LOGGING['handlers']['file']['filename'],
        format=settings.LOGGING['formatters']['verbose']['format'],
    )

import redis
import requests

from ilm.const import (
    ASUKOHAD, UTC, EST_TZ
)
from ilm.helpers import (
    get_payload_from_url,
    # get_dayornight, 
    get_precipitation_color,
    get_forecast_at,
    _iter_times, _attr, _dig, _num
)

METEOGRAM_URL = 'https://api.met.no/weatherapi/locationforecast/2.0/complete'
DEFAULT_HEADERS = {
    "User-Agent": "valgalinn-weather-collector/1.0 (+https://valgalinn.ee)",
    "Accept": "application/json, text/xml;q=0.9, */*;q=0.8",
    "Referer": "https://www.yr.no/en/forecast/daily-table/2-587876/Estonia/Valgamaa/Valga%20vald/Valga",
}

logger = logging.getLogger(__name__)

if settings.REDIS_INUSE:
    redis_client = redis.Redis(
        host=settings.REDIS_HOST, 
        port=6379, 
        db=0
    )

# --------------------------------------------------------------------------- #
# internals
# --------------------------------------------------------------------------- #
def _parse_payload(resp: requests.Response) -> dict[str, Any]:
    text = resp.text.strip()
    if text.startswith("{") or text.startswith("["):
        return json.loads(text)
    raise YrnoError(f"unexpected payload: {text[:120]!r}")

def _normalise(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in _iter_times(payload):
        if not isinstance(item, dict):
            continue
        next_1_hours = item['data'].get('next_1_hours')
        if next_1_hours == None: # if no next 1h data, skip remain timeseries
            break
        ts = item.get("time")
        time = _iso(ts)
        details = item['data']['instant'].get('details')
        precipitation = _num(_attr(next_1_hours['details'].get("precipitation_amount", item)))
        precipitation_min = _num(_attr(next_1_hours['details'].get("precipitation_amount_min", item)))
        precipitation_max = _num(_attr(next_1_hours['details'].get("precipitation_amount_max", item)))
        # phenomenon_class = _attr(item.get("phenomen", item.get("phenomenon", item)), "className")
        # symbol_code = next_1_hours['summary']['symbol_code']

        rows.append({
            "time": time,
            "airtemperature": _num(_attr(details.get("air_temperature"))),
            "precipitations": precipitation,
            "precipitations_min": precipitation_min,
            "precipitations_max": precipitation_max,
            "windSpeed": _num(_attr(details.get("wind_speed"))),
            "windGust": _num(_attr(details.get("wind_speed_of_gust"))),
            "windDirection": _num(_attr(details.get("wind_from_direction"))),
            "airpressure": _num(_attr(details.get("air_pressure_at_sea_level"))),
            "phenomenon": _attr(next_1_hours['summary'].get("symbol_code")),
            # "phenomenon_class": phenomenon_class,
            "symbol": _attr(next_1_hours['summary'].get("symbol_code")),
            'precipitation_color': get_precipitation_color(precipitation),
        })
    rows.sort(key=lambda r: r["time"] or "")
    return rows

def _iso(
ts: Any # endpoint returns utc time
) -> str | None:
    """Normalise timestamps to ISO-8601 UTC strings."""
    if ts in (None, ""):
        return None
    s = str(ts).strip().replace("Z", "+00:00")
    for parser in (
        lambda v: datetime.fromisoformat(v),
        # lambda v: datetime.strptime(v, "%Y-%m-%d %H:%M:%S"),
        # lambda v: datetime.strptime(v, "%Y-%m-%dT%H:%M:%S"),
        # lambda v: datetime.fromtimestamp(int(v), tz=timezone.utc),
    ):
        try:
            dt = parser(s)
        except (ValueError, TypeError, OverflowError):
            continue
        # if dt.tzinfo is None: # endpoint returns local Estonian time
        #     dt_loc = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat(timespec="seconds")
    return str(ts)


class YrnoError(RuntimeError):
    """Raised when the meteogram endpoint cannot be read or parsed."""


class YrnoAPI():

    def __init__(
        self, 
        asukoht: str = "valgalinn"
    ):
        self.asukoht = ASUKOHAD.get(asukoht, ASUKOHAD["valgalinn"])
        self.lat = self.asukoht['lat']
        self.lon = self.asukoht['lon']
        self.altitude = self.asukoht['altitude']
        # self.symbol_codes = SYMBOL_CODES
    
    # Andmete pärimine APIst
    def get_forecast(
        self, 
        timeout: float = 10.0,
        retries: int = 3,
        backoff: float = 1.5,
        session: requests.Session | None = None,
        raw: bool = False,
        verbose: bool = False
    ):
        """
        Fetch the Ilmateenistus meteogram forecast and return it as JSON-ready dict.
    
        Parameters
        ----------
        lat, lon      : WGS84 coordinates (e.g. 57.7776, 26.0319 for Valga).
        raw           : if True, return the parsed upstream payload untouched.
    
        Returns
        -------
        {
            "source": "yr.no",
            "url": "...",
            "retrieved_at": "2026-12-26T10:00:00+00:00", NB! UTC timezone
            "location": {"lat": 57.7776, "lon": 26.0319, "name": ...},
            "forecast": [
                {"time": "2026-12-26T11:00:00+00:00", NB! UTC timezone
                "temperature": 1.4,          # °C
                "precipitation": 0.2,        # mm (per hour/period)
                "windSpeed": 3.1,           # m/s
                "windGust": 6.0,            # m/s or None
                "windDirection": 215.0,     # degrees or None
                "pressure": 1011.0,          # hPa or None
                "phenomenon": "Vähene vihm",
                "phenomenon_class": "LightRain",
                "symbol": "overcast", # ilmasümbol
                "precipitation_color": "none" # vihma intensiivsuse skaala
                },
                ...
            ]
        }
        """
        url = METEOGRAM_URL
        redis_topic = f'{url}_{self.asukoht}'

        if settings.REDIS_INUSE and redis_client.exists(redis_topic):
            forecast_jsondumps = redis_client.get(redis_topic)
            payload = json.loads(forecast_jsondumps)
            if verbose:
                print("forecast from cache")
        else:
            params = {
                'lat': self.lat,
                'lon': self.lon,
                'altitude': self.altitude
            }
            try:
                resp = get_payload_from_url(
                    url = url,
                    params = params,
                    headers = DEFAULT_HEADERS,
                )
            except RuntimeError as err:
                return  {
                    "error": err,
                }
            payload = _parse_payload(resp)
            if settings.REDIS_INUSE: # salvestame andmed
                redis_client.set(
                    redis_topic,
                    json.dumps({'forecast': payload}),
                    ex=10*60
                )
        
        if raw:
            return payload
        
        forecast = {
            "source": "yr.no",
            # "url": resp.url,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "location": {
                "lat": float(self.lat) if self.lat is not None else None,
                "lon": float(self.lon) if self.lon is not None else None,
            },
            "forecast": _normalise(payload),
        }
        
        return forecast

if __name__ == "__main__":
    logger.info('Started')
    ###
    asukoht = "valgalinn"
    y = YrnoAPI(asukoht=asukoht)
    data = y.get_forecast(
        verbose = True,
        # raw = True
    )
    # print(json.dumps(data, ensure_ascii=False, indent=2)[:4000])
    print("Ennustused 6h, 12h, 24h:")
    for h in (6, 12, 24):
        print(h, "h ->", get_forecast_at(data, h))
    ###
    logger.info('Done.')