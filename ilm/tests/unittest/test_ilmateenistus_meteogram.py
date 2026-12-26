
"""Unit tests for ilmateenistus_meteogram.

No network access is used: the HTTP layer is injected via the ``session``
parameter of ``get_meteogram`` (or patched), so the tests are fast and
deterministic and can run in CI / Lambda build pipelines.

    python -m unittest test_ilmateenistus_meteogram -v
"""

from __future__ import annotations

import json
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from unittest import mock

import requests

from ilm.utils import ilmateenistus_meteogram as im
from ilm.utils.ilmateenistus_meteogram import (
    IlmateenistusError,
    forecast_at,
    get_meteogram,
)

UTC = timezone.utc
EET = timezone(timedelta(hours=2))          # Estonian winter time, as the endpoint emits

# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
XML_PAYLOAD = """<?xml version="1.0" encoding="UTF-8"?>
<forecast name="Valga">
 <tabular>
  <time from="2026-12-26 11:00:00" to="2026-12-26 12:00:00">
   <phenomen et="Vähene vihm" en="Light rain" class="LightRain"/>
   <precipitation value="0.2"/>
   <windDirection deg="215"/>
   <windSpeed mps="3.1"/>
   <windGust mps="6.0"/>
   <temperature value="1.4"/>
   <pressure value="1011"/>
   <humidity value="92"/>
  </time>
  <time from="2026-12-26 12:00:00" to="2026-12-26 13:00:00">
   <phenomen et="Pilvine" en="Cloudy" class="Cloudy"/>
   <precipitation value="0"/>
   <windSpeed mps="2,6"/>
   <temperature value="-2.0"/>
  </time>
 </tabular>
</forecast>"""

JSON_PAYLOAD = json.dumps({
    "location": "Valga",
    "forecast": {
        "tabular": {
            "time": [
                {
                    "@attributes": {"from": "2026-12-26T11:00:00", "to": "2026-12-26T12:00:00"},
                    "phenomen": {"@attributes": {"et": "Vähene vihm", "class": "LightRain"}},
                    "precipitation": {"@attributes": {"value": "0.2"}},
                    "windSpeed": {"@attributes": {"mps": "3.1"}},
                    "temperature": {"@attributes": {"value": "1.4"}},
                }
            ]
        }
    },
})

SINGLE_TIME_XML = """<forecast>
 <tabular>
  <time from="2026-12-26 11:00:00">
   <temperature value="1.4"/>
  </time>
 </tabular>
</forecast>"""


def fake_session(*responses, url="https://example.invalid/meteogram.php"):
    """Session double: each call to .get() yields the next item.

    An item may be a (status_text) string -> 200 response with that body,
    or an Exception instance -> raised from .get().
    """
    session = mock.Mock(spec=requests.Session)
    queue = list(responses)

    def _get(*args, **kwargs):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        resp = mock.Mock(spec=requests.Response)
        resp.text = item
        resp.url = url
        resp.raise_for_status.return_value = None
        return resp

    session.get.side_effect = _get
    return session


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
class NumTests(unittest.TestCase):
    def test_parses_dot_and_comma_decimals(self):
        self.assertEqual(im._num("3.1"), 3.1)
        self.assertEqual(im._num("3,1"), 3.1)          # endpoint sometimes uses ET locale
        self.assertEqual(im._num(-2), -2.0)

    def test_returns_none_for_junk(self):
        for value in (None, "", "n/a", {}, "--"):
            with self.subTest(value=value):
                self.assertIsNone(im._num(value))

    def test_zero_is_preserved_not_swallowed(self):
        # critical for the false-zero precipitation penalty: 0.0 must not become None
        self.assertEqual(im._num("0"), 0.0)
        self.assertIsNotNone(im._num("0"))


class IsoTests(unittest.TestCase):
    def test_naive_timestamp_is_treated_as_estonian_local_time(self):
        self.assertEqual(im._iso("2026-12-26 11:00:00"), "2026-12-26T09:00:00+00:00")

    def test_iso_with_zone_is_converted_to_utc(self):
        self.assertEqual(im._iso("2026-12-26T11:00:00Z"), "2026-12-26T11:00:00+00:00")
        self.assertEqual(im._iso("2026-12-26T11:00:00+02:00"), "2026-12-26T09:00:00+00:00")

    def test_unix_epoch_seconds(self):
        self.assertEqual(im._iso("1798272000"), "2026-12-26T08:00:00+00:00")

    def test_empty_values_give_none(self):
        self.assertIsNone(im._iso(None))
        self.assertIsNone(im._iso(""))

    def test_unparseable_value_is_passed_through(self):
        self.assertEqual(im._iso("eile"), "eile")


