import calendar
from configparser import ConfigParser
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import locale
import logging
import os
import re
from typing import Optional
import urllib.request, urllib.error
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from astral import LocationInfo, moon
from astral.sun import sun

from bs4 import BeautifulSoup

import django
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.cache import cache
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Sum, Count, Avg, Min, Max
from django.test import RequestFactory

import ephem
import numpy as np
import psycopg2
from psycopg2.extras import RealDictCursor
import pytz
import redis
import requests

# try:
#     from django.core.cache import cache
#     from django.core.serializers.json import DjangoJSONEncoder
# except:
#     pass

if __name__ == "__main__":
    os.environ['DJANGO_SETTINGS_MODULE'] = 'kroonika.settings'
    django.setup()

from ilm.models import Ilm
# import ilm.utils.ephem_util as ephem_data

locale.setlocale(locale.LC_NUMERIC, "et_EE.UTF-8")
logger = logging.getLogger(__name__)
if settings.REDIS_INUSE:
    redis_client = redis.Redis(host=settings.REDIS_HOST, port=6379, db=0)

# Asukohtade andmete kirjeldused
ASUKOHAD = {
    'k19': {
        "name": "Ihaste",
        "id": "8151", # Tartu linn
        'url_yrno': 'https://www.yr.no/en/forecast/daily-table/2-794112/Estonia/Tartu/Tartu%20linn/Ihaste',
        'url_ilmateenistus': 'https://www.ilmateenistus.ee/ilm/prognoosid/asukoha-prognoos/?coordinates=58.34972;26.78583',
        'altitude': "46",
        'lat': "58.380052",
        'lon': "26.722116"
    },
    'pesa12': { # Pesa 12
        "name": "Tõrvandi",
        "id":"8532", # Tõrvandi
        'url_yrno': 'https://www.yr.no/en/forecast/daily-table/2-794043/Estonia/Tartu/Kambja%20vald/T%C3%B5rvandi',
        'url_ilmateenistus': 'https://www.ilmateenistus.ee/ilm/prognoosid/asukoha-prognoos/?coordinates=58.321536;26.705269',
        'altitude': "61",
        'lat': "58.32192",
        'lon': "26.70537"
    },
    'valgalinn': {
        "name": "Valga linn",
        "id":"8918",
        'url_yrno': 'https://www.yr.no/en/forecast/daily-table/2-587876/Estonia/Valgamaa/Valga%20vald/Valga',
        'url_ilmateenistus': 'https://www.ilmateenistus.ee/ilm/prognoosid/asukoha-prognoos/?coordinates=57.776678;26.030958',
        'altitude': "64",
        'lat': "57.77781",
        'lon': "26.0473"
    },
}

# Teisendab noTZ -> Eesti aeg
def utc2eesti_aeg(dt):
    eesti_aeg = pytz.timezone('Europe/Tallinn')
    return dt.astimezone(eesti_aeg)


def float_or_none(value: str) -> Optional[float]:
    """string või Decimal andmeväljade teisendamiseks ujukomaarvuks, mis võivad olla tühjad <NULL>"""
    try:
        if value is None:
            return None
        elif isinstance(value, str):
            return locale.atof(value)
        else:
            return float(value)
    except:
        return None


def last_sunday(year, month):
    """tagastab kuu viimase pühapäeva UTC"""
    last_sunday = max(week[-1] for week in calendar.monthcalendar(year, month))
    return pytz.utc.localize(datetime(year, month, last_sunday))

def sun_moon(dt):
    """Tagastab konkreetese kuupäeva (ajavööndi väärtusega) päikese- ja kuuandmed"""
    tallinn_tz = ZoneInfo('Europe/Tallinn')
    city = LocationInfo("Valga", "Estonia", "Europe/Tallinn", 57.776944, 26.031111)
    s = {}
    sun_states = sun(city.observer, dt)
    for state in sun_states.keys():
        sun_states[state] = sun_states[state].astimezone(tallinn_tz)
    s['sun'] = sun_states
    s['moon'] = moon.phase(date=dt)
    return s

def ilman2htus_yrnosymboliks(phenomenon, dt):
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
    
    sun = sun_moon(dt)['sun']
    if dt > sun['sunrise'] and dt < sun['sunset']:
        symbol = symbol + 'd'
    else:
        symbol = symbol + 'n'
    return symbol

# postgresql andmebaasi lugemiseks seadete lugemine .ini failist
# The following config() function read the database.ini file and returns the connection parameters.
def config(path='', filename='utils/database.ini', section='postgresql'):
    # create a parser
    parser = ConfigParser()
    # read config file
    parser.read(os.path.join(path, filename))
    # get section, default to postgresql
    db_config = {}
    if parser.has_section(section):
        params = parser.items(section)
        for param in params:
            db_config[param[0]] = param[1]
    else:
        raise Exception('Section {0} not found in the {1} file'.format(section, filename))
    return db_config


# Ilmateenistuse viimase mõõtmise andmed veebist
def ilm_praegu():
    jaam = 'Valga'
    # href = 'http://www.ilmateenistus.ee/ilma_andmed/xml/observations.php'
    href = 'https://www.ilmateenistus.ee/ilma_andmed/xml/observations.php'
    r = requests.get(href)
    try:
        root = ET.fromstring(r.text)
    except:
        # Kontrollime kas vaatlusandmed ikkagi olemas
        observation_exists = r.text.find('<observations')
        if observation_exists > 0:
            root = ET.fromstring(r.text[observation_exists:])
        else:
            return None
    # Leiame xmlist Valga andmed
    station = root.findall("./station/[name='" + jaam + "']")
    i = dict()
    # Mõõtmise aeg
    dt = datetime.fromtimestamp(int(root.attrib['timestamp']))
    i['timestamp'] = pytz.timezone('Europe/Tallinn').localize(dt)

    for el in station:
        for it in el:
            data = it.text
            # Kui ei ole tekstiväli, siis teisendame float tüübiks
            if it.tag not in ['name',
                              'station',
                              'phenomenon',
                              'phenomenon_observer']:
                data = float_or_none(data)
            i[it.tag] = data
    i['symbol'] = ilman2htus_yrnosymboliks(i['phenomenon'], i['timestamp'])
    return i

# Ilmateenistuse veebist tunni max+min andmed
def get_maxmin_airtemperature(dt_utc):
    dt_loc = utc2eesti_aeg(dt_utc)
    p2ev = dt_loc.strftime("%d.%m.%Y")
    tund = dt_loc.strftime("%H")

    url = 'https://www.ilmateenistus.ee/ilm/ilmavaatlused/vaatlusandmed/maxmin-ohutemp/'
    # url = 'https://vana.ilmateenistus.ee/ilm/ilmavaatlused/vaatlusandmed/maxmin-ohutemp/'
    params = {
        'lang': 'et',
        r'filter%5BmaxDate%5D': p2ev,
        r'filter%5BminDate%5D': p2ev,
        r'filter%5Bdate%5D': p2ev,
        r'filter%5Bhour%5D': tund
    }
    headers = {'User-Agent': 'Mozilla/5.0'}

    maxmin_data = dict()
    try:
        r = requests.get(
            url=url,
            params=params,
            headers=headers
        )

        # print(r.status_code, r.text.find('Valga'))
        soup = BeautifulSoup(r.text, 'html.parser')

        tables = soup.find_all('table')
        for table in tables:
            if table.thead.get_text().find('Maksimaalne') > 0:
                trs = table.tbody.find_all('tr')
                for tr in trs:
                    if tr.text.find('Valga') > 0:
                        weather_data = tr.find_all('td')
                        maxmin_data['airtemperature_max'] = float_or_none(
                            weather_data[1]
                                .text
                                .strip()
                                .replace(',', '.')
                        )
                        maxmin_data['airtemperature_min'] = float_or_none(
                            weather_data[2]
                                .text
                                .strip()
                                .replace(',', '.')
                        )
                        break
    except Exception as error:
        print(error)
    return maxmin_data

# Ilmateenistuse etteantud täistunni mõõtmise andmed APIst
# https://ilmmicroservice.envir.ee/api_doc/
def ilmaandmed_apist(dt, verbose=True):
    """
    Tagastab etteantud dt (aware v6i naive) viimase möödunud täistunni ilmaandmed
    ilmateenistus.ee veebilehelt
    """
    if dt.tzinfo == None:
        aware_from_dt = dt.astimezone(tz=ZoneInfo('Europe/Tallinn'))
    else:
        aware_from_dt = dt
    
    jaam = 'Valga'
    # NB! päringuks vajalik UTC aeg
    utc_datetime = aware_from_dt.astimezone(timezone.utc)

    url_observation_data_hourly = "https://publicapi.envir.ee/v1/combinedWeatherData/observationDataHourly"
    url_observation_temperature_extremums = "https://publicapi.envir.ee/v1/temperature/observationTemperatureExtremums" # temp min max

    headers = {"accept": "application/json"}
    payload = {
        'date': utc_datetime.strftime("%Y-%m-%d"),
        'hour': utc_datetime.strftime("%H")
    }
    
    response = requests.get(
        url_observation_data_hourly, 
        headers=headers,
        params=payload
    )
    data = response.json()
    
    entries = data['entries']['entry']
    entries_filtered = [entry for entry in entries if entry.get('Jaam') == jaam]
    data_observation_data_hourly = entries_filtered[0]
    if verbose:
        print(data_observation_data_hourly)

    response = requests.get(
        url_observation_temperature_extremums, 
        headers=headers,
        params=payload
    )
    data = response.json()

    entries = data['entries']['entry']
    entries_filtered = [entry for entry in entries if entry.get('Jaam') == jaam]
    data_observation_temperature_extremums = entries_filtered[0]
    if verbose:
        print(data_observation_temperature_extremums)
    
    ilmaandmed = {}
    ilmaandmed['airtemperature'] = float_or_none(data_observation_data_hourly['tains']) # Õhutemperatuur, 1 m keskmine
    ilmaandmed['relativehumidity'] = float_or_none(data_observation_data_hourly['rhins']) # Suhteline õhuniiskus
    ilmaandmed['airpressure'] = float_or_none(data_observation_data_hourly['qffins']) # Õhurõhk merepinnal
    ilmaandmed['airpressure_delta'] = float_or_none(data_observation_data_hourly['qffmuutus']) # Õhurõhk merepinnal
    ilmaandmed['winddirection'] = float_or_none(data_observation_data_hourly['wd10ma']) # Tuule suund, 10 m valdav kraad
    ilmaandmed['windspeedmax'] = float_or_none(data_observation_data_hourly['ws1hx']) # Tuule kiirus, 1 h maksimum
    ilmaandmed['cloudiness'] = data_observation_data_hourly['ccins'] # Üldpilvisus 1 m avg manuaalvaatlus
    ilmaandmed['phenomenon'] = data_observation_data_hourly['pw15maEst'] # Tuule kiirus, 1 h maksimum
    ilmaandmed['phenomenon_observer'] = data_observation_data_hourly['pwm15maEst'] # Nähtus 15 min avg manuaalvaatlus Est
    ilmaandmed['precipitations'] = float_or_none(data_observation_data_hourly['pr1hs']) # Sademed, 1 h summa (näha kodukal)
    ilmaandmed['visibility'] = float_or_none(data_observation_data_hourly['vis1ma']) # Nähtavuskaugus, 1 m keskmine
    ilmaandmed['airtemperature_max'] = float_or_none(data_observation_temperature_extremums['ta1hx']) # õhutemperatuur 1 h max
    ilmaandmed['airtemperature_min'] = float_or_none(data_observation_temperature_extremums['ta1hm']) # õhutemperatuur 1 h min
    ilmaandmed['station_id'] = 1
    ilmaandmed['timestamp'] = aware_from_dt
    if verbose:
        print(dt, ilmaandmed)
    return ilmaandmed

