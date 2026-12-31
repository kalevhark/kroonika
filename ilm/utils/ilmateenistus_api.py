"""
Ilmateenistus (Riigi Ilmateenistus / Estonian Weather Service) meteogram client.

Endpoint used by ilmateenistus.ee location forecast page:
    old: https://www.ilmateenistus.ee/wp-content/themes/ilm2020/meteogram.php/
    new: https://ilmmicroservice.envir.ee/api/forecasts/modelForecastByLocation
        ?lang=et&coordinates=<lat>;<lon>
    NB! only old working from aws server

The endpoint answers with the hourly ECMWF-based point forecast. 
Normalised into one plain-JSON structure.
Browse Valga (new): https://ilmmicroservice.envir.ee/api/forecasts/modelForecastByLocation?coordinates=57.77781%3B26.0473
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
import xml.etree.ElementTree as ET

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
    get_dayornight, 
    get_precipitation_color, 
    get_forecast_at,
    ilman2htus_yrnosymboliks,
    _iter_times, _attr, _dig, _num
)

# METEOGRAM_URL = "https://publicapi.envir.ee/v1/modelForecast/meteogram"
# METEOGRAM_URL = "https://ilmmicroservice.envir.ee/api/forecasts/modelForecastByLocation"
METEOGRAM_URL = "https://www.ilmateenistus.ee/wp-content/themes/ilm2020/meteogram.php/"
OBSERVATION_DATA_LAST = "https://www.ilmateenistus.ee/ilma_andmed/xml/observations.php"
OBSERVATION_DATA_HOURLY_URL = "https://publicapi.envir.ee/v1/combinedWeatherData/observationDataHourly"
OBSERVATION_TEMPERATURE_EXTREMUMS_URL = "https://publicapi.envir.ee/v1/temperature/observationTemperatureExtremums" # temp min max

DEFAULT_HEADERS = {
    "User-Agent": "valgalinn-weather-collector/1.0 (+https://valgalinn.ee)",
    "Accept": "application/json, text/xml;q=0.9, */*;q=0.8",
    "Referer": "https://www.ilmateenistus.ee/ilm/prognoosid/asukoha-prognoos/",
}
PHENOMEN_ICONS_24H = [ # ilmaikoon samasugune p2eval ja öösel
    'overcast', 'moderate_rain',
    'light_snowfall', 'moderate_snowfall',
    'light_sleet', 'moderate_sleet',
]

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
    raise IlmateenistusError(f"unexpected payload: {text[:120]!r}")

def _get_symbol(
    phenomenon_class: str,
    ts
) -> str:
    if phenomenon_class in PHENOMEN_ICONS_24H:
        return phenomenon_class
    return '_'.join([phenomenon_class, get_dayornight(ts)])

def _normalise(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in _iter_times(payload):
        if not isinstance(item, dict):
            continue
        
        ts = (
            _attr(item, "from", "time", "@from", "datetime")
        )
        time = _iso(ts)

        precipitation = _num(_attr(item.get("precipitation", item), "value", "mm", "precipitation"))
        phenomenon_class = _attr(item.get("phenomen", item.get("phenomenon", item)), "className")

        rows.append({
            "time": time,
            "airtemperature": _num(_attr(item.get("temperature"), "value")),
            "precipitations": precipitation,
            "windSpeed": _num(_attr(item.get("windSpeed"), "mps")),
            "windGust": _num(_attr(item.get("windGust"), "mps")),
            "windDirection": _num(_attr(item.get("windDirection"), "deg")),
            "airpressure": _num(_attr(item.get("pressure"), "value")),
            "phenomenon": _attr(item.get("phenomen"), "className"),
            "phenomenon_class": phenomenon_class,
            "symbol": _get_symbol(phenomenon_class, datetime.fromisoformat(time)),
            'precipitation_color': get_precipitation_color(precipitation),
        })
    rows.sort(key=lambda r: r["time"] or "")
    return rows


def _iso(
    ts: Any # endpoint returns local Estonian time
) -> str | None:
    """Normalise timestamps to ISO-8601 UTC strings."""
    if ts in (None, ""):
        return None
    s = str(ts).strip().replace("Z", "+00:00")
    for parser in (
        # lambda v: datetime.fromisoformat(v),
        # lambda v: datetime.strptime(v, "%Y-%m-%d %H:%M:%S"),
        lambda v: datetime.strptime(v, "%Y-%m-%dT%H:%M:%S"),
        # lambda v: datetime.fromtimestamp(int(v), tz=timezone.utc),
    ):
        try:
            dt = parser(s)
        except (ValueError, TypeError, OverflowError):
            continue
        if dt.tzinfo is None: # endpoint returns local Estonian time
            dt_loc = dt.replace(tzinfo=EST_TZ)
        return dt_loc.astimezone(UTC).isoformat(timespec="seconds")
    return str(ts)


class IlmateenistusError(RuntimeError):
    """Raised when the meteogram endpoint cannot be read or parsed."""


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
class IlmateenistusAPI():

    def __init__(
        self, 
        asukoht: str = "valgalinn",
        jaam: str = "Valga"
    ):
        self.asukoht = ASUKOHAD.get(asukoht, ASUKOHAD["valgalinn"])
        self.lat = self.asukoht['lat']
        self.lon = self.asukoht['lon']
        self.altitude = self.asukoht['altitude']
        self.jaam = jaam

    def get_observation_now(
        self,
        jaam: str = 'Valga'
    ) -> dict:
        url = OBSERVATION_DATA_LAST
        params = {}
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
        try:
            root = ET.fromstring(resp.text)
        except:
            # Kontrollime kas vaatlusandmed ikkagi olemas
            observation_exists = resp.text.find('<observations')
            if observation_exists > 0:
                root = ET.fromstring(resp.text[observation_exists:])
            else:
                return None
        # Leiame xmlist Valga andmed
        station = root.findall("./station/[name='" + jaam + "']")
        i = dict()
        ts = int(root.attrib['timestamp'])
        i['timestamp'] = datetime.fromtimestamp(ts).astimezone(UTC)

        for el in station:
            for it in el:
                data = it.text
                # Kui ei ole tekstiväli, siis teisendame float tüübiks
                if it.tag not in [
                    'name',
                    'station',
                    'phenomenon',
                    'phenomenon_observer'
                ]:
                    data = _num(data)
                i[it.tag] = data
        i['symbol'] = ilman2htus_yrnosymboliks(i['phenomenon'], i['timestamp'])
        return i

    def get_forecast(
        self,
        *,
        # asukoht: str = 'valgalinn',
        # lang: str = "et",
        raw: bool = False,
        verbose: bool = False
    ) -> dict[str, Any]:
        """
        Fetch the Ilmateenistus meteogram forecast and return it as JSON-ready dict.

        Parameters
        ----------
        lat, lon      : WGS84 coordinates (e.g. 57.7776, 26.0319 for Valga).
        raw           : if True, return the parsed upstream payload untouched.

        Returns
        -------
        {
        "source": "ilmateenistus",
        "url": "...",
        "retrieved_at": "2026-12-26T10:00:00+00:00", NB! UTC timezone
        "location": {"lat": 57.7776, "lon": 26.0319, "name": ...},
        "forecast": [
                {"time": "2026-12-26T11:00:00+00:00",
            "temperature": 1.4,          # °C
            "precipitation": 0.2,        # mm (per hour/period)
            "windSpeed": 3.1,           # m/s
            "windGust": 6.0,            # m/s or None
            "windDirection": 215.0,     # degrees or None
            "pressure": 1011.0,          # hPa or None
            "humidity": 92.0,            # %
            "phenomenon": "Vähene vihm",
            "phenomenon_class": "LightRain",
            "symbol": "overcast", # ilmasümbol
            "precipitation_color": "none" # vihma intensiivsuse värviskaala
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
            params: dict[str, Any] = {
                # "lang": lang,
                "coordinates": f"{_num(self.lat):.5f};{_num(self.lon):.5f}"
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

        if verbose:
            print(payload)

        if raw:
            return payload

        return {
            "source": "ilmateenistus",
            # "url": resp.url,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "location": {
                "lat": _num(self.lat) if self.lat is not None else None,
                "lon": _num(self.lon) if self.lon is not None else None,
                "name": payload.get("location"),
            },
            "forecast": _normalise(payload),
        }

    def get_observation_at(
        self,
        utc_datetime: datetime, # peab olema UTC
        verbose=False
    ):
        """
        Ilmateenistuse etteantud täistunni mõõtmise andmed APIst
        https://ilmmicroservice.envir.ee/api_doc/
        """
        
        params = {
            'date': utc_datetime.strftime("%Y-%m-%d"),
            'hour': utc_datetime.strftime("%H")
        }

        data_observation = {}

        for url in [
            OBSERVATION_DATA_HOURLY_URL,
            OBSERVATION_TEMPERATURE_EXTREMUMS_URL
        ]:
            resp = get_payload_from_url(
                url = url,
                params = params,
                headers = DEFAULT_HEADERS,
            )
            data = resp.json()
            
            entries = data['entries']['entry']
            entries_filtered = [
                entry 
                for entry 
                in entries 
                if entry.get('Jaam') == self.jaam
            ]
            data_observation_data_hourly = entries_filtered[0]
            if verbose:
                print(data_observation_data_hourly)
            data_observation.update(data_observation_data_hourly)

        if verbose:
            print(data_observation)
        
        ilmaandmed = {
            'airtemperature': _num(data_observation['tains']), # Õhutemperatuur, 1 m keskmine
            'relativehumidity': _num(data_observation['rhins']), # Suhteline õhuniiskus
            'airpressure': _num(data_observation['qffins']), # Õhurõhk merepinnal
            'airpressure_delta': _num(data_observation['qffmuutus']), # Õhurõhk merepinnal
            'winddirection': _num(data_observation['wd10ma']), # Tuule suund, 10 m valdav kraad
            'windspeed': _num(data_observation['ws10ma']), # Tuule kiirus 10 min avg
            'windspeedmax': _num(data_observation['ws1hx']), # Tuule kiirus, 1 h maksimum
            'cloudiness': _num(data_observation['ccins']), # Üldpilvisus 1 m avg manuaalvaatlus
            'phenomenon': data_observation['pw15maEst'], # Nähtus 15 min avg Est
            'phenomenon_observer': data_observation['pwm15maEst'], # Nähtus 15 min avg manuaalvaatlus Est
            'precipitations': _num(data_observation['pr1hs']), # Sademed, 1 h summa (näha kodukal)
            'visibility': _num(data_observation['vis1ma']), # Nähtavuskaugus, 1 m keskmine
            'airtemperature_max': _num(data_observation['ta1hx']), # õhutemperatuur 1 h max
            'airtemperature_min': _num(data_observation['ta1hm']), # õhutemperatuur 1 h min
            'station': self.jaam,
            'time': utc_datetime.isoformat(timespec="seconds"),
            'timestamp': utc_datetime
        }
        if verbose:
            print(ilmaandmed)
        return ilmaandmed

if __name__ == "__main__":
    logger.info('Started')
    ###
    asukoht = "valgalinn"
    i = IlmateenistusAPI(asukoht=asukoht)
    # data = i.get_forecast(
    #     raw=True
    # )
    # print(json.dumps(data, ensure_ascii=False, indent=2)[:4000])
    # print("Ennustused 6h, 12h, 24h:")
    # for h in (6, 12, 24):
    #     print(h, "h ->", get_forecast_at(data, h))
    # i.get_observation_at(
    #     datetime(2026, 12, 28, 12),
    #     verbose=True
    # )
    data = i.get_observation_now()
    print(data)
    ###
    logger.info('Done.')
