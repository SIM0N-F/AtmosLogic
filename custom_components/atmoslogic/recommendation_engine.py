"""Pure recommendation logic for AtmosLogic."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from .const import (
    DEFAULT_COMFORT_MARGIN,
    MODE_SUMMER,
    MODE_WINTER,
)
from .drying import DryingPlan, rate
from .models import AtmosLogicConfig, AtmosLogicInput, AtmosLogicRecommendation


def clamp(value: float, minimum: float, maximum: float) -> float:
    """Clamp a value to a range."""

    return max(minimum, min(maximum, value))


def _is_truthy_rain(condition: str | None) -> bool:
    if condition is None:
        return False
    normalized = condition.lower().strip()
    return normalized in {"rainy", "pouring", "pouring_rain", "lightning-rainy", "snowy", "hail"}


def _effective_wind_speed(reading: AtmosLogicInput) -> float | None:
    values = [value for value in (reading.wind_speed, reading.wind_gust) if value is not None]
    if not values:
        return None
    return max(values)


def _is_strong_wind(reading: AtmosLogicInput, threshold: float) -> bool:
    wind = _effective_wind_speed(reading)
    return wind is not None and wind >= threshold


def _solar_available(reading: AtmosLogicInput) -> bool:
    if reading.solar_value is None:
        return False

    unit = (reading.solar_unit or "").lower()
    value = reading.solar_value
    if "lux" in unit:
        return value >= 10000
    if "w/m" in unit or "watt" in unit:
        return value >= 200
    if "%" in unit:
        return value >= 60
    return value >= 500


def _is_night(reading: AtmosLogicInput) -> bool:
    if reading.sun_above_horizon is False:
        return True
    return False


def _drying_window_hours(reading: AtmosLogicInput) -> float | None:
    daylight_hours: float | None
    if reading.sun_above_horizon is False:
        daylight_hours = 0.0
    else:
        daylight_hours = reading.sun_next_setting_hours

    rain_hours = reading.weather_rain_forecast_hours
    if reading.rain_detected:
        rain_hours = 0.0

    windows = [value for value in (daylight_hours, rain_hours) if value is not None]
    if not windows:
        return None
    return max(0.0, min(windows))


def _drying_time_estimation(hours: float | None) -> str | None:
    if hours is None:
        return None
    if hours <= 0:
        return "impossible"
    if hours < 1:
        return "<1h"
    if hours < 2:
        return "1-2h"
    if hours < 4:
        return "2-4h"
    if hours < 6:
        return "4-6h"
    return "6h+"


def _forecast_hotter_today(reading: AtmosLogicInput, delta_threshold: float = 2.0) -> bool:
    forecast_high = reading.weather_temperature_forecast_high
    if forecast_high is None:
        return False
    return forecast_high >= reading.indoor_temperature + delta_threshold


def _forecast_temperature_delta(reading: AtmosLogicInput) -> float | None:
    forecast_high = reading.weather_temperature_forecast_high
    if forecast_high is None:
        return None
    return forecast_high - reading.outdoor_temperature


def _confidence(reading: AtmosLogicInput) -> int:
    score = 100
    penalties = (
        (reading.indoor_humidity, 5),
        (reading.outdoor_humidity, 5),
        (reading.solar_value, 5),
        (reading.weather_condition, 5),
        (reading.climate_current_temperature, 5),
        (reading.climate_hvac_action, 5),
    )
    for value, penalty in penalties:
        if value is None:
            score -= penalty

    if reading.wind_speed is None and reading.wind_gust is None:
        score -= 10
    if reading.sun_above_horizon is None:
        score -= 5
    # Without a forecast, nothing can be said about the next hours.
    if not reading.forecast_available:
        score -= 30

    return int(clamp(score, 0, 100))


def _thermal_reasons(reading: AtmosLogicInput, config: AtmosLogicConfig) -> list[str]:
    reasons: list[str] = []
    delta = reading.indoor_temperature - reading.target_temperature
    if abs(delta) <= config.comfort_margin:
        reasons.append("temperature_close_to_target")
    elif delta > 0:
        reasons.append("indoor_temperature_above_target")
    else:
        reasons.append("indoor_temperature_below_target")

    if _forecast_hotter_today(reading):
        reasons.append("forecast_hotter_today")

    return reasons


def _rain_detected(config: AtmosLogicConfig, reading: AtmosLogicInput) -> bool:
    if reading.rain_detected:
        return True
    if reading.weather_condition and _is_truthy_rain(reading.weather_condition):
        return True
    return False


def _thermal_score(reading: AtmosLogicInput, config: AtmosLogicConfig) -> int:
    delta = reading.indoor_temperature - reading.target_temperature
    if abs(delta) <= config.comfort_margin:
        return 0

    margin = max(config.comfort_margin, DEFAULT_COMFORT_MARGIN / 10)
    score = int(round(abs(delta) / margin * 20))
    return int(clamp(score if delta < 0 else -score, -100, 100))


def _home_mode(config: AtmosLogicConfig, reading: AtmosLogicInput, rain: bool, strong_wind: bool) -> str:
    delta = reading.indoor_temperature - reading.target_temperature
    forecast_hot_day = _forecast_hotter_today(reading)
    can_refresh_now = (
        not rain
        and not strong_wind
        and reading.outdoor_temperature < reading.indoor_temperature - 1
        and reading.indoor_temperature >= reading.target_temperature - config.comfort_margin
    )

    if forecast_hot_day and can_refresh_now:
        return "ventilate"

    if abs(delta) <= config.comfort_margin:
        if forecast_hot_day:
            return "preserve_cool"
        if config.mode == MODE_SUMMER:
            return "preserve_cool"
        if config.mode == MODE_WINTER:
            return "preserve_heat"
        return "comfort"

    if delta > config.comfort_margin:
        if can_refresh_now:
            return "ventilate"
        if forecast_hot_day and reading.outdoor_temperature < reading.indoor_temperature:
            return "ventilate"
        if reading.outdoor_temperature >= reading.indoor_temperature:
            return "preserve_cool"
        return "cool_house"

    if reading.outdoor_temperature > reading.indoor_temperature:
        return "heat_house"
    if _solar_available(reading):
        return "heat_house"
    return "preserve_heat"


def _mode_reasons(
    config: AtmosLogicConfig,
    reading: AtmosLogicInput,
    rain: bool,
    strong_wind: bool,
) -> list[str]:
    reasons = _thermal_reasons(reading, config)
    if rain:
        reasons.append("rain_detected")
    if strong_wind:
        reasons.append("strong_wind_detected")
    if _solar_available(reading):
        reasons.append("solar_available")
    if _is_night(reading):
        reasons.append("nighttime")
    return reasons


def _window_recommendation(
    config: AtmosLogicConfig,
    reading: AtmosLogicInput,
    rain: bool,
    strong_wind: bool,
) -> str:
    if not config.windows_enabled:
        return "neutral"

    if rain or strong_wind:
        return "keep_closed"

    delta = reading.indoor_temperature - reading.target_temperature
    outside_vs_inside = reading.outdoor_temperature - reading.indoor_temperature
    forecast_hot_day = _forecast_hotter_today(reading)

    if (
        forecast_hot_day
        and outside_vs_inside <= -1
        and reading.indoor_temperature >= reading.target_temperature - config.comfort_margin
    ):
        return "open" if delta > config.comfort_margin else "keep_open"

    if delta > config.comfort_margin:
        if outside_vs_inside <= -3:
            return "open"
        if outside_vs_inside <= -1:
            return "keep_open"
        return "keep_closed"

    if delta < -config.comfort_margin:
        if outside_vs_inside >= 1:
            return "open"
        return "close"

    if config.mode == MODE_WINTER:
        return "keep_closed"
    if config.mode == MODE_SUMMER and outside_vs_inside < -1:
        return "keep_open"
    return "neutral"


def _window_reasons(
    config: AtmosLogicConfig,
    reading: AtmosLogicInput,
    rain: bool,
    strong_wind: bool,
) -> list[str]:
    reasons: list[str] = []
    if not config.windows_enabled:
        reasons.append("module_disabled")
        return reasons
    if rain:
        reasons.append("rain_detected")
    if strong_wind:
        reasons.append("strong_wind_detected")

    delta = reading.indoor_temperature - reading.target_temperature
    outside_vs_inside = reading.outdoor_temperature - reading.indoor_temperature
    forecast_hot_day = _forecast_hotter_today(reading)
    if delta > config.comfort_margin:
        reasons.append("indoor_hotter_than_target")
        if outside_vs_inside <= -3:
            reasons.append("outside_much_cooler")
        elif outside_vs_inside <= -1:
            reasons.append("outside_cooler")
        else:
            reasons.append("outside_not_cooler_enough")
    elif forecast_hot_day and outside_vs_inside <= -1:
        reasons.append("forecast_hotter_today")
        reasons.append("outside_cooler_now")
    elif delta < -config.comfort_margin:
        reasons.append("indoor_cooler_than_target")
        if outside_vs_inside >= 1:
            reasons.append("outside_warmer")
        else:
            reasons.append("outside_not_warmer_enough")
    else:
        reasons.append("temperature_within_comfort_margin")

    return reasons


def _window_shade(config: AtmosLogicConfig, reading: AtmosLogicInput) -> tuple[str, str]:
    """Advise the covers of a room from the sun on its own windows."""

    sun = reading.window_sun
    assert sun is not None
    if reading.sun_above_horizon is False:
        return "neutral", "nighttime"

    delta = reading.indoor_temperature - reading.target_temperature
    clear = reading.sunshine >= 0.5 if reading.sunshine is not None else _solar_available(reading)
    high = max(
        reading.outdoor_temperature,
        reading.weather_temperature_forecast_high
        if reading.weather_temperature_forecast_high is not None
        else reading.outdoor_temperature,
    )
    # A warm day heats the room whatever its temperature this morning.
    warm = high >= reading.target_temperature + 3 and delta > -2 * config.comfort_margin
    warm = warm or (delta > config.comfort_margin and high >= reading.target_temperature - 3)

    if warm:
        if sun.now or sun.soon:
            # A passing cloud is no reason to open: wait until the sun has left.
            return ("close", "sun_on_windows") if clear else ("neutral", "clouds")
        if delta > config.comfort_margin and reading.outdoor_temperature >= reading.indoor_temperature + 4:
            return "close", "outside_hotter_than_inside"
        return "open", "sun_left_windows"
    if sun.now and clear and delta < config.comfort_margin:
        return "open", "warming_with_sunlight"
    return "neutral", "neutral_cover_strategy"


def _cover_recommendation(
    config: AtmosLogicConfig,
    reading: AtmosLogicInput,
    rain: bool,
    strong_wind: bool,
) -> str:
    if not config.covers_enabled:
        return "neutral"

    # Rain is no reason to live in the dark. Only strong wind can damage covers.
    if strong_wind:
        return "close"

    delta = reading.indoor_temperature - reading.target_temperature
    solar = _solar_available(reading)

    if reading.window_sun is not None:
        return _window_shade(config, reading)[0]

    if delta > config.comfort_margin and reading.outdoor_temperature >= reading.indoor_temperature + 1:
        return "close"

    if delta < -config.comfort_margin and solar:
        return "open"

    if solar and abs(delta) <= config.comfort_margin:
        return "partial"

    if config.mode == MODE_WINTER and solar:
        return "open"
    if config.mode == MODE_SUMMER and delta > config.comfort_margin:
        return "close"

    return "neutral"


def _cover_reasons(
    config: AtmosLogicConfig,
    reading: AtmosLogicInput,
    rain: bool,
    strong_wind: bool,
) -> list[str]:
    reasons: list[str] = []
    if not config.covers_enabled:
        reasons.append("module_disabled")
        return reasons
    if strong_wind:
        reasons.append("strong_wind_detected")
    if reading.window_sun is not None:
        reasons.append(_window_shade(config, reading)[1])
        return reasons
    if _solar_available(reading):
        reasons.append("solar_available")
    if _forecast_hotter_today(reading):
        reasons.append("forecast_hotter_today")

    delta = reading.indoor_temperature - reading.target_temperature
    if delta > config.comfort_margin and reading.outdoor_temperature >= reading.indoor_temperature + 1:
        reasons.append("outside_hotter_than_inside")
    elif delta < -config.comfort_margin and _solar_available(reading):
        reasons.append("warming_with_sunlight")
    elif config.mode == MODE_WINTER and _solar_available(reading):
        reasons.append("winter_sunlight")
    elif config.mode == MODE_SUMMER and delta > config.comfort_margin:
        reasons.append("summer_heat_protection")
    else:
        reasons.append("neutral_cover_strategy")

    return reasons


def _laundry_score(config: AtmosLogicConfig, reading: AtmosLogicInput, rain: bool, strong_wind: bool) -> tuple[int, list[dict[str, Any]], float | None]:
    if not config.laundry_enabled:
        return 0, [{"reason": "module_disabled", "delta": 0}], None

    score = 50
    components: list[dict[str, Any]] = [{"reason": "base", "delta": 50}]
    wind = _effective_wind_speed(reading)
    solar = _solar_available(reading)
    drying_window_hours = _drying_window_hours(reading)

    if reading.outdoor_temperature > 18:
        score += 20
        components.append({"reason": "mild_warm_weather", "delta": 20})
    elif 12 <= reading.outdoor_temperature <= 18:
        score += 10
        components.append({"reason": "moderate_temperature", "delta": 10})

    if reading.outdoor_humidity is not None:
        if reading.outdoor_humidity < 60:
            score += 15
            components.append({"reason": "dry_air", "delta": 15})
        elif reading.outdoor_humidity <= 75:
            score += 5
            components.append({"reason": "acceptable_humidity", "delta": 5})
        elif reading.outdoor_humidity > config.high_humidity_threshold:
            score -= 20
            components.append({"reason": "high_humidity", "delta": -20})

    if wind is not None and 5 <= wind <= 30:
        score += 15
        components.append({"reason": "helpful_wind", "delta": 15})

    if solar:
        score += 10
        components.append({"reason": "sunshine", "delta": 10})

    if rain:
        score -= 50
        components.append({"reason": "rain", "delta": -50})
        drying_window_hours = 0.0

    night = _is_night(reading)
    if night:
        score -= 35
        components.append({"reason": "nightfall", "delta": -35})
    elif reading.sun_next_setting_hours is not None and reading.sun_next_setting_hours <= 2:
        score -= 25
        components.append({"reason": "sunset_soon", "delta": -25})
    elif reading.sun_next_setting_hours is not None and reading.sun_next_setting_hours <= 4:
        score -= 10
        components.append({"reason": "daylight_short", "delta": -10})

    if reading.weather_rain_forecast:
        rain_window = reading.weather_rain_forecast_hours
        if rain_window is None:
            score -= 35
            components.append({"reason": "rain_forecast", "delta": -35})
        elif rain_window <= 1:
            score -= 45
            components.append({"reason": "rain_forecast_imminent", "delta": -45})
        elif rain_window <= 3:
            score -= 35
            components.append({"reason": "rain_forecast_soon", "delta": -35})
        elif rain_window <= 6:
            score -= 20
            components.append({"reason": "rain_forecast_possible", "delta": -20})
        else:
            score -= 10
            components.append({"reason": "rain_forecast_later", "delta": -10})

    if reading.outdoor_temperature < 8:
        score -= 15
        components.append({"reason": "too_cold", "delta": -15})

    if strong_wind:
        score -= 15
        components.append({"reason": "too_windy", "delta": -15})

    if drying_window_hours is not None:
        if drying_window_hours <= 0:
            score = min(score, 10)
            components.append({"reason": "no_drying_window", "delta": 0})
        elif drying_window_hours < 2:
            score = min(score, 20)
            components.append({"reason": "very_short_drying_window", "delta": 0})
        elif drying_window_hours < 4:
            score = min(score, 40)
            components.append({"reason": "short_drying_window", "delta": 0})
        elif drying_window_hours < 6:
            score = min(score, 60)
            components.append({"reason": "moderate_drying_window", "delta": 0})
    elif night or reading.weather_rain_forecast:
        score = min(score, 35)

    score = int(clamp(score, 0, 100))
    return score, components, drying_window_hours


def _laundry_reasons(
    reading: AtmosLogicInput,
    rain: bool,
    strong_wind: bool,
    laundry_components: list[dict[str, Any]],
    drying_window_hours: float | None,
) -> list[str]:
    reasons = [str(component.get("reason")) for component in laundry_components if component.get("reason")]
    if rain:
        reasons.append("rain_detected")
    if strong_wind:
        reasons.append("strong_wind_detected")
    if _is_night(reading):
        reasons.append("nighttime")
    elif reading.sun_next_setting_hours is not None and reading.sun_next_setting_hours <= 2:
        reasons.append("sunset_soon")
    elif reading.sun_next_setting_hours is not None and reading.sun_next_setting_hours <= 4:
        reasons.append("daylight_short")
    if reading.weather_rain_forecast:
        reasons.append("rain_forecast")
    if drying_window_hours is not None:
        if drying_window_hours <= 0:
            reasons.append("no_drying_window")
        elif drying_window_hours < 2:
            reasons.append("very_short_drying_window")
        elif drying_window_hours < 4:
            reasons.append("short_drying_window")
        elif drying_window_hours < 6:
            reasons.append("moderate_drying_window")
    return list(dict.fromkeys(reasons))


def _laundry_recommendation(score: int) -> str:
    if score >= 80:
        return "excellent"
    if score >= 60:
        return "good"
    if score >= 40:
        return "average"
    if score >= 20:
        return "poor"
    return "impossible"


def _iso(value: Any) -> str | None:
    return value.isoformat(timespec="minutes") if value is not None else None


def describe_plan(plan: DryingPlan) -> dict[str, Any]:
    """Flatten a drying plan into attributes."""

    now = plan.now
    best = plan.best
    return {
        "dries_if_hung_now": now.dry_at is not None,
        "dry_at": _iso(now.dry_at),
        "dry_percent": round(100 * min(1.0, now.dry_share)),
        "bring_in_before": _iso(now.end),
        "bring_in_reason": now.end_reason,
        "best_start": _iso(best.start) if best else None,
        "best_dry_at": _iso(best.dry_at) if best else None,
        "best_bring_in_before": _iso(best.end) if best else None,
    }


def _planned_laundry(plan: DryingPlan) -> tuple[str, int, list[dict[str, Any]], float | None]:
    """Rate the laundry from the simulation instead of the score."""

    word, score = rate(plan.now)
    if plan.now.dry_at is not None:
        reason = "dries_in_time"
        hours = (plan.now.dry_at - plan.now.start).total_seconds() / 3600
    else:
        hours = None
        reason = {
            "rain": "rain_before_dry",
            "night": "night_before_dry",
        }.get(plan.now.end_reason, "too_slow")
    return word, score, [{"reason": reason, "delta": 0}], hours


def compute_recommendation(config: AtmosLogicConfig, reading: AtmosLogicInput) -> AtmosLogicRecommendation:
    """Compute a full AtmosLogic recommendation from a snapshot."""

    rain = _rain_detected(config, reading)
    strong_wind = _is_strong_wind(reading, config.strong_wind_threshold)
    confidence = _confidence(reading)
    thermal_score = _thermal_score(reading, config)
    home_mode = _home_mode(config, reading, rain, strong_wind)
    window_recommendation = _window_recommendation(config, reading, rain, strong_wind)
    cover_recommendation = _cover_recommendation(config, reading, rain, strong_wind)
    laundry_score, laundry_components, drying_window_hours = _laundry_score(config, reading, rain, strong_wind)
    laundry_recommendation = _laundry_recommendation(laundry_score)
    laundry_plan = reading.laundry_plans.get(config.laundry_load) if config.laundry_enabled else None
    if laundry_plan is not None:
        laundry_recommendation, laundry_score, laundry_components, drying_hours = _planned_laundry(laundry_plan)
        drying_window_hours = max(
            0.0, (laundry_plan.now.end - laundry_plan.now.start).total_seconds() / 3600
        )
        laundry_reasons = [laundry_components[0]["reason"]]
        drying_time_estimation = _drying_time_estimation(drying_hours) or "impossible"
    else:
        laundry_reasons = _laundry_reasons(reading, rain, strong_wind, laundry_components, drying_window_hours)
        drying_time_estimation = _drying_time_estimation(drying_window_hours)
    forecast_hot_day = _forecast_hotter_today(reading)
    forecast_temperature_delta = _forecast_temperature_delta(reading)

    details: dict[str, Any] = {
        "config": {
            "mode": config.mode,
            "comfort_margin": config.comfort_margin,
            "strong_wind_threshold": config.strong_wind_threshold,
            "high_humidity_threshold": config.high_humidity_threshold,
            "rain_threshold": config.rain_threshold,
            "windows_enabled": config.windows_enabled,
            "covers_enabled": config.covers_enabled,
            "laundry_enabled": config.laundry_enabled,
        },
        "inputs": {
            key: value
            for key, value in asdict(reading).items()
            if key not in ("laundry_plans", "airing", "window_sun")
        },
        "laundry_plan": describe_plan(laundry_plan) if laundry_plan is not None else None,
        "laundry_loads": {
            load: describe_plan(plan) for load, plan in reading.laundry_plans.items()
        },
        "airing": asdict(reading.airing) if reading.airing is not None else None,
        "window_sun": {
            "now": reading.window_sun.now,
            "until": _iso(reading.window_sun.until),
            "next_start": _iso(reading.window_sun.next_start),
        }
        if reading.window_sun is not None
        else None,
        "signals": {
            "rain_detected": rain,
            "strong_wind": strong_wind,
            "solar_available": _solar_available(reading),
            "night": _is_night(reading),
            "rain_forecast": reading.weather_rain_forecast,
            "forecast_hotter_today": forecast_hot_day,
            "forecast_temperature_delta": forecast_temperature_delta,
        },
        "confidence": confidence,
        "reasons": {
            "home": _mode_reasons(config, reading, rain, strong_wind),
            "room": _mode_reasons(config, reading, rain, strong_wind),
            "window": _window_reasons(config, reading, rain, strong_wind),
            "cover": _cover_reasons(config, reading, rain, strong_wind),
            "laundry": laundry_reasons,
        },
        "breakdown": {
            "thermal_score": thermal_score,
            "laundry_components": laundry_components,
            "laundry_drying_window_hours": drying_window_hours,
            "laundry_drying_time_estimation": drying_time_estimation,
            "forecast_high_temperature": reading.weather_temperature_forecast_high,
            "forecast_low_temperature": reading.weather_temperature_forecast_low,
            "forecast_high_in_hours": reading.weather_temperature_forecast_high_hours,
        },
        "recommendations": {
            "home_mode": home_mode,
            "window_recommendation": window_recommendation,
            "cover_recommendation": cover_recommendation,
            "laundry_recommendation": laundry_recommendation,
        },
        "summary": {
            "home_mode": home_mode,
            "window_recommendation": window_recommendation,
            "cover_recommendation": cover_recommendation,
            "laundry_recommendation": laundry_recommendation,
            "thermal_score": thermal_score,
            "laundry_score": laundry_score,
            "laundry_drying_window_hours": drying_window_hours,
            "laundry_drying_time_estimation": drying_time_estimation,
            "forecast_high_temperature": reading.weather_temperature_forecast_high,
            "forecast_low_temperature": reading.weather_temperature_forecast_low,
            "forecast_high_in_hours": reading.weather_temperature_forecast_high_hours,
            "forecast_temperature_delta": forecast_temperature_delta,
        },
    }

    return AtmosLogicRecommendation(
        home_mode=home_mode,
        window_recommendation=window_recommendation,
        cover_recommendation=cover_recommendation,
        laundry_score=laundry_score,
        laundry_recommendation=laundry_recommendation,
        thermal_score=thermal_score,
        open_windows_recommended=window_recommendation in {"open", "keep_open"},
        close_windows_recommended=window_recommendation in {"close", "keep_closed"},
        open_covers_recommended=cover_recommendation in {"open", "partial"},
        close_covers_recommended=cover_recommendation == "close",
        good_for_laundry=laundry_recommendation in {"excellent", "good"},
        details=details,
    )
