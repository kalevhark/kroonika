from datetime import timezone

from django.conf import settings

UTC = timezone.utc
EST_TZ = settings.EST_TZ

# Asukohtade andmete kirjeldused
ASUKOHAD = {
    'k19': {
        "name": "Ihaste",
        "id": "8151", # Tartu linn
        'url_yrno': 'https://www.yr.no/en/forecast/daily-table/2-794112/Estonia/Tartu/Tartu%20linn/Ihaste',
        'url_ilmateenistus': 'https://www.ilmateenistus.ee/ilm/prognoosid/asukoha-prognoos/?coordinates=58.34972;26.78583',
        'altitude': "46",
        'lat': "58.380052",
        'lon': "26.722116",
    },
    'pesa12': { # Pesa 12
        "name": "Tõrvandi",
        "id":"8532", # Tõrvandi
        'url_yrno': 'https://www.yr.no/en/forecast/daily-table/2-794043/Estonia/Tartu/Kambja%20vald/T%C3%B5rvandi',
        'url_ilmateenistus': 'https://www.ilmateenistus.ee/ilm/prognoosid/asukoha-prognoos/?coordinates=58.321536;26.705269',
        'altitude': "61",
        'lat': "58.32192",
        'lon': "26.70537",
    },
    'valgalinn': {
        "name": "Valga linn",
        "id":"8918",
        'url_yrno': 'https://www.yr.no/en/forecast/daily-table/2-587876/Estonia/Valgamaa/Valga%20vald/Valga',
        'url_ilmateenistus': 'https://www.ilmateenistus.ee/ilm/prognoosid/asukoha-prognoos/?coordinates=57.776678;26.030958',
        'altitude': "64",
        'lat': "57.77781",
        'lon': "26.0473",
    },
}