class AttrTests(unittest.TestCase):
    def test_reads_first_present_key(self):
        node = {"@attributes": {"en": "Light rain", "et": "Vähene vihm"}}
        self.assertEqual(im._attr(node, "et", "en"), "Vähene vihm")
        self.assertEqual(im._attr(node, "xx", "en"), "Light rain")

    def test_missing_key_gives_none(self):
        self.assertIsNone(im._attr({"@attributes": {"a": "1"}}, "b"))

    def test_empty_string_counts_as_missing(self):
        self.assertEqual(im._attr({"@attributes": {"et": "", "en": "Cloudy"}}, "et", "en"), "Cloudy")

    def test_non_dict_node_returned_as_is(self):
        self.assertEqual(im._attr("plain", "value"), "plain")


class XmlToDictTests(unittest.TestCase):
    def test_attributes_and_repeated_children(self):
        node = im._xml_to_dict(ET.fromstring(XML_PAYLOAD))
        self.assertEqual(node["@attributes"]["name"], "Valga")
        self.assertIsInstance(node["tabular"]["time"], list)
        self.assertEqual(len(node["tabular"]["time"]), 2)

    def test_single_child_is_not_a_list(self):
        node = im._xml_to_dict(ET.fromstring(SINGLE_TIME_XML))
        self.assertIsInstance(node["tabular"]["time"], dict)

    def test_text_node(self):
        self.assertEqual(im._xml_to_dict(ET.fromstring("<a>x</a>")), {"#text": "x"})


# --------------------------------------------------------------------------- #
# normalisation
# --------------------------------------------------------------------------- #
class NormaliseTests(unittest.TestCase):
    def setUp(self):
        self.rows = im._normalise({"forecast": im._xml_to_dict(ET.fromstring(XML_PAYLOAD))})

    def test_row_count_and_order(self):
        self.assertEqual(len(self.rows), 2)
        self.assertLess(self.rows[0]["time"], self.rows[1]["time"])

    def test_all_fields_of_first_row(self):
        self.assertEqual(self.rows[0], {
            "time": "2026-12-26T09:00:00+00:00",
            "time_to": "2026-12-26T10:00:00+00:00",
            "temperature": 1.4,
            "precipitation": 0.2,
            "wind_speed": 3.1,
            "wind_gust": 6.0,
            "wind_direction": 215.0,
            "pressure": 1011.0,
            "humidity": 92.0,
            "phenomenon": "Vähene vihm",
            "phenomenon_class": "LightRain",
        })

    def test_missing_nodes_become_none_and_negative_temps_survive(self):
        second = self.rows[1]
        self.assertEqual(second["temperature"], -2.0)
        self.assertEqual(second["wind_speed"], 2.6)        # comma decimal
        self.assertIsNone(second["pressure"])
        self.assertIsNone(second["humidity"])
        self.assertIsNone(second["wind_direction"])

    def test_gust_falls_back_to_wind_speed_when_absent(self):
        # documented behaviour; change here if you switch the fallback off
        self.assertEqual(self.rows[1]["wind_gust"], self.rows[1]["wind_speed"])

    def test_result_is_json_serialisable(self):
        json.dumps(self.rows, ensure_ascii=False)

    def test_empty_payload_gives_empty_list(self):
        self.assertEqual(im._normalise({}), [])
        self.assertEqual(im._normalise({"forecast": {}}), [])

    def test_alternative_wrapper_shapes_are_found(self):
        row = {"@attributes": {"from": "2026-12-26 11:00:00"},
               "temperature": {"@attributes": {"value": "1.4"}}}
        for payload in ({"forecast": {"time": row}},
                        {"tabular": {"time": [row]}},
                        {"timeseries": [row]},
                        {"hourly": [row]},
                        {"data": [row]}):
            with self.subTest(payload=list(payload)[0]):
                self.assertEqual(len(im._normalise(payload)), 1)

    def test_non_dict_items_are_skipped(self):
        self.assertEqual(im._normalise({"data": ["junk", None, 3]}), [])


