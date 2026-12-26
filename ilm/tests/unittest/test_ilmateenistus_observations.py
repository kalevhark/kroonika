
"""Unit tests for ilmateenistus_observations (no network)."""
from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import requests

import ilm.utils.ilmateenistus_observations as io_
from ilm.utils.ilmateenistus_observations import (
    EET, IlmateenistusError, ObservationsNotAvailable,
    get_observations, get_station, to_json,
)

UTC = timezone.utc
TARGET = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)      # = 14:00 Estonian time


def xml_for(ts: datetime, *, temp="-1.4", precip="0.0") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<observations timestamp="{int(ts.timestamp())}">
 <station>
  <name>Valga</name><wmocode>26249</wmocode>
  <longitude>26.0319</longitude><latitude>57.7776</latitude>
  <phenomenon>Light snowfall</phenomenon>
  <precipitations>{precip}</precipitations>
  <airpressure>1011.2</airpressure><relativehumidity>92</relativehumidity>
  <airtemperature>{temp}</airtemperature>
  <winddirection>215</winddirection><windspeed>3,1</windspeed><windspeedmax>6.0</windspeedmax>
 </station>
 <station>
  <name>Tartu-Tõravere</name><wmocode>26242</wmocode>
  <airtemperature>-3.0</airtemperature><precipitations></precipitations>
  <windspeed>-</windspeed><uvindex>0.1</uvindex>
 </station>
</observations>"""


def fake_session(*items, status=200):
    session = mock.Mock(spec=requests.Session)
    queue = list(items)

    def _get(*a, **kw):
        item = queue.pop(0) if queue else queue
        if isinstance(item, Exception):
            raise item
        resp = mock.Mock(spec=requests.Response)
        if isinstance(item, tuple):
            item, code = item
        else:
            code = status
        resp.status_code = code
        resp.text = item or ""
        resp.raise_for_status.side_effect = (
            None if code < 400 else requests.HTTPError(str(code))
        )
        return resp

    session.get.side_effect = _get
    return session


class ParseTests(unittest.TestCase):
    def test_timestamp_and_rows(self):
        observed, rows = io_._parse_observations(xml_for(TARGET))
        self.assertEqual(observed, TARGET)
        self.assertEqual(len(rows), 2)

    def test_field_mapping_and_casting(self):
        _, rows = io_._parse_observations(xml_for(TARGET))
        self.assertEqual(rows[0]["name"], "Valga")
        self.assertEqual(rows[0]["temperature"], -1.4)
        self.assertEqual(rows[0]["wind_speed"], 3.1)        # comma decimal
        self.assertEqual(rows[0]["wind_gust"], 6.0)
        self.assertEqual(rows[0]["lat"], 57.7776)
        self.assertEqual(rows[0]["phenomenon"], "Light snowfall")

    def test_zero_precipitation_survives(self):
        _, rows = io_._parse_observations(xml_for(TARGET, precip="0.0"))
        self.assertEqual(rows[0]["precipitation"], 0.0)
        self.assertIsNotNone(rows[0]["precipitation"])

    def test_empty_and_dash_become_none(self):
        _, rows = io_._parse_observations(xml_for(TARGET))
        self.assertIsNone(rows[1]["precipitation"])
        self.assertIsNone(rows[1]["wind_speed"])
        self.assertIsNone(rows[1]["pressure"])

    def test_bytes_payload(self):
        observed, _ = io_._parse_observations(xml_for(TARGET).encode("utf-8"))
        self.assertEqual(observed, TARGET)

    def test_html_malformed_and_empty(self):
        for bad in ("<html><body>502</body></html>", "<observations>", "<observations/>"):
            with self.subTest(bad=bad[:20]), self.assertRaises(IlmateenistusError):
                io_._parse_observations(bad)


class GetObservationsTests(unittest.TestCase):
    def test_snapshot_filename_param(self):
        session = fake_session(xml_for(TARGET))
        get_observations(14, session=session, allow_live=False)
        _, kwargs = session.get.call_args
        self.assertEqual(kwargs["params"],
                         {"filename": f"observations-{int(TARGET.timestamp())}.xml"})

    def test_envelope(self):
        data = get_observations(14,
                                session=fake_session(xml_for(TARGET)), allow_live=False)
        self.assertEqual(data["endpoint"], "snapshot")
        self.assertEqual(data["observed_at"], "2026-12-20T12:00:00+00:00")
        self.assertEqual(data["station_count"], 2)
        self.assertEqual(json.loads(to_json(data)), data)

    def test_station_filter_by_name_and_wmo(self):
        for wanted in ("valga", "Valga", "26249"):
            with self.subTest(wanted=wanted):
                data = get_observations(14, station=wanted,
                                        session=fake_session(xml_for(TARGET)),
                                        allow_live=False)
                self.assertEqual([s["name"] for s in data["stations"]], ["Valga"])

    def test_station_filter_list(self):
        data = get_observations(14, station=["Valga", "Tartu-Tõravere"],
                                session=fake_session(xml_for(TARGET)), allow_live=False)
        self.assertEqual(data["station_count"], 2)

    def test_unknown_station_gives_empty_list_not_error(self):
        data = get_observations(14, station="Narva",
                                session=fake_session(xml_for(TARGET)), allow_live=False)
        self.assertEqual(data["stations"], [])
    

class RetryTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(io_.time, "sleep"); self.sleep = p.start(); self.addCleanup(p.stop)

    def test_transient_error_then_success(self):
        session = fake_session(requests.ConnectionError("reset"), xml_for(TARGET))
        data = get_observations(14, session=session, allow_live=False)
        self.assertEqual(data["station_count"], 2)
        self.assertEqual(session.get.call_count, 2)

    def test_persistent_failure(self):
        session = fake_session(*[requests.Timeout("slow")] * 3)
        with self.assertRaises(ObservationsNotAvailable):
            get_observations(14, session=session)
        self.assertEqual(session.get.call_count, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
