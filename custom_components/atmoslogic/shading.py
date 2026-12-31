"""Where the sun is, and which windows it reaches.

Pure calculations: nothing here depends on Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
import math

from .drying import solar_angles

DIRECTIONS: dict[str, float] = {
    "north": 0,
    "north_east": 45,
    "east": 90,
    "south_east": 135,
    "south": 180,
    "south_west": 225,
    "west": 270,
    "north_west": 315,
}

# Below this height, trees and houses usually hide the sun.
LOWEST_SUN = 5.0
# The sun hits the glass from the side: too little gets in.
GRAZING = 0.3
# A shorter sun is not worth moving the covers.
WORTHWHILE = timedelta(minutes=90)
STEP = timedelta(minutes=5)


@dataclass(slots=True, frozen=True)
class WindowSun:
    """The sun on the windows of a room."""

    now: bool
    soon: bool
    until: datetime | None = None
    next_start: datetime | None = None


def sun_direction(when: datetime, latitude: float, longitude: float) -> tuple[float, float]:
    """Return the elevation and the azimuth of the sun, in degrees."""

    declination, hour_angle = solar_angles(when, longitude)
    lat, hour = math.radians(latitude), math.radians(hour_angle)
    sine = math.sin(lat) * math.sin(declination) + math.cos(lat) * math.cos(declination) * math.cos(hour)
    azimuth = math.atan2(
        math.sin(hour), math.cos(hour) * math.sin(lat) - math.tan(declination) * math.cos(lat)
    )
    return math.degrees(math.asin(max(-1.0, min(1.0, sine)))), (math.degrees(azimuth) + 180) % 360


def reaches(windows: Iterable[str], elevation: float, azimuth: float) -> bool:
    """Tell if the sun gets in through one of the windows."""

    if elevation < LOWEST_SUN:
        return False
    height = math.cos(math.radians(elevation))
    return any(height * math.cos(math.radians(azimuth - DIRECTIONS[window])) > GRAZING for window in windows)


def window_sun(
    windows: Iterable[str],
    now: datetime,
    latitude: float,
    longitude: float,
    lead: timedelta = timedelta(minutes=45),
) -> WindowSun:
    """Find when the sun is on the windows today."""

    windows = tuple(windows)
    when = now.replace(hour=0, minute=0, second=0, microsecond=0)
    periods: list[tuple[datetime, datetime]] = []
    start = None
    for _ in range(timedelta(days=1) // STEP):
        lit = reaches(windows, *sun_direction(when, latitude, longitude))
        if lit and start is None:
            start = when
        elif not lit and start is not None:
            if when - start >= WORTHWHILE:
                periods.append((start, when))
            start = None
        when += STEP

    period = next((period for period in periods if period[1] > now), None)
    if period is None:
        return WindowSun(now=False, soon=False)
    lit = period[0] <= now
    return WindowSun(
        now=lit,
        soon=period[0] - now <= lead,
        until=period[1],
        next_start=None if lit else period[0],
    )


def clear_sky(elevation: float) -> float:
    """Return the radiation of a clear sky on the ground, in W/m² (Haurwitz)."""

    if elevation <= 0:
        return 0.0
    sine = math.sin(math.radians(elevation))
    return 1098 * sine * math.exp(-0.057 / sine)