# Ilmateenistuse etteantud täistunni mõõtmise andmed veebist
def ilmaandmed_veebist(dt, verbose=False):
    """
    Tagastab etteantud dt (aware v6i naive) viimase möödunud täistunni ilmaandmed
    ilmateenistus.ee veebilehelt
    """
    if dt.tzinfo != None:
        dt = dt.astimezone(tz=ZoneInfo('Europe/Tallinn'))
    jaam = 'Valga'
    cols = ['airtemperature',
            'relativehumidity',
            'airpressure',
            'airpressure_delta',
            'winddirection',
            'windspeed',
            'windspeedmax',
            'cloudiness',
            'phenomenon',
            'phenomenon_observer',
            'precipitations',
            'visibility']
    href = 'https://www.ilmateenistus.ee/ilm/ilmavaatlused/vaatlusandmed/tunniandmed/'
    p2ev = dt.strftime("%d.%m.%Y")
    tund = dt.strftime("%H:00")
    # Päringu aadress
    p2ring = ''.join(
        [
            href,
            f'?filter[date]={p2ev}',
            f'&filter[hour]={tund}',
            f'&filter[maxDate]={p2ev}&filter[minDate]=30.01.2004'
        ]
    )
    # Loeme veebist andmed

    # proovime filter p2ringut ja kui see ei 6nnestu, siis viimaste andmete p2ringut
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 6.1; Win64; x64)'}
    for link in [p2ring, href]:
        # Kasutame vaheldumisi kahte erinevat strateegiat
        if datetime.now().hour%2 == 0:
            # Alternatiiv 1
            try:
                request = urllib.request.Request(link, headers=headers)
                with urllib.request.urlopen(request) as req:
                    response = req.read()
                    # print(response)
            except urllib.error.HTTPError as e:
                if e.code != 200:
                    print(f'{link} {e}')
                    ## can add authentication here
                else:
                    print('http error', e)
                return {}
        else:
            # Alternatiiv 2
            req = requests.get(link, headers=headers)
            if req.status_code == requests.codes.ok:
                response = req.text
            else:
                print(f'{dt}: {link} {req.text}')
                return {}

        # Struktueerime ja kontrollime vastavust
        soup = BeautifulSoup(response, 'html.parser')
        kontroll_datetime_soup = soup.find(attrs={'class': 'utc-info'}) # formaat: 'UTC 11.07.2022 20:00'
        kontroll_datetime = datetime.strptime(kontroll_datetime_soup.text.strip(), 'UTC %d.%m.%Y %H:%M')
        if all([
            kontroll_datetime.year == dt.astimezone(timezone.utc).year,
            kontroll_datetime.month == dt.astimezone(timezone.utc).month,
            kontroll_datetime.day == dt.astimezone(timezone.utc).day,
            kontroll_datetime.hour == dt.astimezone(timezone.utc).hour
        ]):
            andmed = dict()
            # Leiame lehelt tabeli
            table = soup.table
            # Leiame tabelist rea
            row = table.find(string=re.compile(jaam))
            data = row.find_parent().find_next_siblings()
            for i in range(len(data)):
                # print(dt_naive, data[i])
                if data[i]:  # kui andmeväli pole tühi
                    if cols[i] in ['phenomenon', 'phenomenon_observer']:  # tekstiväli
                        andmed[cols[i]] = data[i].text.strip()
                    else:  # numbriväli
                        value = data[i].text.strip().replace(',', '.')
                        andmed[cols[i]] = float_or_none(value)
                else:
                    andmed[cols[i]] = None
            # andmed['station'] = Jaam.objects.filter(name=jaam).first()
            if andmed['airtemperature'] == None and andmed['airpressure'] == None:  # Kui andmed puudulikud
                andmed = {}
                continue
            andmed['station_id'] = 1
            andmed['timestamp'] = pytz.timezone('Europe/Tallinn'). \
                localize(datetime(dt.year, dt.month, dt.day, dt.hour))
            # küsime andmed maxmin andmed juurde
            maxmin_andmed = get_maxmin_airtemperature(dt)
            if maxmin_andmed:
                andmed['airtemperature_max'] = maxmin_andmed['airtemperature_max']
                andmed['airtemperature_min'] = maxmin_andmed['airtemperature_min']
            break
        else:
            print(f'{dt}: {link} Vale! {dt} vs {kontroll_datetime}')
            # Kui vastus vale kellaaja või kuupäevaga, saadame tagasi tühja tabeli
            andmed = {}

    if verbose:
        print(dt, andmed)
    return andmed

def yrno_forecast(asukoht="valgalinn"):
    if asukoht not in ASUKOHAD.keys():
        asukoht="valgalinn"
    asukoha_andmed = ASUKOHAD[asukoht]
    lat = asukoha_andmed['lat']
    lon = asukoha_andmed['lon']
    # Weather forecast from Yr, delivered by the Norwegian Meteorological Institute and the NRK
    # href = "https://api.met.no/weatherapi/locationforecast/2.0/complete?lat=57.78&lon=26.05"
    href = f"https://api.met.no/weatherapi/locationforecast/2.0/complete?lat={lat}&lon={lon}"
    headers = {
        "User-Agent": "Mozilla/5.0 (iPad; CPU OS 11_0 like Mac OS X) AppleWebKit/604.1.34 (KHTML, like Gecko) Version/11.0 Mobile/15A5341f Safari/604.1",
        "Accept": "application/json"
    }
    r = requests.get(
        href,
        headers=headers,
    )
    # print(r.status_code, r.text[:100])
    yr = json.loads(r.text)
    # print(yr['properties']['timeseries'][0])
    return yr

