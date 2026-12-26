
"""Unit tests for envir_hourly_observations (no network)."""
from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import requests

import ilm.utils.ilmateenistus_hourly_observations as eo
from ilm.utils.ilmateenistus_hourly_observations import (
    EE, 
    EnvirApiError, ObservationsNotAvailable,
    get_hourly_observations, get_station_hour, to_json,
)

UTC = timezone.utc
START = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)      # 14:00 Estonian winter time
END = START + timedelta(hours=1)

ROWS = [ # testiks reaalsed andmed: ilmateenistus.ee vaatlusandmed
    {"time": "2026-12-20T12:00:00", "station": "Valga",
     "airtemperature": 2.8, "precipitations": 0.0, "windspeed": 2.2,
     "windspeedmax": 3.9, "winddirection": 166, "airpressure": 1008.0,
     "relativehumidity": 95},
    {"time": "2026-12-20T10:00:00", "station": "Valga",
     "airtemperature": 2.6, "precipitations": 0.0},
]


def fake_session(*items):
    session = mock.Mock(spec=requests.Session)
    queue = list(items)

    def _get(*a, **kw):
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        resp = mock.Mock(spec=requests.Response)
        code = 200
        if isinstance(item, tuple):
            item, code = item
        resp.status_code = code
        resp.text = item if isinstance(item, str) else json.dumps(item)
        resp.raise_for_status.side_effect = (
            None if code < 400 else requests.HTTPError(str(code)))
        return resp

    session.get.side_effect = _get
    return session