# --------------------------------------------------------------------------- #
# payload dispatch
# --------------------------------------------------------------------------- #
class ParsePayloadTests(unittest.TestCase):
    @staticmethod
    def _resp(text):
        resp = mock.Mock(spec=requests.Response)
        resp.text = text
        return resp

    def test_json_body(self):
        self.assertEqual(im._parse_payload(self._resp('{"a": 1}')), {"a": 1})

    def test_xml_body(self):
        payload = im._parse_payload(self._resp(XML_PAYLOAD))
        self.assertIn("tabular", payload["forecast"])

    def test_leading_whitespace_is_tolerated(self):
        self.assertEqual(im._parse_payload(self._resp('\n\n  {"a": 1}')), {"a": 1})

    def test_empty_xml_without_rows_raises(self):
        with self.assertRaises(IlmateenistusError):
            im._parse_payload(self._resp("<forecast><tabular/></forecast>"))

    def test_malformed_xml_raises(self):
        with self.assertRaises(IlmateenistusError):
            im._parse_payload(self._resp("<forecast><tabular>"))

    def test_html_error_page_raises(self):
        with self.assertRaises(IlmateenistusError):
            im._parse_payload(self._resp("<html><body>502</body></html>"))

    def test_php_fatal_error_raises(self):
        with self.assertRaises(IlmateenistusError):
            im._parse_payload(self._resp("Fatal error: something in meteogram.php"))


# --------------------------------------------------------------------------- #
# get_meteogram
# --------------------------------------------------------------------------- #
class GetMeteogramTests(unittest.TestCase):
    def test_requires_coordinates_or_location_id(self):
        with self.assertRaises(ValueError):
            get_meteogram()
        with self.assertRaises(ValueError):
            get_meteogram(lat=57.7776)

    def test_coordinate_request_parameters(self):
        session = fake_session(XML_PAYLOAD)
        get_meteogram(57.7776, 26.0319, session=session)
        _, kwargs = session.get.call_args
        self.assertEqual(kwargs["params"], {"lang": "et", "coordinates": "57.77760,26.03190"})
        self.assertIn("Referer", kwargs["headers"])
        self.assertEqual(kwargs["timeout"], 10.0)

    def test_location_id_request_parameters(self):
        session = fake_session(XML_PAYLOAD)
        get_meteogram(location_id=483, lang="en", session=session)
        _, kwargs = session.get.call_args
        self.assertEqual(kwargs["params"], {"lang": "en", "locationId": 483})
        self.assertNotIn("coordinates", kwargs["params"])

    def test_envelope_structure(self):
        session = fake_session(XML_PAYLOAD)
        data = get_meteogram(57.7776, 26.0319, session=session)

        self.assertEqual(data["source"], "ilmateenistus")
        self.assertEqual(data["location"],
                         {"lat": 57.7776, "lon": 26.0319, "location_id": None, "name": "Valga"})
        self.assertEqual(len(data["forecast"]), 2)
        self.assertEqual(data["url"], "https://example.invalid/meteogram.php")
        # retrieved_at must be a parseable, timezone-aware UTC stamp
        retrieved = datetime.fromisoformat(data["retrieved_at"])
        self.assertEqual(retrieved.utcoffset(), timedelta(0))

    def test_json_endpoint_variant(self):
        data = get_meteogram(57.7776, 26.0319, session=fake_session(JSON_PAYLOAD))
        self.assertEqual(data["location"]["name"], "Valga")
        self.assertEqual(data["forecast"][0]["temperature"], 1.4)

    def test_raw_returns_upstream_payload_untouched(self):
        raw = get_meteogram(57.7776, 26.0319, session=fake_session(JSON_PAYLOAD), raw=True)
        self.assertEqual(raw, json.loads(JSON_PAYLOAD))
        self.assertNotIn("retrieved_at", raw)

    def test_whole_envelope_is_json_serialisable(self):
        data = get_meteogram(57.7776, 26.0319, session=fake_session(XML_PAYLOAD))
        self.assertEqual(json.loads(json.dumps(data, ensure_ascii=False)), data)


class RetryTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(im.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_recovers_after_transient_failure(self):
        session = fake_session(requests.ConnectionError("reset"), XML_PAYLOAD)
        data = get_meteogram(57.7776, 26.0319, session=session)
        self.assertEqual(len(data["forecast"]), 2)
        self.assertEqual(session.get.call_count, 2)
        self.sleep.assert_called_once()                     # no sleep after the success

    def test_gives_up_after_retries_and_wraps_error(self):
        session = fake_session(*[requests.Timeout("slow")] * 3)
        with self.assertRaises(IlmateenistusError) as ctx:
            get_meteogram(57.7776, 26.0319, session=session, retries=3)
        self.assertEqual(session.get.call_count, 3)
        self.assertIn("3 attempts", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, requests.Timeout)

    def test_bad_payload_is_retried_too(self):
        session = fake_session("<html><body>502 Bad Gateway</body></html>", XML_PAYLOAD)
        data = get_meteogram(57.7776, 26.0319, session=session)
        self.assertEqual(len(data["forecast"]), 2)

    def test_http_error_propagates_as_ilmateenistus_error(self):
        session = mock.Mock(spec=requests.Session)
        resp = mock.Mock(spec=requests.Response)
        resp.raise_for_status.side_effect = requests.HTTPError("503")
        session.get.return_value = resp
        with self.assertRaises(IlmateenistusError):
            get_meteogram(57.7776, 26.0319, session=session, retries=2)

    def test_single_attempt_does_not_sleep(self):
        session = fake_session(requests.ConnectionError("reset"))
        with self.assertRaises(IlmateenistusError):
            get_meteogram(57.7776, 26.0319, session=session, retries=1)
        self.sleep.assert_not_called()


# --------------------------------------------------------------------------- #
# forecast_at - the bit the quality scoring depends on
# --------------------------------------------------------------------------- #
class ForecastAtTests(unittest.TestCase):
    def setUp(self):
        base = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
        self.base = base
        self.data = {"forecast": [
            {"time": (base + timedelta(hours=h)).isoformat(), "temperature": float(h)}
            for h in range(0, 49)
        ]}

    def test_picks_exact_hour_for_each_window(self):
        for hours in (6, 12, 24):
            with self.subTest(hours=hours):
                row = forecast_at(self.data, hours, base=self.base)
                self.assertEqual(row["temperature"], float(hours))

    def test_picks_nearest_when_target_falls_between_rows(self):
        base = self.base + timedelta(minutes=40)
        row = forecast_at(self.data, 6, base=base)          # target 06:40 -> 07:00 row
        self.assertEqual(row["temperature"], 7.0)

    def test_rows_without_time_are_ignored(self):
        data = {"forecast": [{"time": None, "temperature": 99.0}] + self.data["forecast"]}
        self.assertEqual(forecast_at(data, 6, base=self.base)["temperature"], 6.0)

    def test_empty_or_missing_forecast_returns_none(self):
        self.assertIsNone(forecast_at({"forecast": []}, 6))
        self.assertIsNone(forecast_at({}, 6))
        self.assertIsNone(forecast_at({"forecast": [{"time": None}]}, 6))

    def test_target_beyond_horizon_returns_last_row(self):
        row = forecast_at(self.data, 72, base=self.base)
        self.assertEqual(row["temperature"], 48.0)

    def test_default_base_is_now(self):
        now = datetime.now(UTC).replace(microsecond=0)
        data = {"forecast": [
            {"time": (now + timedelta(hours=h)).isoformat(), "temperature": float(h)}
            for h in (0, 6, 12)
        ]}
        self.assertEqual(forecast_at(data, 6)["temperature"], 6.0)


# --------------------------------------------------------------------------- #
# end-to-end sanity for the collector use case
# --------------------------------------------------------------------------- #
class CollectorIntegrationTests(unittest.TestCase):
    def test_fetch_then_score_three_windows(self):
        base = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
        times = "".join(
            f'<time from="{(base + timedelta(hours=h)).astimezone(EET):%Y-%m-%d %H:%M:%S}">'
            f'<temperature value="{h / 10:.1f}"/><precipitation value="0"/></time>'
            for h in range(0, 25)
        )
        session = fake_session(f"<forecast><tabular>{times}</tabular></forecast>")
        data = get_meteogram(57.7776, 26.0319, session=session)

        for hours in (6, 12, 24):
            with self.subTest(hours=hours):
                row = forecast_at(data, hours, base=base)
                self.assertEqual(row["time"], (base + timedelta(hours=hours)).isoformat())
                self.assertAlmostEqual(row["temperature"], hours / 10)
                self.assertEqual(row["precipitation"], 0.0)   # not None -> false-zero rule applies


if __name__ == "__main__":
    unittest.main(verbosity=2)
