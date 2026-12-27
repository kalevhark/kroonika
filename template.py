"""
docstring: template for django module, does nothing
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys

import django
from django.conf import settings

import redis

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

"""
from wiki.models import ...
etc
"""

logger = logging.getLogger(__name__)

if settings.REDIS_INUSE:
    redis_client = redis.Redis(
        host=settings.REDIS_HOST, 
        port=6379, 
        db=0
    )

"""
classes and functions here
"""

if __name__ == "__main__":
    logger.info('Started')
    ###
    pass
    ###
    logger.info('Done.')