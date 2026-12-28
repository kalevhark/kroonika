from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import ephem


def sun_times(day: date | str) -> dict[str, dict[str, str | int]]:
    """Return dawn, sunrise, sunset, and dusk for a local date in Valga.

    Each event has a local ISO 8601 time and a Unix timestamp in milliseconds.
    Dawn and dusk refer to civil twilight (Sun's center 6° below the horizon).
    """
    if isinstance(day, str):
        day = date.fromisoformat(day)

    local_tz = ZoneInfo("Europe/Tallinn")
    midnight = datetime.combine(day, time.min, tzinfo=local_tz)

    observer = ephem.Observer()
    observer.lat = "57.77781"
    observer.lon = "26.04730"
    observer.date = midnight.astimezone(timezone.utc)
    observer.pressure = 0
    sun = ephem.Sun()

    observer.horizon = "-6"
    dawn = observer.next_rising(sun, use_center=True)
    dusk = observer.next_setting(sun, use_center=True)

    observer.horizon = "-0:34"
    sunrise = observer.next_rising(sun)
    sunset = observer.next_setting(sun)

    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)

    def format_event(event: ephem.Date) -> dict[str, str | int]:
        utc = event.datetime().replace(tzinfo=timezone.utc)
        return {
            "local_time": utc.astimezone(local_tz).isoformat(timespec="milliseconds"),
            "timestamp_ms": (utc - epoch) // timedelta(milliseconds=1),
        }

    return {
        "dawn": format_event(dawn),
        "sunrise": format_event(sunrise),
        "sunset": format_event(sunset),
        "dusk": format_event(dusk),
    }

from datetime import datetime
from zoneinfo import ZoneInfo


def day_or_night(when: datetime) -> str:
    """Return 'day' or 'night' for the given datetime in Valga, Estonia."""
    valga_tz = ZoneInfo("Europe/Tallinn")
    local = (
        when.replace(tzinfo=valga_tz)
        if when.tzinfo is None
        else when.astimezone(valga_tz)
    )

    events = sun_times(local.date())
    sunrise = datetime.fromisoformat(events["sunrise"]["local_time"])
    sunset = datetime.fromisoformat(events["sunset"]["local_time"])

    return "day" if sunrise <= local < sunset else "night"

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

VALGA_TZ = ZoneInfo("Europe/Tallinn")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
ONE_MS = timedelta(milliseconds=1)

BAND_COLORS = {
    "nighttime": "rgba(45, 55, 95, 0.18)",
    "dawn":      "rgba(245, 160, 75, 0.18)",
    "daytime":   "rgba(255, 220, 100, 0.10)",
    "dusk":      "rgba(245, 160, 75, 0.18)",
}

# Each solar event marks the beginning of a new phase.
PHASE_AFTER = {
    "dawn":    "dawn",
    "sunrise": "daytime",
    "sunset":  "dusk",
    "dusk":    "nighttime",
}


def plot_bands(when: datetime) -> list[dict]:
    """Return Valga solar bands from 24 hours before when to 48 hours after.

    A naive datetime is interpreted as Valga local time.
    """
    if when.tzinfo is None:
        when = when.replace(tzinfo=VALGA_TZ)

    # Use UTC for elapsed hours, including across daylight-saving changes.
    center = when.astimezone(timezone.utc)
    start = center - timedelta(hours=24)
    end = center + timedelta(hours=48)
    start_ms = (start - EPOCH) // ONE_MS
    end_ms = (end - EPOCH) // ONE_MS

    # Include the preceding local day so we know the phase at the left edge.
    day = start.astimezone(VALGA_TZ).date() - timedelta(days=1)
    last_day = end.astimezone(VALGA_TZ).date()
    transitions = []

    while day <= last_day:
        events = sun_times(day)
        for event, phase in PHASE_AFTER.items():
            transitions.append((events[event]["timestamp_ms"], phase))
        day += timedelta(days=1)

    def band(left: int, right: int, phase: str) -> dict:
        return {
            "from": left,
            "to": right,
            "className": phase,
            "color": BAND_COLORS[phase],
        }

    bands = []
    cursor = start_ms
    phase = "nighttime"

    for at, next_phase in sorted(transitions):
        if at <= start_ms:
            phase = next_phase
            continue
        if at >= end_ms:
            break
        bands.append(band(cursor, at, phase))
        cursor, phase = at, next_phase

    bands.append(band(cursor, end_ms, phase))
    return bands


if __name__ == "__main__":
    # Events in one day
    events = sun_times("2026-12-28")
    print(events["sunrise"]["local_time"])    # Local time with UTC offset
    print(events["sunrise"]["timestamp_ms"])  # Integer Unix timestamp in milliseconds
    # Day or night?
    print(day_or_night(datetime(2026, 6, 21, 12, 0)))  # "day"
    print(day_or_night(datetime(2026, 6, 21, 0, 0)))   # "night"
    # plotband for nighttime dusk/dawn, daytime
    plot_bands_set = plot_bands(datetime.now(VALGA_TZ))
    print(plot_bands_set)
    chart_options = {
        "time": {"timezone": "Europe/Tallinn"},
        "xAxis": {
            "type": "datetime",
            "min": plot_bands[0]["from"],
            "max": plot_bands[-1]["to"],
            "plotBands": plot_bands,
        },
    }


