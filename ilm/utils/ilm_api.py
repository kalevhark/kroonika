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


from ilm.const import (
    ASUKOHAD, UTC, EST_TZ
)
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
                self.insert_observation(observation_apist)
            time.sleep(0.5)


if __name__ == "__main__":
    logger.info('Started')
    ###
    ilm_api = IlmAPI()
    ilm_api.update_lasthours(verbose=True)
    ###
    logger.info('Done.')