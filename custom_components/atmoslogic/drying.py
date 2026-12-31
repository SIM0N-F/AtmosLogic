"""Hour by hour simulation of laundry drying outside.

The evaporation is computed with the Penman equation: the sun and the wind
bring energy, dry air takes the water away. An empirical factor covers folds,
overlapping clothes and the slower end of the drying.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math

SUN_ALL_DAY = "all_day"
SUN_MORNING = "morning"
SUN_AFTERNOON = "afternoon"
SUN_SHADE = "shade"
SUN_EXPOSURES = (SUN_ALL_DAY, SUN_MORNING, SUN_AFTERNOON, SUN_SHADE)

WIND_FACTORS = {"exposed": 0.8, "normal": 0.5, "sheltered": 0.25}

# Water to evaporate, in kg per square metre of fabric, after spinning.
LOADS = {"light": 0.12, "normal": 0.3, "heavy": 0.5}

EFFICIENCY = 0.35
DIFFUSE_SHARE = 0.25
MAX_START_HOURS = 72
MAX_DRYING_HOURS = 24
DRY_SHARE = 0.999

RAIN_CONDITIONS = frozenset(
    {"rainy", "pouring", "lightning-rainy", "snowy", "snowy-rainy", "hail"}
)
SUN_SHARE = {
    "sunny": 1.0,
    "clear-night": 1.0,
    "partlycloudy": 0.6,
    "windy": 0.6,
    "cloudy": 0.3,
    "windy-variant": 0.3,
    "fog": 0.2,
}
RAIN_SUN_SHARE = 0.15


@dataclass(slots=True, frozen=True)
class DryingSetup:
    """Where the clothesline is."""

    latitude: float
    longitude: float
    sun: str = SUN_ALL_DAY
    wind: str = "normal"
    covered: bool = False
    rain_threshold: float = 0.1


@dataclass(slots=True, frozen=True)
class WeatherHour:
    """The weather from a given time until the next forecast."""

    start: datetime
    temperature: float
    humidity: float
    wind_speed: float = 0.0  # km/h
    condition: str | None = None
    precipitation: float = 0.0
    cloud_coverage: float | None = None


@dataclass(slots=True, frozen=True)
class DryingResult:
    """What happens to laundry hung at a given time."""

    start: datetime
    dry_at: datetime | None
    dry_share: float
    end: datetime
    end_reason: str  # rain, night, forecast_end


@dataclass(slots=True, frozen=True)
class DryingPlan:
    """The answer for one load."""

    now: DryingResult
    best: DryingResult | None


def saturation_pressure(temperature: float) -> float:
    """Return the saturation vapour pressure in kPa."""
    return 0.6108 * math.exp(17.27 * temperature / (temperature + 237.3))


def solar_angles(when: datetime, longitude: float) -> tuple[float, float]:
    """Return the declination, in radians, and the hour angle, in degrees."""

    utc = when.astimezone(timezone.utc)
    hours = utc.hour + utc.minute / 60 + utc.second / 3600
    g = 2 * math.pi / 365 * (utc.timetuple().tm_yday - 1 + (hours - 12) / 24)
    declination = (
        0.006918
        - 0.399912 * math.cos(g)
        + 0.070257 * math.sin(g)
        - 0.006758 * math.cos(2 * g)
        + 0.000907 * math.sin(2 * g)
    )
    equation = 229.18 * (
        0.000075
        + 0.001868 * math.cos(g)
        - 0.032077 * math.sin(g)
        - 0.014615 * math.cos(2 * g)
        - 0.040849 * math.sin(2 * g)
    )
    hour_angle = (hours * 60 + equation + 4 * longitude) / 4 - 180
    return declination, (hour_angle + 180) % 360 - 180


def sun_position(when: datetime, latitude: float, longitude: float) -> tuple[float, float]:
    """Return the elevation of the sun and its hour angle, in degrees.

    The hour angle is negative before solar noon.
    """
    declination, hour_angle = solar_angles(when, longitude)
    lat = math.radians(latitude)
    sine = math.sin(lat) * math.sin(declination) + math.cos(lat) * math.cos(
        declination
    ) * math.cos(math.radians(hour_angle))
    return math.degrees(math.asin(max(-1.0, min(1.0, sine)))), hour_angle


def _radiation(hour: WeatherHour, when: datetime, setup: DryingSetup) -> float:
    elevation, hour_angle = sun_position(when, setup.latitude, setup.longitude)
    sine = math.sin(math.radians(max(elevation, 0.0)))
    if sine <= 0.02:
        return 0.0
    clear = 1098 * sine * math.exp(-0.057 / sine)
    if hour.cloud_coverage is not None:
        share = 1 - 0.75 * (max(0.0, min(100.0, hour.cloud_coverage)) / 100) ** 3.4
    elif hour.condition in RAIN_CONDITIONS:
        share = RAIN_SUN_SHARE
    else:
        share = SUN_SHARE.get(hour.condition or "", 0.45)
    in_sun = (
        setup.sun == SUN_ALL_DAY
        or (setup.sun == SUN_MORNING and hour_angle < 0)
        or (setup.sun == SUN_AFTERNOON and hour_angle >= 0)
    )
    return clear * share * (1.0 if in_sun else DIFFUSE_SHARE)


def evaporation(hour: WeatherHour, when: datetime, setup: DryingSetup) -> float:
    """Return the water that leaves the fabric, in kg per m² and per hour."""
    temperature = hour.temperature
    saturation = saturation_pressure(temperature)
    deficit = saturation * (1 - max(0.0, min(100.0, hour.humidity)) / 100)
    slope = 4098 * saturation / (temperature + 237.3) ** 2
    wind = max(0.0, hour.wind_speed) / 3.6 * WIND_FACTORS.get(setup.wind, 0.5)
    transfer = 2 * (5.7 + 3.8 * wind)
    sun = 0.5 * _radiation(hour, when, setup)
    return EFFICIENCY * (slope * sun + transfer * deficit) / (slope + 0.066) / 680


def _is_wet(hour: WeatherHour, setup: DryingSetup) -> bool:
    if setup.covered:
        return False
    return (
        hour.condition in RAIN_CONDITIONS
        or hour.precipitation >= max(setup.rain_threshold, 0.01)
    )


def _segments(hours: Sequence[WeatherHour]) -> list[tuple[WeatherHour, datetime]]:
    """Pair every forecast with its end. Later forecasts can be 3 hours apart."""
    ordered = sorted(hours, key=lambda hour: hour.start)
    result = []
    for index, hour in enumerate(ordered):
        end = hour.start + timedelta(hours=1)
        if index + 1 < len(ordered):
            following = ordered[index + 1].start
            if following - hour.start <= timedelta(hours=6):
                end = following
        result.append((hour, end))
    return result


def simulate(
    hours: Sequence[WeatherHour],
    start: datetime,
    water: float,
    setup: DryingSetup,
) -> DryingResult:
    """Hang the laundry at a given time and follow it until it is dry."""
    step = timedelta(minutes=15)
    segments = _segments(hours)
    limit = start + timedelta(hours=MAX_DRYING_HOURS)
    when = start
    lost = 0.0
    index = 0
    while when < limit:
        while index < len(segments) and segments[index][1] <= when:
            index += 1
        if index == len(segments) or segments[index][0].start > when:
            return DryingResult(start, None, lost / water, when, "forecast_end")
        hour = segments[index][0]
        if _is_wet(hour, setup):
            return DryingResult(start, None, lost / water, when, "rain")
        elevation, hour_angle = sun_position(when, setup.latitude, setup.longitude)
        # Dew settles at nightfall, except under a roof.
        if not setup.covered and elevation <= 0 and (when == start or hour_angle > 0):
            return DryingResult(start, None, lost / water, when, "night")
        gain = evaporation(hour, when + step / 2, setup) * step.total_seconds() / 3600
        if gain > 0 and lost + gain >= water * DRY_SHARE:
            dry_at = when + step * max(0.0, (water - lost) / gain)
            end, reason = _keep_until(segments, min(dry_at, when + step), setup)
            return DryingResult(start, min(dry_at, when + step), 1.0, end, reason)
        lost += gain
        when += step
    return DryingResult(start, None, lost / water, when, "too_long")


def _keep_until(
    segments: Sequence[tuple[WeatherHour, datetime]],
    dry_at: datetime,
    setup: DryingSetup,
) -> tuple[datetime, str]:
    """Return when the dry laundry must be back inside."""
    when = dry_at
    for hour, end in segments:
        if end <= when:
            continue
        if hour.start > when:
            break
        if _is_wet(hour, setup):
            return when, "rain"
        while when < end:
            elevation, hour_angle = sun_position(when, setup.latitude, setup.longitude)
            if elevation <= 0 and hour_angle > 0:
                return when, "night"
            when = min(end, when + timedelta(minutes=15))
    return when, "forecast_end"


def plan(
    hours: Sequence[WeatherHour],
    now: datetime,
    water: float,
    setup: DryingSetup,
    local_hours: range = range(7, 22),
) -> DryingPlan:
    """Say what happens now, and find the next good time.

    The first day that works wins. On that day, the shortest drying wins, and
    earlier is better when two starts are close.
    """
    current = simulate(hours, now, water, setup)
    best: DryingResult | None = None
    best_cost = math.inf
    start = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    candidates = [current] if now.hour in local_hours else []
    for offset in range(MAX_START_HOURS):
        when = start + timedelta(hours=offset)
        if when.astimezone(now.tzinfo).hour in local_hours:
            candidates.append(simulate(hours, when, water, setup))
    for result in candidates:
        if result.dry_at is None:
            continue
        day = result.start.astimezone(now.tzinfo).date()
        if best is not None and day > best.start.astimezone(now.tzinfo).date():
            break
        duration = (result.dry_at - result.start).total_seconds() / 3600
        wait = (result.start - now).total_seconds() / 3600
        cost = duration + 0.5 * wait
        if cost < best_cost:
            best, best_cost = result, cost
    return DryingPlan(current, best)


def rate(result: DryingResult) -> tuple[str, int]:
    """Turn a result into a word and a score out of 100."""
    if result.dry_at is not None:
        duration = (result.dry_at - result.start).total_seconds() / 3600
        score = round(max(60.0, 100 - 5 * duration))
        return ("excellent" if duration <= 3 else "good"), score
    score = round(max(0.0, min(0.99, result.dry_share)) * 60)
    if result.dry_share >= 0.75:
        return "average", score
    if result.dry_share >= 0.35:
        return "poor", score
    return "impossible", score
