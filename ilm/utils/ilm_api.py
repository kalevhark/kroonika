"""
Ilmaandmete töötlus:
- lisamine
- kontrollimine
- analüüsimine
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
from django.db.models import Sum, Count, Avg, Min, Max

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
else:
    BASE_DIR = settings.BASE_DIR
    
from ilm.const import (
    ASUKOHAD, UTC, EST_TZ
)
from ilm.helpers import get_forecast_at
from ilm.utils.ilmateenistus_api import IlmateenistusAPI
from ilm.utils.yrno_api import YrnoAPI
from ilm.models import Ilm, Jaam

logger = logging.getLogger(__name__)


class IlmAPI():
    """
    Andmed Ilmateenistuse andmebaasist ja nende töötlused

    Ilmateenistuse terminid:
    Öösel  21-05 
    Öö hakul (õhtupoole ööd, enne keskööd)  21-00 
    Kesköö paiku  23-02 
    Hommikupoole ööd  03-05 
    Hommikul  05-09 
    Päeval  09-17 
    Ennelõunal  09-12 
    Keskpäeval  12-14 
    Pärastlõunal  14-17 
    Õhtul  17-21
    """

    def __init__(self):
        # Lähteandmed vormides
        edges = Ilm.objects.aggregate(Min('timestamp'), Max('timestamp'))
        self.datetime_min = edges['timestamp__min']
        self.datetime_max = edges['timestamp__max']
        self.full_year_min = (
            edges['timestamp__min'].year
            if (edges['timestamp__min'].day, edges['timestamp__min'].month) == (1, 1)
            else edges['timestamp__min'].year + 1
        )
        self.full_year_max = (
            edges['timestamp__max'].year
            if (edges['timestamp__max'].day, edges['timestamp__max'].month) == (31, 12)
            else edges['timestamp__max'].year - 1
        )
        self.i_api = IlmateenistusAPI()
        self.y_api = YrnoAPI()

    def insert_observation(
        self,
        observation_apist: dict,
        jaam: str = "Valga",
        verbose: bool = True,
    ) -> int | None:
        if observation_apist:
            # Lisame jaama info
            station = Jaam.objects.get(name = observation_apist['station'])
            observation_apist['station_id'] = station.id
            # Eemaldame ülearused väljad
            time = observation_apist.pop('time', None)
            observation_apist.pop('station', None)
            # Loome uue kirje
            inserted_observation = Ilm(**observation_apist)
            inserted_observation.save()
            print(inserted_observation.timestamp)
            # inserted_observation.station.add(station)
            msg = f"Lisatud ilmavaatlus {time}."
            logger.info(msg)
            if verbose:
                print(msg)
            return inserted_observation.id
        
    def update_lasthours(
        self,
        verbose: bool = False, 
        hours: int = 72
    ) -> None:
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        # Kontrollime andmete olemasolu, vajadusel lisame
        for hour in range(hours-1, -1, -1):
            observation_time = now - timedelta(hours=hour)

            # print(observation_time, end=': ')
            if Ilm.objects.filter(timestamp=observation_time).exists():
                if verbose:
                    print(f"Olemas {observation_time}")
                continue
            else:
                observation_apist = self.i_api.get_observation_at(observation_time, verbose=False)
                if observation_apist.get('airtemperature') is not None:
                    self.insert_observation(observation_apist)
            time.sleep(0.5)

    # def mitutundi(
    #     self, 
    #     algus: datetime, 
    #     l6pp: datetime
    # ) -> float:
    #     """Tagastab kahe kuupäeva vahe tundides"""
    #     return (l6pp-algus).days * 24 + (l6pp-algus).seconds/3600
    
    def get_lastobservations_data(
        jaam: str = 'Valga',
        # utc_date: datetime = datetime.now(UTC),
        hours: int = 24,
        verbose: bool = True
    ) -> dict:
        """
        get back last hours observations plus observation now
        """
        station = Jaam.objects.get(name='Valga')
        utc_date = datetime.now(UTC)
        start_date = utc_date - timedelta(hours=(hours+1))
        ilm_last_hours = (
            Ilm.objects.filter(
                station=station, 
                timestamp__range=(start_date, utc_date)
            ).distinct("timestamp") # Kui andmebaasi on tekkinud korduvad kirjed
        )
        # Graafiku nullpunktist tundide arv
        mitutundi = lambda algus, l6pp : (l6pp-algus).days * 24 + (l6pp-algus).seconds/3600
        temperatures, windbarbs, symbols, airpressures, precipitations = [], [], [], [], []
        for hour in ilm_last_hours:
            tund = mitutundi(hour.timestamp, utc_date)
            temperatures.append([tund, hour.airtemperature])
            windbarbs.append([
                hour.windspeed, hour.winddirection
            ])
            # symbols.append(ilman2htus_yrnosymboliks(hour['phenomenon'], hour['timestamp']))
            airpressures.append([tund, hour.airpressure])
            precipitations.append([tund, hour.precipitations])

        andmed = {
            'airtemperatures': temperatures,
            'symbols': symbols,
            'windbarbs': windbarbs,
            'airpressures': airpressures,
            'precipitations': precipitations,
            'ilmastring': '' # TODO
        }
        if verbose:
            print(andmed)
        return andmed

    def make_observations_log(
        self,
        timestamp_ms: int = 1593687600 * 1000, # timestamp ms
        verbose: bool = False
    ) -> None:
        """
        tee ilmaennustuste kvaliteedi kontrolliks vaatluste väljavõte
        NB! timestamp sekundites
        """
        # observations = get_observations(datetime.fromtimestamp(1593687600), path) # alates datetime.datetime(2020, 7, 2, 14, 0)
        datetime_utc = datetime.fromtimestamp(timestamp_ms / 1000).astimezone(UTC)
        observations = Ilm.objects.filter(
            timestamp__gt=datetime_utc
        )
        if observations:
            with open(BASE_DIR / 'logs' / 'observations.log', 'w') as f:
                for observation in observations:
                    time = str(int(observation.timestamp.timestamp()))
                    temp = str(observation.airtemperature)
                    prec = str(observation.precipitations)
                    line = ';'.join([time, temp, prec])
                    f.write(line + '\n')
    
    def update_forecast_logs(
        self,
        verbose: bool = False
    ) -> None:
        """
        Küsi ilmaennustuste andmed 6, 12, 24h kohta ja lisa forecast_*h.log failidesse
        NB! timestamp sekundites
        """
        forecasts_data = {}
        forecasts_data['ilmateenistus'] = self.i_api.get_forecast()
        forecasts_data['yrno'] = self.y_api.get_forecast()
        for h in (6, 12, 24):
            csv_data = {}
            for source in ['ilmateenistus', 'yrno']:
                hour_forecast_data = get_forecast_at(forecasts_data[source], h) 
                # print(h, "h ->", get_forecast_at(forecasts_data[source], h))
                csv_data[f"{source}_{h}h_time"] = str(int(
                    datetime.fromisoformat(hour_forecast_data['time']).timestamp()
                ))
                csv_data[f"{source}_{h}h_airtemperature"] = str(hour_forecast_data['airtemperature'])
                csv_data[f"{source}_{h}h_precipitations"] = str(hour_forecast_data['precipitations'])
            csv_string = ';'.join(
                [
                    csv_data[f'ilmateenistus_{h}h_time'],
                    csv_data[f'ilmateenistus_{h}h_airtemperature'],
                    csv_data[f'ilmateenistus_{h}h_precipitations'],
                    '-', '-', # ühilduvuseks vana formaadiga
                    csv_data[f'yrno_{h}h_airtemperature'],
                    csv_data[f'yrno_{h}h_precipitations'],
                ]
            )
            with open(BASE_DIR / 'logs' / f'forecast_{h}h.log', 'a') as f:
                f.write(csv_string + '\n')
                

        

if __name__ == "__main__":
    logger.info('Started')
    ###
    ilm_api = IlmAPI()
    # ilm_api.update_lasthours(verbose=True)
    # ilm_api.get_lastobservations_data()
    ilm_api.update_forecast_logs(verbose=True)
    ilm_api.make_observations_log(verbose=True)
    ###
    logger.info('Done.')