def yrno_48h():
    # Weather forecast from Yr, delivered by the Norwegian Meteorological Institute and the NRK
    href = 'http://www.yr.no/place/Estonia/Valgamaa/Valga/forecast_hour_by_hour.xml'
    headers = {
        "User-Agent": "Mozilla/5.0 (iPad; CPU OS 11_0 like Mac OS X) AppleWebKit/604.1.34 (KHTML, like Gecko) Version/11.0 Mobile/15A5341f Safari/604.1",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Accept": "*/*",
    }
    r = requests.get(
        href,
        headers=headers,
    )
    root = ET.fromstring(r.text)
    yr = {}
    tag_timezone = root.find("location").find("timezone") # Otsime XML puu asukoha andmetega
    utcoffsetMinutes = int(tag_timezone.attrib['utcoffsetMinutes'])
    tag_meta = root.find("meta") # Otsime XML puu metaandmetega
    yr['meta'] = {}
    yr['meta']['lastupdate'] = datetime.strptime(tag_meta.find("lastupdate").text, '%Y-%m-%dT%H:%M:%S')
    yr['meta']['nextupdate'] = datetime.strptime(tag_meta.find("nextupdate").text, '%Y-%m-%dT%H:%M:%S')
    yr['forecast'] = {}
    cat = []
    dt = []
    prec = []
    wind = []
    temp = []
    pres = []
    symb = []
    dateticks = [0] # Graafikul kuupäevatikkerite jaoks
    tag_forecast = root.find("forecast").find("tabular") # Otsime XML puu prognoosi tabeliga
    for n in range(len(tag_forecast)):
        data = tag_forecast[n]
        time = pytz.timezone('Europe/Tallinn').localize(datetime.strptime(data.attrib['from'], '%Y-%m-%dT%H:%M:%S'))
        time_stamp = int(datetime.timestamp(time))
        dt.append(time_stamp)
        if time.hour == 0:
            dateticks.append(n)
        cat.append(time) # Aeg
        # Sademed
        prec_value = float(data.find("precipitation").attrib['value'])
        try:
            prec_maxvalue = float(data.find("precipitation").attrib['maxvalue'])
            prec_minvalue = float(data.find("precipitation").attrib['minvalue'])
        except:
            prec_minvalue = prec_maxvalue = prec_value
        if prec_maxvalue > 2:
            prec_color = 'heavy'
        elif prec_maxvalue > 1:
            prec_color = 'moderate'
        elif prec_maxvalue > 0:
            prec_color = 'light'
        else:
            prec_color = 'none'
        prec.append([prec_value, prec_minvalue, prec_maxvalue])
        # Tuul
        windspeed_value = float(data.find("windSpeed").attrib['mps'])
        winddirection_value = float(data.find("windDirection").attrib['deg'])
        wind.append(
            [windspeed_value, winddirection_value]
        )
        # Temperatuur
        temp_value = float(data.find("temperature").attrib['value'])
        temp.append(temp_value)
        # Õhurõhk
        pres_value = float(data.find("pressure").attrib['value'])
        pres.append(pres_value)
        # Sümbolid
        symb_value = data.find("symbol").attrib['var']
        symb.append(symb_value) # Ilmasümboli kood (YR)
        yr['forecast'][str(time_stamp)] = {
            'time': time,
            'precipitation': f'{prec_value}' if prec_value==prec_maxvalue else f'{prec_minvalue}-{prec_maxvalue}',
            # 'precipitation': {
            #     'value': prec_value,
            #     'minvalue': prec_minvalue,
            #     'maxvalue': prec_maxvalue
            # },
            'precipitation_color': prec_color,
            'temperature': temp_value,
            'pressure': pres_value,
            'windSpeed': windspeed_value,
            'windDirection': winddirection_value,
            'symbol': symb_value
        }
    yr['series'] = {
        'start': cat[0], # Mis kellast prognoos algab
        'temperatures': temp,
        'windbarbs': wind,
        'airpressures': pres,
        'precipitations': prec,
        'symbols': symb,
        'dt': dt,
    }
    return yr

def get_ilmateenistus_history():
    history = {}
    n = datetime.now().astimezone(ZoneInfo('Europe/Tallinn'))
    ilm_last3h = Ilm.objects.filter(timestamp__range=(n - timedelta(hours=3), n)).order_by('timestamp')
    for hour in ilm_last3h:
        history[hour.timestamp] = {}
        history[hour.timestamp]['airtemperature'] = hour.airtemperature
        history[hour.timestamp]['precipitations'] = hour.precipitations
        history[hour.timestamp]['phenomenon'] = hour.phenomenon
        history[hour.timestamp]['symbol'] = ilman2htus_yrnosymboliks(hour.phenomenon, hour.timestamp)
        precipitation_color = 'none'
        if hour.precipitations:
            if hour.precipitations > 2:
                precipitation_color = 'heavy'
            elif hour.precipitations > 1:
                precipitation_color = 'moderate'
            elif hour.precipitations > 0:
                precipitation_color = 'light'
        history[hour.timestamp]['precipitation_color'] = precipitation_color
    return history

# küsib Ilmateenistuse hetkeandmed
def get_ilmateenistus_now():
    # hetkeilm = bdi.ilm_praegu()
    hetkeilm = ilm_praegu()
    return hetkeilm

def get_ilmateenistus_location_data(headers):
    url = 'https://www.ilmateenistus.ee/wp-json/emhi/locationAutocomplete?location=Valga%20linn'
    params = {
        "location": "Valga linn"
    }
    response = requests.get(
        url,
        headers=headers,
        params=params
    )
    if response.status_code == 200:
        data = json.loads(response.text)
        return data


def get_ilmateenistus_forecast(asukoht="valgalinn") -> Optional[dict]:
    if asukoht not in ASUKOHAD.keys():
        asukoht="valgalinn"
    asukoha_andmed = ASUKOHAD[asukoht]
    lat = asukoha_andmed['lat']
    lon = asukoha_andmed['lon']
    headers = {
        # "User-Agent": "Mozilla/5.0 (iPad; CPU OS 11_0 like Mac OS X) AppleWebKit/604.1.34 (KHTML, like Gecko) Version/11.0 Mobile/15A5341f Safari/604.1",
        "Accept": "application/json"
    }

    url = f"https://www.ilmateenistus.ee/wp-content/themes/ilm2020/meteogram.php/?coordinates={lat}%3B{lon}"
    # url = f"https://ilmmicroservice.envir.ee/api/forecasts/modelForecastByLocation?locationId=784&lang=et&coordinates={lat}%3B{lon}"
    response = requests.get(
        url,
        headers=headers
    )
    
    if response.status_code == requests.codes.ok:
        try:
            data = json.loads(response.text)
            hours = [hour for hour in data['forecast']['tabular']['time']]
        except Exception as e:
            logger.error(f'Ilmateenistuse ennustuse andmed vigased: {url} -> {response.text}')
            return None
        
        forecast = dict()
        for hour in hours:
            time = pytz.timezone('Europe/Tallinn').localize(
                datetime.strptime(hour['@attributes']['from'], '%Y-%m-%dT%H:%M:%S'))
            timestamp = int(datetime.timestamp(time))
            try:
                prec_maxvalue = float(hour['precipitation']['@attributes']['value'])
            except:
                prec_maxvalue = 0
            if prec_maxvalue > 2:
                prec_color = 'heavy'
            elif prec_maxvalue > 1:
                prec_color = 'moderate'
            elif prec_maxvalue > 0:
                prec_color = 'light'
            else:
                prec_color = 'none'
            PHENOMEN_ICONS_24H = [ # ilmaikoon samasugune p2eval ja öösel
                'overcast', 'moderate_rain',
                'light_snowfall', 'moderate_snowfall',
                'light_sleet', 'moderate_sleet',
            ]
            if hour['phenomen']['@attributes']['className'] in PHENOMEN_ICONS_24H:
                symbol = hour['phenomen']['@attributes']['className']
            else:
                symbol = '_'.join([hour['phenomen']['@attributes']['className'], get_dayornight(time)])
            forecast[str(timestamp)] = {
                'time': time,
                'phenomen': hour['phenomen']['@attributes'],
                'windDirection': hour['windDirection']['@attributes'],
                'windSpeed': hour['windSpeed']['@attributes']['mps'],
                'temperature': hour['temperature']['@attributes']['value'],
                'precipitation': hour['precipitation']['@attributes']['value'],
                'precipitation_color': prec_color,
                'pressure': hour['pressure']['@attributes']['value'],
                'symbol': symbol
            }
            if settings.REDIS_INUSE:
                redis_client.set(
                    f'ilmateenistus_forecast_{asukoht}',
                    json.dumps({'forecast': forecast}, cls=DjangoJSONEncoder),
                    ex=10*60
                )
        return {'forecast': forecast}
    else: # korrektset ilmaennustust ei saadud
        print(url, response.status_code)
        return None

def ilmateenistus_forecast(asukoht="valgalinn") -> Optional[dict]:
    if asukoht not in ASUKOHAD.keys():
        asukoht="valgalinn"
    if settings.REDIS_INUSE and redis_client.exists(f'ilmateenistus_forecast_{asukoht}'):
        forecast_jsondumps = redis_client.get(f'ilmateenistus_forecast_{asukoht}')
        forecast = json.loads(forecast_jsondumps)
    else:
        forecast = get_ilmateenistus_forecast(asukoht=asukoht)
    return forecast


class Ilmateenistus():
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
        dt = pytz.timezone('Europe/Tallinn').localize(datetime.now())
        self.aasta = dt.year
        self.kuu = dt.month
        self.p2ev = dt.day

        # 24h andmete cache
        self.cache24h = dict()
        algus = dt - timedelta(hours=24)
        qs = Ilm.objects.filter(timestamp__gt=algus).values()
        for el in qs:
            # Teisendame Decimal väljad Float väljadeks
            el['airtemperature'] = float_or_none(el['airtemperature'])
            el['windspeed'] = float_or_none(el['windspeed'])
            el['winddirection'] = float_or_none(el['winddirection'])
            el['airpressure'] = float_or_none(el['airpressure'])
            el['precipitations'] = float_or_none(el['precipitations'])
            # Salvestame cache
            self.cache24h[el['timestamp']] = el
        # print('Cache:', len(self.cache24h))

        # Leiame andmebaasi esimese ja viimase kirje ajad
        self.bdi_startstopp()

        # Ajalooliste andmete päringukirjeldused
        # Täisaastad
        if (self.start.month == 1) and (self.start.day == 1):
            t2isaasta_min = self.start.year
        else:
            t2isaasta_min = self.start.year + 1
        if (self.stopp.month == 12) and (self.stopp.day == 31):
            t2isaasta_max = self.stopp.year
        else:
            t2isaasta_max = self.stopp.year - 1

        self.qs_years = Ilm.objects \
            .filter(timestamp__year__gte = t2isaasta_min, timestamp__year__lte = t2isaasta_max) \
            .values('timestamp__year') \
            .annotate(Avg('airtemperature'), Min('airtemperature'), Max('airtemperature'), Sum('precipitations')) \
            .order_by('timestamp__year')

        # 12 kuud
        self.qs12 = Ilm.objects \
            .values('timestamp__month') \
            .annotate(Avg('airtemperature'), Min('airtemperature'), Max('airtemperature')) \
            .order_by('timestamp__month')

        # 12 kuud aastate kaupa
        self.qs_kuud = (
            Ilm.objects
            .filter(precipitations__gt=0)
            .values('timestamp__year', 'timestamp__month')
            .annotate(
                Sum('precipitations'),
                days_with_precipitation=Count('timestamp__day', distinct=True)
            )
            .order_by('timestamp__year', 'timestamp__month')
        )

        # 366 päeva
        self.qs366 = Ilm.objects \
            .values('timestamp__month', 'timestamp__day') \
            .annotate(Avg('airtemperature'), Min('airtemperature'), Max('airtemperature')) \
            .order_by('timestamp__month', 'timestamp__day')
        
        # Agregeeritud näitajad kuupäevade kaupa
        self.qs_days_maxmin = Ilm.objects \
            .values('timestamp__year', 'timestamp__month', 'timestamp__day') \
            .annotate(Max('airtemperature_max'), Min('airtemperature_min'), Avg('airtemperature'), Sum('precipitations')) \
            .order_by('timestamp__year', 'timestamp__month', 'timestamp__day')

        # 366 x 24h
        self.qs8784 = Ilm.objects \
            .values('timestamp__month', 'timestamp__day', 'timestamp__hour') \
            .annotate(Avg('airtemperature'), Min('airtemperature'), Max('airtemperature')) \
            .order_by('timestamp__month', 'timestamp__day', 'timestamp__hour')
        

    def bdi_startstopp(self):
        # Leian andmebaasi ajaliselt esimese ja viimase kande aja
        qs = list(Ilm.objects.aggregate(Min('timestamp'), Max('timestamp')).values())
        self.start = qs[0] if qs[0] else datetime.now()
        self.stopp = qs[1] if qs[1] else datetime.now()
        format = '%d.%m.%Y'
        text = f'Andmed: {self.start.strftime(format)}-{self.stopp.strftime(format)}'
        return text

    def mitutundi(self, algus, l6pp):
        # Tagastab kahe kuupäeva vahe tundides
        return (l6pp-algus).days * 24 + (l6pp-algus).seconds/3600

    def viimase24h_andmed(self, jaam, hetke_aeg):
        d = pytz.timezone('Europe/Tallinn').localize(datetime.now())
        # tunniloendur
        algus = d - timedelta(hours=23)
        # andmeloendid
        temperature = []
        symbol = []
        windbarb = []
        airpressure = []
        precipitation = []
        # Erinevus UTC ja kohaliku ajavööndi vahel
        utcoffset = algus.utcoffset()

        while algus < d: # Kogu päev kuni praeguse hetkeni
            # Päring kas on 24h cache hulgas
            if algus in self.cache24h:
                veebiandmed =  self.cache24h[algus]
                allikas = 'C:'
            else:
                # Päring andmebaasist, kas ilmaandmed olemas
                qs = Ilm.objects.filter(
                    timestamp__year=algus.year,
                    timestamp__month=algus.month,
                    timestamp__day=algus.day,
                    timestamp__hour=algus.hour).values().first()
                if qs: # Kui leiti andmebaasist
                    veebiandmed = qs
                    # Teisendame DecimalField väljad float tüübiks
                    veebiandmed['airtemperature'] = float_or_none(veebiandmed['airtemperature'])
                    veebiandmed['windspeed'] = float_or_none(veebiandmed['windspeed'])
                    veebiandmed['winddirection'] = float_or_none(veebiandmed['winddirection'])
                    veebiandmed['airpressure'] = float_or_none(veebiandmed['airpressure'])
                    veebiandmed['precipitations'] = float_or_none(veebiandmed['precipitations'])
                    allikas = 'D:'
                else: # Kui ei, siis hangitakse veebist
                    # veebiandmed = self.ilmaandmed_veebist(algus)
                    veebiandmed = ilmaandmed_veebist(algus)
                    # Ilmaandmed andmebaasi juhul kui põhiandmed olemas
                    if veebiandmed and veebiandmed['airtemperature'] != None:
                        i = Ilm(**veebiandmed)
                        i.save()
                        print(
                            'Salvestan andmebaasi:', 
                            algus.replace(minute=0, second=0, microsecond=0), 
                            veebiandmed['airtemperature']
                        )
                    # allikas = 'W:'
                if veebiandmed:
                    if veebiandmed['airtemperature'] != None:
                        self.cache24h[algus] = veebiandmed

            if veebiandmed:  # Kui tunniandmed olemas
                # Graafiku nullpunktist tundide arv
                tund = self.mitutundi(
                    hetke_aeg - timedelta(hours=23),
                    veebiandmed['timestamp']
                )
                temperature.append([tund, veebiandmed['airtemperature']])
                windbarb.append([
                    veebiandmed['windspeed'], veebiandmed['winddirection']
                ])
                symbol.append(ilman2htus_yrnosymboliks(veebiandmed['phenomenon'], veebiandmed['timestamp']))
                airpressure.append([tund, veebiandmed['airpressure']])
                precipitation.append([tund, veebiandmed['precipitations']])
            else:
                allikas = 'E:'  # Näitame et saime valed andmed

            # Logi
            # logi(algus, veebiandmed, allikas)
            algus += timedelta(hours=1)

        # Lisame viimase mõõtmise andmed
        # i = self.ilm_praegu()
        i = ilm_praegu()
        if i and i['airtemperature']: # Kui andmed saadi
            tund = self.mitutundi(
                hetke_aeg - timedelta(hours=23),
                i['timestamp']
            )
            temperature.append([tund, i['airtemperature']])
            airpressure.append([tund, i['airpressure']])
            humidity_string = str(int(i['relativehumidity'])) + '% '
            windspeed_string = str(i['windspeed']) + ' m/s'
            dt = i['timestamp']
            dt_string = dt.strftime("%d.%m.%Y %H:%M")

            # Teeme ilmandmete stringi
            if temperature[-1][1] < 0:
                color = '#48AFE8'  # Kui negatiivne, siis sinine
            else:
                color = '#FF3333'  # Kui positiivne, siis sinine
            temperature_string = f'{temperature[-1][1]:+.1f}°C'
            temperature_color_span = f'<span style="color: {color}">{temperature_string}</span>'
            ilmastring = f'{dt_string}: {temperature_color_span} {humidity_string} {windspeed_string}'
        else: # Viimase eduka mõõtmise andmed
            dt_delta = 23 - temperature[-1][0]
            dt = datetime.now() - timedelta(hours=dt_delta)
            dt_string = dt.strftime("%d.%m.%Y %H:00")
            ilmastring = f'-'

        andmed = dict()
        andmed['airtemperatures'] = temperature
        andmed['symbols'] = symbol
        andmed['windbarbs'] = windbarb
        andmed['airpressures'] = airpressure
        andmed['precipitations'] = precipitation
        andmed['ilmastring'] = ilmastring
        return andmed


# yrno API ver 2 andmete päring
class YrnoAPI():

    def __init__(self, asukoht = "valgalinn"):
        self.asukoht = asukoht
        if self.asukoht not in ASUKOHAD.keys():
            self.asukoht = "valgalinn"
        asukoha_andmed = ASUKOHAD[asukoht]
        self.lat = asukoha_andmed['lat']
        self.lon = asukoha_andmed['lon']
        self.altitude = asukoha_andmed['altitude']

        self.utc = pytz.utc
        self.local = pytz.timezone("Europe/Tallinn")
        # Uued ilmasymbolid vs vanad koodid
        # symobol_codes day&night [4, 15, 10, 11, 48, 32, 50, 34, 46, 30, 47, 31, 49,33, 9, 22, 12, 23, 13, 14]
        self.symbol_codes = {
            'clearsky': '1',
            'cloudy': '4',
            'fair': '2',
            'fog': '15',
            'heavyrain': '10',
            'heavyrainandthunder': '11',
            'heavyrainshowers': '41',
            'heavyrainshowersandthunder': '25',
            'heavysleet': '48',
            'heavysleetandthunder': '32',
            'heavysleetshowers': '43',
            'heavysleetshowersandthunder': '27',
            'heavysnow': '50',
            'heavysnowandthunder': '34',
            'heavysnowshowers': '45',
            'heavysnowshowersandthunder': '29',
            'lightrain': '46',
            'lightrainandthunder': '30',
            'lightrainshowers': '40',
            'lightrainshowersandthunder': '24',
            'lightsleet': '47',
            'lightsleetandthunder': '31',
            'lightsleetshowers': '42',
            'lightsnow': '49',
            'lightsnowandthunder': '33',
            'lightsnowshowers': '44',
            'lightssleetshowersandthunder': '26',
            'lightssnowshowersandthunder': '28',
            'partlycloudy': '3',
            'rain': '9',
            'rainandthunder': '22',
            'rainshowers': '5',
            'rainshowersandthunder': '6',
            'sleet': '12',
            'sleetandthunder': '23',
            'sleetshowers': '7',
            'sleetshowersandthunder': '20',
            'snow': '13',
            'snowandthunder': '14',
            'snowshowers': '8',
            'snowshowersandthunder': '21'
        }

        # Küsime ilmaennustuse json täielikud andmed
        self.yrno_forecast_json = self.get_data(f'yrno_{self.asukoht}')
        if self.yrno_forecast_json:
            # Filtreerime järgmise 48h ennustuse andmed
            self.timeseries_48h = self.yrno_next48h(self.yrno_forecast_json)
            # Töötleme veebi jaoks sobivateks andmepakkideks
            self.yrno_forecasts = self.yrno_next48h_forecasts(self.timeseries_48h)

    # Andmete pärimine APIst
    def get_api_data(self, url, headers, params):
        r = requests.get(
            url,
            headers=headers,
            params=params
        )
        if r.status_code == 200:
            meta = {
                'Expires': r.headers['Expires'],
                'Last-Modified': r.headers['Last-Modified']
            }
            data = json.loads(r.text)
            return {'meta': meta, 'data': data}
        else:
            return None

    # Kas andmed on värsked või vaja värskendada
    def get_data(self, src):
        # Kas värsked andmed olemas (django cache)
        try:
            if cache.get(src):
                data = cache.get(src)
                now = datetime.now(timezone.utc)
                exp = parsedate_to_datetime(data['meta']['Expires'])
                if now < exp:
                    # print('Andmed: cache Django')
                    return data
        except:
            pass

        # Küsime värsked andmed
        altitude = self.altitude # "64"
        lat = self.lat # "57.77781"
        lon = self.lon # "26.0473"
        # yr.no API Valga: https://api.met.no/weatherapi/locationforecast/2.0/complete?lat=57.77781&lon=26.0473&altitude=64
        url = 'https://api.met.no/weatherapi/locationforecast/2.0/complete'
        params = {
            'lat': lat,
            'lon': lon,
            'altitude': altitude
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (iPad; CPU OS 11_0 like Mac OS X) AppleWebKit/604.1.34 (KHTML, like Gecko) Version/11.0 Mobile/15A5341f Safari/604.1",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Accept": "*/*",
        }
        data = self.get_api_data(url, headers, params)

        # Salvestame cache (django)
        try:
            cache.set(src, data)
        except:
            pass

        return data

    # Filtreerime täielikust ennustusandmestikust järgmised 48h
    def yrno_next48h(self, yrno_forecast_json):
        data = yrno_forecast_json['data']
        # yrno API annab uue ennustuse iga tunni aja tagant
        # alates sellele järgnevast täistunnist
        timeseries = data['properties']['timeseries']
        now = datetime.now(timezone.utc).isoformat()
        # Filtreerime hetkeajast hilisemad järgmise 48h ennustused
        filter_pastnow = filter(lambda hour: hour['time'] > now, timeseries)
        timeseries_48h = list(filter_pastnow)[:48]
        return timeseries_48h

    # Töötleme andmed ilmveebile sobivateks pakkideks: 'meta', 'forecast', 'series'
    def yrno_next48h_forecasts(self, timeseries_48h):
        yr = {}
        meta = self.yrno_forecast_json['data']['properties']['meta']
        updated_at = datetime.strptime(
            meta['updated_at'],
            '%Y-%m-%dT%H:%M:%SZ'
        )
        updated_at_utc = pytz.utc.localize(updated_at)
        updated_at_loc = updated_at_utc.astimezone(self.local)
        yr['meta'] = meta
        yr['meta']['lastupdate'] = updated_at_loc
        yr['forecast'] = {}
        cat = []
        dt = []
        prec = []
        wind = []
        temp = []
        pres = []
        symb = []
        dateticks = [0]  # Graafikul kuupäevatikkerite jaoks
        for hour in timeseries_48h:
            # data = tag_forecast[n]
            # time = pytz.timezone('Europe/Tallinn').localize(datetime.strptime(data.attrib['from'], '%Y-%m-%dT%H:%M:%S'))
            date_string = hour['time']
            utc_time = self.utc.localize(
                datetime.strptime(
                    date_string,
                    '%Y-%m-%dT%H:%M:%SZ'
                )
            )
            loc_time = utc_time.astimezone(self.local)
            cat.append(loc_time)  # Aeg
            time_stamp = int(datetime.timestamp(loc_time))
            dt.append(time_stamp)
            if loc_time.hour == 0:
                n = loc_time - cat[0]
                dateticks.append(int(n.total_seconds() / 3600))
            instant = hour['data']['instant']['details']
            # print(hour['time'])
            try:
                next_1_hours = hour['data']['next_1_hours']
            except KeyError:
                next_1_hours = hour['data']['next_6_hours']
            # Sademed
            prec_minvalue = float(next_1_hours['details']['precipitation_amount_min'])
            prec_maxvalue = float(next_1_hours['details']['precipitation_amount_max'])
            prec_value = prec_minvalue  # ühildumiseks eelmise versiooniga
            # except:
            if prec_maxvalue > 2:
                prec_color = 'heavy'
            elif prec_maxvalue > 1:
                prec_color = 'moderate'
            elif prec_maxvalue > 0:
                prec_color = 'light'
            else:
                prec_color = 'none'
            prec.append([prec_value, prec_minvalue, prec_maxvalue])
            # Tuul
            wind_from_direction = float(instant['wind_from_direction'])
            wind_speed = float(instant['wind_speed'])
            wind.append(
                [wind_speed, wind_from_direction]
            )
            # Temperatuur
            air_temperature = float(instant['air_temperature'])
            temp.append(air_temperature)
            # Õhurõhk
            air_pressure_at_sea_level = float(instant['air_pressure_at_sea_level'])
            pres.append(air_pressure_at_sea_level)
            # Sümbolid
            symbol_code = next_1_hours['summary']['symbol_code']
            symb.append(symbol_code)  # Ilmasümboli kood (YR)

            yr['forecast'][str(time_stamp)] = {
                'time': loc_time,
                'precipitation': f'{prec_value}' if prec_minvalue == prec_maxvalue else f'{prec_minvalue}-{prec_maxvalue}',
                # 'precipitation': {
                #     'value': prec_value,
                #     'minvalue': prec_minvalue,
                #     'maxvalue': prec_maxvalue
                # },
                'precipitation_color': prec_color,
                'temperature': air_temperature,
                'pressure': air_pressure_at_sea_level,
                'windSpeed': wind_speed,
                'windDirection': wind_from_direction,
                'symbol': symbol_code
            }
        yr['series'] = {
            'start': cat[0],  # Mis kellast prognoos algab
            'temperatures': temp,
            'windbarbs': wind,
            'airpressures': pres,
            'precipitations': prec,
            'symbols': symb,
            'dt': dt,
        }
        return yr

    # uue ilmasümboli teisendamine vanaks
    def yrno_2old_symbol_code(self, symbol_code_str):
        symbol_code = symbol_code_str.split('_')
        if symbol_code[-1] == 'night':
            dayornight = 'n'
        elif symbol_code[-1] == 'day':
            dayornight = 'd'
        else:
            dayornight = ''
        old_symbol_code = self.symbol_codes.get(symbol_code[0], None)
        if old_symbol_code:
            return ''.join([old_symbol_code, dayornight])
        else:
            return ''

    # vana ilmasümboli teisendamine uueks
    def yrno_2new_symbol_code(self, symbol_code_str):
        new_symbol_codes = {self.symbol_codes[el]: el for el in self.symbol_codes}
        if symbol_code_str[-1] == 'd':
            dayornight = '_day'
            old_symbol_code = symbol_code_str.replace('d', '')
        elif symbol_code_str[-1] == 'n':
            dayornight = '_night'
            old_symbol_code = symbol_code_str.replace('n', '')
        else:
            dayornight = ''
            old_symbol_code = symbol_code_str
        new_symbol_code = new_symbol_codes.get(old_symbol_code, None)
        if new_symbol_code:
            return ''.join([new_symbol_code, dayornight])
        else:
            return ''