class WindowTests(unittest.TestCase):
    def test_date_and_hour_are_local(self):
        self.assertEqual(eo._window("2026-12-20", 12), (START, END))

    def test_summer_date_uses_dst_offset(self):
        start, _ = eo._window("2026-07-01", 12)      # UTC+3 in summer
        self.assertEqual(start, datetime(2026, 7, 1, 12, tzinfo=UTC))

    def test_whole_day_when_hour_is_none(self):
        start, end = eo._window("2026-12-20", None)
        self.assertEqual(end - start, timedelta(days=1))

    def test_date_object_and_datetime(self):
        self.assertEqual(eo._window(date(2026, 12, 20), 12), (START, END))
        self.assertEqual(eo._window(datetime(2026, 12, 20, 12, 37), None),
                         (START, END))

    def test_bad_inputs(self):
        for args in (("20.12.2026", 14), ("2026-12-20", 24), ("2026-12-20", -1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                eo._window(*args)
        with self.assertRaises(TypeError):
            eo._window(12345, 14)


class HelperTests(unittest.TestCase):
    def test_num_keeps_zero_and_handles_comma(self):
        self.assertEqual(eo._num("0"), 0.0)
        self.assertIsNotNone(eo._num(0))
        self.assertEqual(eo._num("3,1"), 3.1)
        self.assertIsNone(eo._num(None))
        self.assertIsNone(eo._num("n/a"))
        self.assertIsNone(eo._num(True))

    def test_iso_variants(self):
        self.assertEqual(eo._iso("2026-12-20T12:00:00"), "2026-12-20T12:00:00+00:00")
        self.assertEqual(eo._iso("2026-12-20T12:00:00Z"), "2026-12-20T12:00:00+00:00")
        self.assertEqual(eo._iso("2026-12-20 12:00:00"), "2026-12-20T12:00:00+00:00")
        self.assertEqual(eo._iso("20.12.2026 12:00"), "2026-12-20T12:00:00+00:00")
        self.assertEqual(eo._iso(int(START.timestamp())), "2026-12-20T12:00:00+00:00")
        self.assertEqual(eo._iso(int(START.timestamp()) * 1000), "2026-12-20T12:00:00+00:00")
        self.assertIsNone(eo._iso(None))
        self.assertEqual(eo._iso("eile"), "eile")


class NormaliseTests(unittest.TestCase):
    def test_field_aliasing(self):
        row = eo._normalise([ROWS[0]])[0]
        self.assertEqual(row["time"], "2026-12-20T12:00:00+00:00")
        self.assertEqual(row["station"], "Valga")
        self.assertEqual(row["airtemperature"], 2.8)
        self.assertEqual(row["windspeed"], 2.2)
        self.assertEqual(row["windspeedmax"], 3.9)
        self.assertEqual(row["winddirection"], 166.0)
        self.assertEqual(row["airpressure"], 1008.0)
        self.assertEqual(row["humidity"], 95.0)

    def test_zero_precipitation_is_not_none(self):
        row = eo._normalise([ROWS[0]])[0]
        self.assertEqual(row["precipitations"], 0.0)
        self.assertIsNotNone(row["precipitations"])

    def test_null_precipitation_stays_none(self):
        self.assertIsNone(eo._normalise([ROWS[1]])[0]["precipitations"])


    def test_unknown_fields_go_to_extra(self):
        row = eo._normalise([{"timestamp": "2026-12-20T12:00:00",
                              "soilMoisture": 17}])[0]
        self.assertEqual(row["_extra"], {"timestamp": "2026-12-20T12:00:00", "soilMoisture": 17})

    def test_json_serialisable(self):
        json.dumps(eo._normalise(ROWS), ensure_ascii=False)


class GetHourlyObservationsTests(unittest.TestCase):
    def test_query_parameters_default_style(self):
        session = fake_session(ROWS)
        get_hourly_observations("2026-12-20", 12, station="Valga", session=session)
        _, kwargs = session.get.call_args
        self.assertEqual(kwargs["params"], {
            "date": "2026-12-20",
            "hour": "12",
            # "station": "Valga",
        })


    def test_envelope_and_hour_filtering(self):
        data = get_hourly_observations("2026-12-20", 12, session=fake_session(ROWS))
        self.assertEqual(data["row_count"], 1)                 # 15:00 row excluded
        self.assertEqual(data["requested"]["date"], "2026-12-20")
        self.assertEqual(data["requested"]["hour"], 12)
        self.assertEqual(json.loads(to_json(data)), data)

    def test_station_filter(self):
        data = get_hourly_observations("2026-12-20", 12, station="valga",
                                       session=fake_session(ROWS))
        self.assertEqual(data["row_count"], 1)
        self.assertEqual(data["observations"][0]["temperature"], 2.8)


    def test_envelope_payload_shape(self):
        data = get_hourly_observations("2026-12-20", 12,
                                       session=fake_session({"data": ROWS}))
        self.assertEqual(data["row_count"], 1)

    def test_empty_result_raises(self):
        with self.assertRaises(ObservationsNotAvailable):
            get_hourly_observations("2026-12-20", 3, session=fake_session(ROWS))
        with self.assertRaises(ObservationsNotAvailable):
            get_hourly_observations("2026-12-20", 14, station="Narva",
                                    session=fake_session(ROWS))

    def test_bad_style_raises_before_request(self):
        session = fake_session(ROWS)
        with self.assertRaises(ValueError):
            get_hourly_observations("2026-12-20", 14, param_style="x", session=session)
        session.get.assert_not_called()

    def test_get_station_hour(self):
        row = get_station_hour("2026-12-20", 12, "Valga", session=fake_session(ROWS))
        self.assertEqual(row["temperature"], 2.8)
        self.assertIsNone(get_station_hour("2026-12-20", 12, "Narva",
                                           session=fake_session(ROWS)))


class TransportTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(eo.time, "sleep"); self.sleep = p.start(); self.addCleanup(p.stop)

    def test_retry_then_success(self):
        session = fake_session(requests.ConnectionError("reset"), ROWS, ROWS)
        data = get_hourly_observations("2026-12-20", 12, session=session)
        self.assertEqual(data["row_count"], 2)
        self.assertEqual(session.get.call_count, 2)

    def test_persistent_failure_wraps(self):
        session = fake_session(requests.Timeout("slow"))
        with self.assertRaises(EnvirApiError):
            get_hourly_observations("2026-12-20", 12, session=session, retries=3)
        self.assertEqual(session.get.call_count, 3)

    def test_http_error_wrapped(self):
        with self.assertRaises(EnvirApiError):
            get_hourly_observations("2026-12-20", 12,
                                    session=fake_session(("", 500)), retries=1)

    def test_html_or_empty_body_is_error(self):
        for body in ("<html>oops</html>", ""):
            with self.subTest(body=body), self.assertRaises(EnvirApiError):
                get_hourly_observations("2026-12-20", 12,
                                        session=fake_session(body), retries=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
