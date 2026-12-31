"""Should the windows be opened for a few minutes to dry the inside air?"""

from __future__ import annotations

from dataclasses import dataclass

from .drying import saturation_pressure

HUMID = 60.0
VERY_HUMID = 70.0
MIN_GAIN = 1.0  # g/m³
# Part of the indoor-outdoor difference kept by a cold corner of a wall
# (ISO 13788 calls it fRsi; 0.7 is the usual limit against mould).
SURFACE_FACTOR = 0.7


@dataclass(slots=True, frozen=True)
class Airing:
    """Advice for one room."""

    advice: str  # air_now, not_needed, no_gain, too_windy, unknown
    minutes: int | None = None
    indoor_humidity: float | None = None
    indoor_water: float | None = None  # g/m³
    outdoor_water: float | None = None  # g/m³
    mould_risk: str | None = None  # low, medium, high


def absolute_humidity(temperature: float, humidity: float) -> float:
    """Return the water in the air, in grams per cubic metre."""
    pressure = saturation_pressure(temperature) * humidity / 100
    return 2167 * pressure / (temperature + 273.15)


def mould_risk(indoor: float, humidity: float, outdoor: float) -> str:
    """Estimate the humidity against a cold corner of an outside wall."""
    surface = min(indoor, outdoor + SURFACE_FACTOR * (indoor - outdoor))
    vapour = saturation_pressure(indoor) * humidity / 100
    at_surface = 100 * vapour / saturation_pressure(surface)
    if at_surface >= 80:
        return "high"
    if at_surface >= 70:
        return "medium"
    return "low"


def airing_minutes(outdoor: float) -> int:
    """The colder it is outside, the faster the air is renewed."""
    if outdoor < 5:
        return 5
    if outdoor < 10:
        return 10
    if outdoor < 15:
        return 15
    return 20


def advise(
    indoor: float | None,
    indoor_humidity: float | None,
    outdoor: float | None,
    outdoor_humidity: float | None,
    strong_wind: bool = False,
) -> Airing:
    """Compare the water in the air inside and outside."""
    if None in (indoor, indoor_humidity, outdoor, outdoor_humidity):
        return Airing("unknown", indoor_humidity=indoor_humidity)
    inside = absolute_humidity(indoor, indoor_humidity)
    outside = absolute_humidity(outdoor, outdoor_humidity)
    risk = mould_risk(indoor, indoor_humidity, outdoor)
    minutes = None
    if indoor_humidity < HUMID and risk != "high":
        advice = "not_needed"
    elif inside - outside < MIN_GAIN:
        advice = "no_gain"
    elif strong_wind:
        advice = "too_windy"
    else:
        advice, minutes = "air_now", airing_minutes(outdoor)
    return Airing(
        advice, minutes, indoor_humidity, round(inside, 1), round(outside, 1), risk
    )