# küsib ilmaandmed ja moodustab nendest sõnastiku
def get_forecasts(hours=48, asukoht="valgalinn"):
    if asukoht not in ASUKOHAD.keys():
        asukoht="valgalinn"
    yAPI = YrnoAPI(asukoht=asukoht)
    y = yAPI.yrno_forecasts
    i = ilmateenistus_forecast(asukoht=asukoht)
    now = datetime.now()
    forecast = dict()

    for forecast_hour in range(1, hours):
        fore_dt = (
            datetime(now.year, now.month, now.day, now.hour) + 
            timedelta(hours=forecast_hour)
        )
        ref_dt = int(datetime.timestamp(fore_dt))

        # yr.no
        y_temp = None
        y_prec = None
        y_prec_color = ''
        y_pres = None
        y_icon = ''
        y_data = y['forecast'].get(str(ref_dt), None)
        if y_data:
            y_temp = y_data['temperature']
            y_icon = y_data['symbol']
            y_prec = y_data['precipitation']
            y_prec_color = y_data['precipitation_color']
            y_pres = float_or_none(y_data['pressure'])
            y_windspeed = y_data['windSpeed']
            y_winddirection = y_data['windDirection']
            y_winddirection_icon = int(float(y_winddirection) // 10 * 10)

        # ilmateenistus.ee
        i_temp = None
        i_prec = None
        i_prec_color = ''
        i_pres = None
        i_icon = ''
        if i and 'forecast' in i:
            i_data = i['forecast'].get(str(ref_dt), None)
            i_temp = float_or_none(i_data['temperature']) if i_data else None
            i_phenomen = i_data['phenomen'] if i_data else None
            i_prec = i_data['precipitation'] if i_data else None
            i_prec_color = i_data['precipitation_color'] if i_data else ''
            i_pres = float_or_none(i_data['pressure']) if i_data else None
            i_windspeed = i_data['windSpeed'] if i_data else None
            i_winddirection = i_data['windDirection'] if i_data else None
            i_winddirection_icon = int(float(i_winddirection.get('deg', 0)) // 10 * 10) if i_data else None
            i_icon = i_data['symbol'] if i_data else ''

        forecast[str(ref_dt)] = {
            'y_temp': y_temp,
            'y_icon': y_icon,
            'y_prec': str(y_prec),
            'y_prec_color': y_prec_color,
            'y_pres': y_pres,
            'y_windspeed': y_windspeed,
            'y_winddirection': y_winddirection,
            'y_winddirection_icon': y_winddirection_icon,
            'i_temp': i_temp if i else None,
            'i_phenomen': i_phenomen if i else None,
            'i_icon': i_icon if i else None,
            'i_prec': str(i_prec) if i else None,
            'i_prec_color': i_prec_color if i else None,
            'i_pres': i_pres if i else None,
            'i_windspeed': i_windspeed if i else None,
            'i_winddirection': i_winddirection if i else None,
            'i_winddirection_icon': i_winddirection_icon if i else None
        }
    return forecast

def longest_period_aboveandbelow(verbose=False):
    longest_periods = {}
    days = Ilm.objects \
        .values('timestamp__year', 'timestamp__month', 'timestamp__day') \
        .annotate(Avg('airtemperature'), Min('airtemperature'), Max('airtemperature')) \
        .order_by('timestamp__year', 'timestamp__month', 'timestamp__day')
    
    
    if verbose:
        print('pikim periood: päevakeskmine ei ole alla nulli')
    period = {
        'start_date': None,
        'end_date': None,
        'length': 0
    }
    length = 0
    for day in days:
        if day['airtemperature__avg'] >= 0:
            if length == 0:
                start_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            else:
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            length += 1
            if period['length'] < length:
                period['start_date'] = start_date
                period['end_date'] = end_date
                period['length'] = length
        else:
            length = 0
    if verbose:
        print(period)
    longest_periods['above_avg_zero_longest'] = period

    if verbose:
        print('pikim periood: päevamiinumum ei ole alla nulli')
    period = {
        'start_date': None,
        'end_date': None,
        'length': 0
    }
    length = 0
    for day in days:
        if day['airtemperature__min'] >= 0:
            if length == 0:
                start_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            else:
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            length += 1
            if period['length'] < length:
                period['start_date'] = start_date
                period['end_date'] = end_date
                period['length'] = length
        else:
            length = 0
    if verbose:
        print(period)
    longest_periods['above_min_zero_longest'] = period

    if verbose:
        print('pikim periood: päevakeskmine ei ole üle nulli')
    period = {
        'start_date': None,
        'end_date': None,
        'length': 0
    }
    length = 0
    for day in days:
        if day['airtemperature__avg'] < 0:
            if length == 0:
                start_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            else:
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            length += 1
            if period['length'] < length:
                period['start_date'] = start_date
                period['end_date'] = end_date
                period['length'] = length
        else:
            length = 0
    if verbose:
        print(period)
    longest_periods['below_avg_zero_longest'] = period

    if verbose:
        print('pikim periood: päevamaksimum ei ole üle nulli')
    period = {
        'start_date': None,
        'end_date': None,
        'length': 0
    }
    length = 0
    for day in days:
        if day['airtemperature__max'] < 0:
            if length == 0:
                start_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            else:
                end_date = [day['timestamp__year'], day['timestamp__month'], day['timestamp__day']]
            length += 1
            if period['length'] < length:
                period['start_date'] = start_date
                period['end_date'] = end_date
                period['length'] = length
        else:
            length = 0
    if verbose:
        print(period)
    longest_periods['below_max_zero_longest'] = period

    return longest_periods

def calc_month_maxmin(verbose=False):
    qs_kuud = (
        Ilm.objects
        .filter(precipitations__gt=0)
        .values('timestamp__year', 'timestamp__month')
        .annotate(
            Sum('precipitations'),
            days_with_precipitation=Count('timestamp__day', distinct=True)
        )
    )
    # Teeme tühja tabeli
    ii8 = np.iinfo(np.int8) 
    month_maxmin = {
        month: {
            'precipitations__sum': 0, 
            'precipitations__sum__timestamp__year': None,
            'days_with_precipitation': 0, 
            'days_with_precipitation__timestamp__year': None,
            'airtemperature_max__max': ii8.min,
            'airtemperature_max__max__timestamp': None,
            'airtemperature_min__min': ii8.max,
            'airtemperature_min__min__timestamp': None,
        } 
        for month 
        in range(1, 13)
    }
    for row in qs_kuud:
        month = row['timestamp__month']
        if month_maxmin[month]['precipitations__sum'] < row['precipitations__sum']:
            month_maxmin[month]['precipitations__sum'] = row['precipitations__sum']
            month_maxmin[month]['precipitations__sum__timestamp__year'] = row['timestamp__year']
        if month_maxmin[month]['days_with_precipitation'] < row['days_with_precipitation']:
            month_maxmin[month]['days_with_precipitation'] = row['days_with_precipitation']
            month_maxmin[month]['days_with_precipitation__timestamp__year'] = row['timestamp__year']

    # Agregeeritud näitajad kuupäevade kaupa
    days_maxmin_qs = Ilm.objects \
        .values('timestamp__year', 'timestamp__month', 'timestamp__day') \
        .annotate(Max('airtemperature_max'), Min('airtemperature_min'), Avg('airtemperature'), Sum('precipitations')) \
        .order_by('timestamp__year', 'timestamp__month', 'timestamp__day')
    for row in days_maxmin_qs:
        month = row['timestamp__month']
        date = datetime(row['timestamp__year'], row['timestamp__month'], row['timestamp__day'])
        try: # TODO: Kas on võimalik, et mõni päev on ilmaandmeteta ja siis on Max ja Min väärtused None? Kui jah, siis tuleks need eraldi käsitleda
            if month_maxmin[month]['airtemperature_max__max'] < row['airtemperature_max__max']:
                month_maxmin[month]['airtemperature_max__max'] = row['airtemperature_max__max']
                month_maxmin[month]['airtemperature_max__max__timestamp'] = date
            if month_maxmin[month]['airtemperature_min__min'] > row['airtemperature_min__min']:
                month_maxmin[month]['airtemperature_min__min'] = row['airtemperature_min__min']
                month_maxmin[month]['airtemperature_min__min__timestamp'] = date
        except:
            print('Viga:', row)
    if verbose:
        print(month_maxmin)

    return month_maxmin

# TASKS old part

# The following connect() function connects to the suppliers database and prints out the PostgreSQL database version.
def connect(path=''):
    """ Connect to the PostgreSQL database server """
    conn = None
    try:
        # read connection parameters
        params = config(path)

        # connect to the PostgreSQL server
        print('Connecting to the PostgreSQL database...')
        conn = psycopg2.connect(**params)

        # create a cursor
        cur = conn.cursor()

        # execute a statement
        print('PostgreSQL database version:')
        cur.execute('SELECT version()')

        # display the PostgreSQL database server version
        # db_version = cur.fetchone()
        # print(db_version)

        # close the communication with the PostgreSQL
        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
            print('Database connection closed.')

# Viimane mõõtmistulemus
def get_maxtimestamp(path=''):
    """ query maxdate from the ilm_ilm table """
    conn = None
    try:
        params = config(path)
        conn = psycopg2.connect(**params)
        cur = conn.cursor()
        cur.execute("SELECT max(timestamp) FROM ilm_ilm")
        print("Viimane kanne: ", cur.rowcount)

        row = cur.fetchone()
        # d = pytz.timezone('Europe/Tallinn').localize(datetime.now())
        # while row is not None:
        #     # print(row[0], (d - row[0]).seconds)
        #     row = cur.fetchone()

        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    return row[0]

# Viimase ööpäeva mõõtmistulemused
def get_observations_24hours(path=''):
    """ query maxdate from the ilm_ilm table """
    conn = None
    try:
        params = config(path)
        conn = psycopg2.connect(**params)
        cur = conn.cursor()
        cur.execute("SELECT timestamp FROM ilm_ilm WHERE timestamp > now() - interval '1 day' ORDER BY timestamp")
        print("Kandeid: ", cur.rowcount)
        row = cur.fetchone()

        while row is not None:
            # print(row)
            d = row[0]
            print(utc2eesti_aeg(d))
            row = cur.fetchone()

        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()


# Mõõtmistulemuse olemasolu kontroll aja järgi
# EI OLE KASUTUSEL
def check_observation_exists(dt, path=''):
    """ query if exists timestamp from the ilm_ilm table """
    conn = None
    row = dict()

    try:
        params = config(path)
        conn = psycopg2.connect(**params)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        condition_y = f"date_part('year', timestamp) = {dt.year}"
        condition_m = f"date_part('month', timestamp) = {dt.month}"
        condition_d = f"date_part('day', timestamp) = {dt.day}"
        condition_h = f"date_part('hour', timestamp) = {dt.hour}"
        condition = ' and '.join([condition_y, condition_m, condition_d, condition_h])
        query = f'SELECT * FROM ilm_ilm WHERE {condition}'

        cur.execute(query)
        # print("Kandeid: ", cur.rowcount)

        row = cur.fetchone()

        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    return row

def get_observations(dt, path):
    """ query observations from the ilm_ilm table """
    # dtmin = 1593622800  # 2020-07-01 00:00:00+02:00 in epoch time in forecasts
    conn = None
    observations = []
    try:
        params = config(path)
        conn = psycopg2.connect(**params)
        cur = conn.cursor()
        fields = "date_part('epoch', timestamp) as timestamp, airtemperature, precipitations"
        condition = f"timestamp >= '{dt.year}-{dt.month}-{dt.day} {dt.hour}:00:00'"
        query = f'SELECT {fields} FROM ilm_ilm WHERE {condition} ORDER BY timestamp;'

        cur.execute(query)
        # print("Kandeid: ", cur.rowcount)

        row = cur.fetchone()
        while row is not None:
            observations.append([
                int(row[0]), # timestamp
                float_or_none(row[1]), # airtemperature
                float_or_none(row[2]), # precipitations
            ])
            row = cur.fetchone()

        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    return observations


def get_observations_new(dt, path) -> list:
    """ query observations from the ilm_ilm table """
    observations = []
    dtmin = 1593622800  # 2020-07-01 00:00:00+02:00 in epoch time
    
    qs = Ilm.objects.filter(timestamp__gte=datetime.fromtimestamp(dtmin))
    for obs in qs:
        row = [
            int(obs.timestamp.timestamp()), # timestamp
            float(obs.airtemperature) if obs.airtemperature is not None else None,             # airtemperature
            float(obs.precipitations) if obs.precipitations is not None else None,             # precipitations
        ]
        observations.append(row)
    return observations


# Lisab uue vaatlusandmete kirje
def insert_new_observations(observation_dict, path=''):
    if not observation_dict:
        return
    # Eemaldame id, kui on
    observation_dict.pop('id', None)
    # Moodustame veergude loendi
    cols = [key for key in observation_dict]
    cols_str = ', '.join(cols)
    vals_str = ", ".join([f"%({col})s" for col in cols])
    sql = f"INSERT INTO ilm_ilm ({cols_str}) VALUES ({vals_str}) RETURNING id;"

    conn = None
    obs_id = None
    try:
        # read database configuration
        params = config(path)
        # connect to the PostgreSQL database
        conn = psycopg2.connect(**params)
        # create a new cursor
        cur = conn.cursor()
        # execute the INSERT statement
        cur.execute(sql, {**observation_dict})
        # get the generated id back
        obs_id = cur.fetchone()[0]
        # commit the changes to the database
        conn.commit()
        # close communication with the database
        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    return obs_id

# Kustutab topeltkirjed
def delete_duplicate_observations(path='', verbose=False):
    conn = None
    rows_deleted = 0
    try:
        # read database configuration
        params = config(path)
        # connect to the PostgreSQL database
        conn = psycopg2.connect(**params)
        # create a new cursor
        cur = conn.cursor()
        # execute the UPDATE  statement
        cur.execute("DELETE FROM ilm_ilm a USING ilm_ilm b WHERE a.id < b.id AND a.timestamp = b.timestamp;")
        # get the number of updated rows
        rows_deleted = cur.rowcount
        # Commit the changes to the database
        conn.commit()
        # Close communication with the PostgreSQL database
        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    if verbose and rows_deleted > 0:
        print(f'Kustutati: {rows_deleted} kirjet')
    return rows_deleted

# Täiendab puudulikud kirjed, millel puudub õhutemperatuurinäit
def update_uncomplete_observations(path='', days=30, verbose=False):
    conn = None
    rows_uncomplete = 0
    rows_updated = 0
    try:
        # read database configuration
        params = config(path)
        # connect to the PostgreSQL database
        conn = psycopg2.connect(**params)
        # create a new cursor
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        # leiame jooksva aasta ilma õhutemperatuuri näiduta read
        cur.execute("SELECT id, timestamp FROM ilm_ilm WHERE date_part('year', timestamp) = date_part('year', CURRENT_DATE) AND airtemperature IS NULL;")
        # get the number of uncomplete rows
        rows_uncomplete = cur.rowcount
        for record in cur:
            now = datetime.now()
            # record:
            # RealDictRow([
            #   ('id', 11322),
            #   ('timestamp', datetime.datetime(2004, 5, 1, 6, 0, tzinfo=psycopg2.tz.FixedOffsetTimezone(offset=0, name=None)))
            # ])
            observation_time = record['timestamp']
            timegap = now - datetime(observation_time.year, observation_time.month, observation_time.day)
            if timegap < timedelta(days=days): # kui vigased andmed on viimase kuu jooksul
                print(observation_time, 'ebatäielikud andmed', record['id'])
                # 11322 2004-05-01 06:00:00+00:00

                # ilm_observation_veebist = utils.ilmaandmed_veebist(observation_time)
                ilm_observation_veebist = ilmaandmed_apist(observation_time)

                if ilm_observation_veebist and (ilm_observation_veebist['airtemperature'] != None):
                    id = insert_new_observations(ilm_observation_veebist, path)
                    print(f'{ilm_observation_veebist["timestamp"]} lisatud {id}')
                    rows_updated += 1
                else:
                    print(f'{observation_time} uuendamine ebaõnnestus')

        # Commit the changes to the database
        conn.commit()
        # Close communication with the PostgreSQL database
        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    if verbose and rows_updated > 0:
        print(f'Täiendati: {rows_updated} kirjet')
    return rows_updated

# Täiendab puudulikud kirjed, millel puudub õhutemperatuurinäit
def update_missing_observations(path='', days=30, verbose=False):
    conn = None
    rows_updated = 0
    timestamp_missing_records = []
    try:
        # read database configuration
        params = config(path)
        # connect to the PostgreSQL database
        conn = psycopg2.connect(**params)
        # create a new cursor
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        # leiame kõik kuupäevaread käesoleval aastal
        # cur.execute(
        #     "SELECT timestamp FROM ilm_ilm WHERE date_part('year', timestamp) = date_part('year', CURRENT_DATE) ORDER BY timestamp ASC;"
        # )
        # timestamp_all_records = [record['timestamp'] for record in cur]
        # for n in range(0, len(timestamp_all_records)-1):
        #     if (timestamp_all_records[n+1] - timestamp_all_records[n]) > timedelta(seconds=3600):
        #         d = timestamp_all_records[n] + timedelta(hours=1)
        #         while d not in timestamp_all_records:
        #             if d != utils.last_sunday(d.year, 10): # oktoobri viimane pühapäev
        #                 timestamp_missing_records.append(d)
        #             d += timedelta(hours=1)
        query = f"""
            WITH ilmaandmed_last{days}days AS (
            SELECT 
                timestamp, 
                timestamp - LAG(timestamp) OVER (ORDER by timestamp ASC) AS lag
            FROM ilm_ilm 
            WHERE date_part('day', CURRENT_DATE - timestamp) <= {days}
        )
        SELECT 
            timestamp, 
            lag, 
            date_part('day', lag) * 24 + date_part('hour', lag) AS hours
        FROM ilmaandmed_last{days}days
        WHERE lag > '01:00:00';
        """
        cur.execute(query)
        timestamp_missing_records = {
            record['timestamp']: record['hours']
            for record 
            in cur
        }

        for timestamp, hours in timestamp_missing_records.items():
            for n in range(1, int(hours)):
                observation_time = timestamp + timedelta(hours=n)
                print(observation_time, 'puuduvad andmed')
                ilm_observation_veebist = ilmaandmed_apist(observation_time)
                if ilm_observation_veebist and (ilm_observation_veebist['airtemperature'] != None):
                    id = insert_new_observations(ilm_observation_veebist, path)
                    logging.info(f'{ilm_observation_veebist["timestamp"]} lisatud {id}')
                    rows_updated += 1
                else:
                    logging.info(f'{observation_time} uuendamine ebaõnnestus')

        # Commit the changes to the database
        conn.commit()
        # Close communication with the PostgreSQL database
        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    if verbose and rows_updated > 0:
        print(f'Lisati: {rows_updated} kirjet')
    return rows_updated

def update_maxmin(path=''):
    conn = None
    row = dict()

    try:
        params = config(path)
        conn = psycopg2.connect(**params)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        query = """
            SELECT 
                "ilm_ilm"."timestamp", 
                MIN("ilm_ilm"."airtemperature_min") 
                    OVER 
                        (
                            ORDER BY 
                                "ilm_ilm"."timestamp" ASC 
                            ROWS BETWEEN 7 PRECEDING AND CURRENT ROW
                        ) AS "rolling_min", 
                MAX("ilm_ilm"."airtemperature_max") 
                    OVER 
                        (
                            ORDER BY 
                                "ilm_ilm"."timestamp" ASC 
                            ROWS BETWEEN 7 PRECEDING AND CURRENT ROW
                        ) AS "rolling_max" 
                FROM "ilm_ilm"
            ORDER BY "ilm_ilm"."timestamp" DESC
            """
        cur.execute(query)
        print(cur.rowcount)

        from collections import Counter
        above20_year_list = []
        below20_year_list = []
        for row in cur.fetchall():
            if row['rolling_max'] and (row['rolling_max'] <= -20) and (row['timestamp'].hour == 17):
                above20_year_list.append(row['timestamp'].year)
            if row['rolling_min'] and (row['rolling_min'] >= 20) and (row['timestamp'].hour == 2):
                below20_year_list.append(row['timestamp'].year)
        print(Counter(above20_year_list), Counter(below20_year_list))

        # Iga aasta max, min, keskmine temperatuur ja sademete kogus
        query = """
            SELECT 
                EXTRACT(\'year\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\'), 
                MAX("ilm_ilm"."airtemperature_max") AS "airtemperature_max__max", 
                MIN("ilm_ilm"."airtemperature_min") AS "airtemperature_min__min", 
                AVG("ilm_ilm"."airtemperature") AS "airtemperature__avg", 
                SUM("ilm_ilm"."precipitations") AS "precipitations__sum" FROM "ilm_ilm" 
            GROUP BY 
                EXTRACT(\'year\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') 
            ORDER BY 
                EXTRACT(\'year\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') ASC
        """

        cur.execute(query)
        # print("Kandeid: ", cur.rowcount)

        years_top = dict()
        row = cur.fetchone()
        while row is not None:
            #     # d = row[0]
            #     # print(f'PostgreSQL datetime          : {d}')
            #     # print(f'PostgreSQL timezone          : {d.tzname()}')
            #     # print(f'PostgreSQL offset UTC ajaga  : {d.utcoffset()}')
            #     # print(f'PostgreSQL Eesti aeg         : {utc2eesti_aeg(d)}')
            #     # print((d - row[0]).seconds)
            # print(row)
            year = int(row['date_part'])
            airtemperature_max__max = row['airtemperature_max__max']
            airtemperature_min__min = row['airtemperature_min__min']
            airtemperature__avg = round(row['airtemperature__avg'], 1)
            precipitations__sum = row['precipitations__sum']

            cur2 = conn.cursor(cursor_factory=RealDictCursor)

            # Aasta max temp mõõtmise aeg
            subquery_obs_max = f"""
                SELECT 
                    "ilm_ilm"."timestamp" FROM "ilm_ilm" 
                WHERE 
                    (
                        "ilm_ilm"."airtemperature_max" = {airtemperature_max__max} AND 
                        "ilm_ilm"."timestamp" BETWEEN \'{year}-01-01T00:00:00+02:00\'::timestamptz AND \'{year}-12-31T23:59:59.999999+02:00\'::timestamptz
                    ) 
                ORDER BY 
                    "ilm_ilm"."timestamp" DESC 
                    LIMIT 1
            """
            cur2.execute(subquery_obs_max)
            row = cur2.fetchone()
            obs_max= row['timestamp']

            # Aasta min temp mõõtmise aeg
            subquery_obs_min = f"""
                SELECT 
                    "ilm_ilm"."timestamp" FROM "ilm_ilm" 
                WHERE 
                    (
                        "ilm_ilm"."airtemperature_min" = {airtemperature_min__min} AND 
                        "ilm_ilm"."timestamp" BETWEEN \'{year}-01-01T00:00:00+02:00\'::timestamptz AND \'{year}-12-31T23:59:59.999999+02:00\'::timestamptz
                    ) 
                ORDER BY 
                    "ilm_ilm"."timestamp" DESC 
                    LIMIT 1
            """
            cur2.execute(subquery_obs_min)
            row = cur2.fetchone()
            obs_min = row['timestamp']

            subquery_below30 = f"""
            SELECT 
                COUNT(*) FROM 
                    (
                        SELECT 
                            EXTRACT(\'year\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') AS Col1, 
                            EXTRACT(\'month\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') AS Col2, 
                            EXTRACT(\'day\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') AS Col3, 
                            MAX("ilm_ilm"."airtemperature_max") AS "airtemperature_max__max", 
                            MIN("ilm_ilm"."airtemperature_min") AS "airtemperature_min__min", 
                            AVG("ilm_ilm"."airtemperature") AS "airtemperature__avg", 
                            SUM("ilm_ilm"."precipitations") AS "precipitations__sum" FROM "ilm_ilm" 
                        WHERE 
                            "ilm_ilm"."timestamp" BETWEEN \'{year}-01-01T00:00:00+02:00\'::timestamptz AND \'{year}-12-31T23:59:59.999999+02:00\'::timestamptz 
                        GROUP BY 
                            EXTRACT(\'year\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\'), 
                            EXTRACT(\'month\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\'), 
                            EXTRACT(\'day\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') 
                        HAVING 
                            MIN("ilm_ilm"."airtemperature_min") <=  -30
                    ) 
                subquery
            """
            cur2.execute(subquery_below30)
            row = cur2.fetchone()
            days_below30 = row['count']

            subquery_above30 = f"""
            SELECT 
                COUNT(*) FROM 
                    (
                        SELECT 
                            EXTRACT(\'year\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') AS Col1, 
                            EXTRACT(\'month\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') AS Col2, 
                            EXTRACT(\'day\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') AS Col3, 
                            MAX("ilm_ilm"."airtemperature_max") AS "airtemperature_max__max", 
                            MIN("ilm_ilm"."airtemperature_min") AS "airtemperature_min__min", 
                            AVG("ilm_ilm"."airtemperature") AS "airtemperature__avg", 
                            SUM("ilm_ilm"."precipitations") AS "precipitations__sum" FROM "ilm_ilm" 
                        WHERE 
                            "ilm_ilm"."timestamp" BETWEEN \'{year}-01-01T00:00:00+02:00\'::timestamptz AND \'{year}-12-31T23:59:59.999999+02:00\'::timestamptz 
                        GROUP BY 
                            EXTRACT(\'year\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\'), 
                            EXTRACT(\'month\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\'), 
                            EXTRACT(\'day\' FROM "ilm_ilm"."timestamp" AT TIME ZONE \'Europe/Tallinn\') 
                        HAVING 
                            MAX("ilm_ilm"."airtemperature_max") >=  30
                    ) 
                subquery
            """
            cur2.execute(subquery_above30)
            row = cur2.fetchone()
            days_above30 = row['count']

            # print(obs_max, obs_min, days_below30, days_above30)

            cur2.close()

            days_above20 = 0
            days_below20 = 0

            years_top[year] = {
                'year_min': airtemperature_min__min,  # madalaim aasta jooksul mõõdetud õhutemperatuur
                'obs_min': obs_min,  # madalaima aasta jooksul mõõdetud õhutemperatuuri mõõtmise aeg
                'year_max': airtemperature_max__max,  # kõrgeim aasta jooksul mõõdetud õhutemperatuur
                'obs_max': obs_max,  # kõrgeima aasta jooksul mõõdetud õhutemperatuuri mõõtmise aeg
                'year_temp_avg': airtemperature__avg,
                'year_prec_sum': precipitations__sum,
                'days_below20': days_below20,
                'days_above20': days_above20,
                'days_below30': days_below30,
                'days_above30': days_above30
            }

            # järgmine rida:
            row = cur.fetchone()

        cur.close()
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    return row

def update_maxmin_rolling(path=''):
    BELOW20_END = 17 # Arktiline päev 09-17 Eesti aja järgi
    ABOVE20_END = 5  # Troopiline öö  21-05 Eesti aja järgi
    DAYNIGHT_PERIOD = 8
    conn = None
    try:
        params = config(path)
        conn = psycopg2.connect(**params)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        query = """
            DROP MATERIALIZED VIEW IF EXISTS public.ilm_ilm_rolling_8h;

            CREATE MATERIALIZED VIEW public.ilm_ilm_rolling_8h
            -- TABLESPACE pg_default
            AS
                SELECT *
                FROM
                    (SELECT
                        "ilm_ilm"."timestamp",
                        MIN("ilm_ilm"."airtemperature_min")
                            OVER
                                (
                                    ORDER BY
                                        "ilm_ilm"."timestamp" ASC
                                    ROWS BETWEEN %s-1 PRECEDING AND CURRENT ROW
                                ) AS "rolling_min",
                        MAX("ilm_ilm"."airtemperature_max")
                            OVER
                                (
                                    ORDER BY
                                        "ilm_ilm"."timestamp" ASC
                                    ROWS BETWEEN %s-1 PRECEDING AND CURRENT ROW
                                ) AS "rolling_max"
                        FROM "ilm_ilm"
                    ORDER BY "ilm_ilm"."timestamp" DESC) AS rolling
                WHERE (
                    "rolling"."rolling_min" > 20 AND
                    EXTRACT(hour FROM "rolling"."timestamp" AT TIME ZONE 'Europe/Tallinn') = %s
                ) OR (
                    "rolling"."rolling_max" < -20 AND
                    EXTRACT(hour FROM "rolling"."timestamp" AT TIME ZONE 'Europe/Tallinn') = %s
                )
                ORDER BY "rolling"."timestamp" DESC
            WITH DATA;

            ALTER TABLE public.ilm_ilm_rolling_8h
                OWNER TO kroonika;
                
            COMMIT;
            """
        cur.execute(query, (DAYNIGHT_PERIOD, DAYNIGHT_PERIOD, ABOVE20_END, BELOW20_END))

        query = """
            DROP MATERIALIZED VIEW IF EXISTS public.ilm_ilm_rolling_1y;

            CREATE MATERIALIZED VIEW public.ilm_ilm_rolling_1y
            -- TABLESPACE pg_default
            AS
             SELECT "rolling"."timestamp", "rolling"."rolling_avg_1y"
                FROM
                    (SELECT
                        "ilm_ilm"."timestamp",
                        AVG("ilm_ilm"."airtemperature")
                            OVER
                                (
                                    ORDER BY
                                        "ilm_ilm"."timestamp" ASC
                                    -- ROWS BETWEEN 365*24/2-1 PRECEDING AND 365*24/2 FOLLOWING
                                    ROWS BETWEEN 365*24 PRECEDING AND CURRENT ROW
                                ) AS "rolling_avg_1y" FROM "ilm_ilm"
                    ORDER BY
                        "ilm_ilm"."timestamp" DESC) AS rolling
                WHERE EXTRACT(hour FROM "rolling"."timestamp" AT TIME ZONE 'Europe/Tallinn')=12
            WITH DATA;

            ALTER TABLE public.ilm_ilm_rolling_1y
                OWNER TO kroonika;
                
            COMMIT;
        """
        cur.execute(query)

        query = """
            DROP MATERIALIZED VIEW IF EXISTS public.ilm_ilm_rolling_5y;

            CREATE MATERIALIZED VIEW public.ilm_ilm_rolling_5y
            -- TABLESPACE pg_default
            AS
             SELECT "rolling"."timestamp", "rolling"."rolling_avg_5y"
                FROM
                    (SELECT
                        "ilm_ilm"."timestamp",
                        AVG("ilm_ilm"."airtemperature")
                            OVER
                                (
                                    ORDER BY
                                        "ilm_ilm"."timestamp" ASC
                                    -- ROWS BETWEEN 5*365*24/2-1 PRECEDING AND 5*365*24/2 FOLLOWING
                                    ROWS BETWEEN 5*365*24 PRECEDING AND CURRENT ROW
                                ) AS "rolling_avg_5y" FROM "ilm_ilm"
                    ORDER BY
                        "ilm_ilm"."timestamp" DESC) AS rolling
                WHERE EXTRACT(hour FROM "rolling"."timestamp" AT TIME ZONE 'Europe/Tallinn')=12
            WITH DATA;

            ALTER TABLE public.ilm_ilm_rolling_5y
                OWNER TO kroonika;

            COMMIT;
        """
        cur.execute(query)

        query = """
            SELECT COUNT(*) FROM public.ilm_ilm_rolling_8h;
        """
        cur.execute(query)
        # print('8h:', cur.fetchone())

        query = """
            SELECT COUNT(*) FROM public.ilm_ilm_rolling_1y;
        """
        cur.execute(query)
        # print('1y:', cur.fetchone())

        query = """
            SELECT COUNT(*) FROM public.ilm_ilm_rolling_5y;
        """
        cur.execute(query)
        # print('5y:', cur.fetchone())
    except (Exception, psycopg2.DatabaseError) as error:
        print(error)
    finally:
        if conn is not None:
            conn.close()
    return

def update_lasthours(path, verbose=True, hours=72):
    now = datetime.now(timezone.utc)
    start = datetime(
        now.year,
        now.month,
        now.day,
        now.hour,
        tzinfo=timezone.utc
    )
    # Kontrollime 72 tunni andmete olemasolu, vajadusel lisame
    for hour in range(71, -1, -1): # Viimase 72 tunni andmed
        observation_time = start - timedelta(hours=hour)
        observation = check_observation_exists(observation_time, path)
        if not observation:
            ilm_observation_veebist = ilmaandmed_apist(observation_time)
            if ilm_observation_veebist:
                id = insert_new_observations(ilm_observation_veebist, path)
                if verbose:
                    print(f'{ilm_observation_veebist["timestamp"]} lisatud {id} {ilm_observation_veebist["airtemperature"]}')
            else:
                if verbose:
                    print(f'{observation_time} uuendamine ebaõnnestus')
        else:
            pass

def update_forecast_logs(path='', verbose=False):
    yAPI = YrnoAPI()
    y = yAPI.yrno_forecasts
    i = ilmateenistus_forecast()

    for forecast_hour in [6, 12, 24]: # Salvestame 6, 12, 24 h prognoosid
        now = datetime.now()
        fore_dt = datetime(now.year, now.month, now.day, now.hour) + timedelta(seconds=forecast_hour*3600)
        ref_dt = int(datetime.timestamp(fore_dt))

        # yr.no
        y_temp = None
        y_prec = None
        y_data = y['forecast'].get(str(ref_dt), None)
        if y_data:
            y_temp = y_data['temperature']
            y_prec = y_data['precipitation']

        # ilmateenistus.ee
        i_temp = None
        i_prec = None
        i_data = i['forecast'].get(str(ref_dt), None)
        if i_data:
            i_temp = i_data['temperature']
            i_prec = i_data['precipitation']

        line = ';'.join(
            [
                str(ref_dt),
                str(y_temp), str(y_prec),
                # str(o_temp), str(o_prec),
                '-', '-', # owm onecall out 2024 juuni
                str(i_temp), str(i_prec),
            ]
        )
        with open(f'logs/forecast_{forecast_hour}h.log', 'a') as f:
            f.write(line + '\n')

def make_observations_log(path=''):
    observations = get_observations(datetime.fromtimestamp(1593687600), path) # alates datetime.datetime(2020, 7, 2, 14, 0)
    if observations:
        with open('logs/observations.log', 'w') as f:
            for observation in observations:
                time = str(observation[0])
                temp = str(observation[1])
                prec = str(observation[2])
                line = ';'.join([time, temp, prec])
                f.write(line + '\n')

# def update_forecast_log_analyze():
#     from ilm.utils import forecast_log_analyze
#     path = Path(__file__).resolve().parent.parent
#     forecast_log_analyze.logs2bigdata(path)

# ei ole kasutusel teiste moodulite poolt
def calc_max_belowzero_periods(request):
    """
    Arvutab maksimum järjestikuste alla 0 kraadi perioodide pikkused
    """
    # Järjestikuste alla 0 kraadi perioodide pikkused päevade kaupa
    days_max_belowzero_qs = Ilm.objects\
        .order_by('timestamp')\
        .values('timestamp__year', 'timestamp__month', 'timestamp__day', 'airtemperature')
    belowzero_periods = list()
    current_period = {
        'start': None,
        'end': None,
        'length': 0
    }
    for day in days_max_belowzero_qs:
        if day['airtemperature'] and day['airtemperature'] < 0:
            if current_period['start'] is None:
                current_period['start'] = datetime(day['timestamp__year'], day['timestamp__month'], day['timestamp__day'])
            current_period['end'] = datetime(day['timestamp__year'], day['timestamp__month'], day['timestamp__day'])
            current_period['length'] += 1
        else:
            if current_period['length'] > 0:
                belowzero_periods.append(current_period)
                current_period = {
                    'start': None,
                    'end': None,
                    'length': 0
                }
    belowzero_periods.sort(key=lambda x: x['length'], reverse=True)
    for period in belowzero_periods[:10]:
        print(f"Periood: {period['start'].strftime('%Y-%m-%d')} - {period['end'].strftime('%Y-%m-%d')}, pikkus: {period['length']//24} päeva {period['length']%24} tundi")

# EPHEM_UTIL old

U_ARR = u'\N{UPWARDS ARROW}'
D_ARR = u'\N{DOWNWARDS ARROW}'
SUN = u'\N{WHITE SUN WITH RAYS}'
MOON_NEW = u'\N{FIRST QUARTER MOON}'
MOON_OLD = u'\N{LAST QUARTER MOON}'
DEGR = u'\N{DEGREE SIGN}'

tz_EE = pytz.timezone(pytz.country_timezones['ee'][0])
utc = pytz.utc

def to_local(ephem_date):
    date_utc = utc.localize(
        datetime.strptime(str(ephem_date), '%Y/%m/%d %H:%M:%S'),
        utc
    )
    return date_utc.astimezone(tz_EE)

def get_direction(angle):
    angle = int(angle)
    # directions = ['N', 'NW', 'W', 'SW', 'S', 'SE', 'E', 'NE']
    directions = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
    angle = (angle + 360) if (angle // 360) < 0 else angle
    return directions[angle // 45 % 8]

def get_observer(date_loc=datetime.now(tz=tz_EE)):
    LON, LAT, ELEV = '26:3:30.23', '57:46:13.08', 75
    date_utc = date_loc.astimezone(utc)
    observer = ephem.Observer()
    observer.lon = LON
    observer.lat = LAT
    observer.elevation = ELEV
    observer.date = date_utc
    return observer

def get_sun_data(date_loc=datetime.now(tz=tz_EE), observer=None):
    def sortbydate(e):
        return e['time']

    if observer is None:
        observer = get_observer(date_loc)
    s = ephem.Sun()
    s.compute(observer)
    events = [
            {'time': date_loc, 'event': 'current'},
            {'time': to_local(observer.next_rising(s)), 'event': 'sunrise'},
            {'time': to_local(observer.previous_rising(s)), 'event': 'sunrise'},
            {'time': to_local(observer.next_setting(s)), 'event': 'sunset'},
            {'time': to_local(observer.previous_setting(s)), 'event': 'sunset'}
        ]
    events.sort(key=sortbydate)
    return {
        'previousevent': events[1],
        'current': events[2],
        'nextevent': events[3]
    }

def get_sun_str(date_loc, observer=None):
    if not observer:
        observer = get_observer(date_loc)
    s = ephem.Sun()
    s.compute(observer)
    az, alt = s.az, s.alt
    # print(
    #     str(az).split(':')[0],
    #     get_direction(str(az).split(':')[0]),
    #     str(alt).split(':')[0],
    #     to_local(observer.next_rising(s)),
    #     # to_local(observer.previous_rising(s)),
    #     to_local(observer.next_setting(s)),
    #     # to_local(observer.previous_s(etting(s))
    # )
    if alt > 0:
        sun_string = f"{str(alt).split(':')[0]}{DEGR}@{str(az).split(':')[0]}{DEGR}({get_direction(str(az).split(':')[0])}) " +\
                     f"{D_ARR}{to_local(observer.next_setting(s)):%H:%M:%S}"
    else:
        sun_string = f"{U_ARR}{to_local(observer.next_rising(s)):%H:%M:%S}"
    # print(SUN, sun_string)
    sun_string = f'{SUN} {sun_string}'
    return sun_string

def get_moon_str(date_loc, observer=None):
    if not observer:
        observer = get_observer(date_loc)
    m = ephem.Moon()
    m.compute(observer)
    az, alt = m.az, m.alt
    # print(
    #     m.az,
    #     m.alt,
    #     m.phase,
    #     observer.next_rising(m),
    #     observer.previous_rising(m),
    #     observer.next_setting(m),
    #     observer.previous_setting(m)
    # )
    if alt > 0:
        moon_string = \
            f"{int(round(m.phase, 0))}% " +\
            f"{str(alt).split(':')[0]}{DEGR}" +\
            f"@{str(az).split(':')[0]}{DEGR}({get_direction(str(az).split(':')[0])}) " +\
            f"{D_ARR}{to_local(observer.next_setting(m)):%H:%M:%S}"
    else:
        moon_string = \
            f"{int(round(m.phase, 0))}% " + \
            f"{U_ARR}{to_local(observer.next_rising(m)):%H:%M:%S}"
    if ephem.next_full_moon(date_loc) < ephem.next_new_moon(date_loc):
        moon_symbol = MOON_NEW
    else:
        moon_symbol = MOON_OLD
    moon_string = f'{moon_symbol} {moon_string}'
    return moon_string

# tagastab tuple, kujul ('D|N', date_utc), D-day, N-night, date_utc-järgmise päikesetõusu kuupäev
def get_dayornight(date_loc, observer=None):
    if not observer:
        observer = get_observer(date_loc)
    s = ephem.Sun()
    s.compute(observer)
    alt, next_rizing = s.alt, observer.next_rising(s)
    daytime = 'day' if alt > 0 else 'night'
    # print(daytime, next_rizing)
    return daytime

def cache_frontpage():
    """tee ilm avalehe salvestus"""
    # uuendame ilmateenistuse prognoosi
    ilmateenistus_forecast()
    # teeme automaatse lehe laadimise
    factory = RequestFactory()
    # Create an instance of a GET request.
    request = factory.get('/')
    middleware = SessionMiddleware(lambda x: x)
    middleware.process_request(request)
    request.session.save()
    request.user = AnonymousUser()
    # views.get_mixed_ilmateade(request)


if __name__ == "__main__":
    ilmaandmed_apist(datetime(2022, 7, 16, 22), verbose=True)
    # ilmaandmed_veebist(datetime(2022, 7, 16, 23), verbose=True)
    # cache_frontpage()
    pass