"""Coordinator for AtmosLogic."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfSpeed, UnitOfTemperature
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import SpeedConverter, TemperatureConverter

from .airing import Airing, advise
from .const import (
    CONF_CLIMATE_ENTITY,
    CONF_COMFORT_MARGIN,
    CONF_COVERS_ENABLED,
    CONF_HIGH_HUMIDITY_THRESHOLD,
    CONF_INDOOR_HUMIDITY_ENTITY,
    CONF_INDOOR_TEMPERATURE_ENTITY,
    CONF_LAUNDRY_COVERED,
    CONF_LAUNDRY_ENABLED,
    CONF_LAUNDRY_LOAD,
    CONF_LAUNDRY_SUN,
    CONF_LAUNDRY_WIND,
    CONF_MODE,
    CONF_NOTIFICATIONS_ENABLED,
    CONF_NOTIFY_ROOM_RECOMMENDATIONS,
    CONF_NOTIFY_SUMMARY,
    CONF_OUTDOOR_HUMIDITY_ENTITY,
    CONF_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_RAIN_ENTITY,
    CONF_RAIN_THRESHOLD,
    CONF_SOLAR_ENTITY,
    CONF_STRONG_WIND_THRESHOLD,
    CONF_TARGET_TEMPERATURE,
    CONF_NOTIFY_COVER_CLOSE,
    CONF_NOTIFY_COVER_OPEN,
    CONF_NOTIFY_LAUNDRY_GOOD,
    CONF_NOTIFY_WINDOW_CLOSE,
    CONF_NOTIFY_WINDOW_OPEN,
    CONF_BINARY_SENSORS_ENABLED,
    CONF_WEATHER_ENTITY,
    CONF_WINDOWS_ENABLED,
    CONF_WIND_GUST_ENTITY,
    CONF_WIND_SPEED_ENTITY,
    DEFAULT_COMFORT_MARGIN,
    DEFAULT_COVERS_ENABLED,
    DEFAULT_NOTIFICATIONS_ENABLED,
    DEFAULT_NOTIFY_COVER_CLOSE,
    DEFAULT_NOTIFY_COVER_OPEN,
    DEFAULT_NOTIFY_LAUNDRY_GOOD,
    DEFAULT_NOTIFY_WINDOW_CLOSE,
    DEFAULT_NOTIFY_WINDOW_OPEN,
    DEFAULT_BINARY_SENSORS_ENABLED,
    DEFAULT_HIGH_HUMIDITY_THRESHOLD,
    DEFAULT_LAUNDRY_COVERED,
    DEFAULT_LAUNDRY_ENABLED,
    DEFAULT_LAUNDRY_LOAD,
    DEFAULT_LAUNDRY_SUN,
    DEFAULT_LAUNDRY_WIND,
    DEFAULT_MODE,
    DEFAULT_RAIN_THRESHOLD,
    DEFAULT_NOTIFY_ROOM_RECOMMENDATIONS,
    DEFAULT_NOTIFY_SUMMARY,
    DEFAULT_STRONG_WIND_THRESHOLD,
    DEFAULT_TARGET_TEMPERATURE,
    DEFAULT_WINDOWS_ENABLED,
    DOMAIN,
    FORECAST_INTERVAL_MINUTES,
    RAIN_MEMORY_MINUTES,
    UPDATE_INTERVAL_MINUTES,
)
from .drying import (
    LOADS,
    RAIN_CONDITIONS,
    DryingPlan,
    DryingSetup,
    WeatherHour,
    plan,
    saturation_pressure,
)
from .models import AtmosLogicConfig, AtmosLogicInput, AtmosLogicRecommendation
from .notification_rules import NotificationPlanner
from .recommendation_engine import compute_recommendation
from .rooms import build_room_configs, humidity_entity_for
from .shading import LOWEST_SUN, clear_sky, sun_direction, window_sun

_LOGGER = logging.getLogger(__name__)


def _coerce_float(value: object) -> float | None:
    try:
        if value is None:
            return None
        if isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_bool(state: State | None) -> bool:
    if state is None:
        return False

    normalized = state.state.lower().strip()
    if normalized in {"on", "true", "yes", "home", "open", "rainy", "pouring", "wet"}:
        return True
    if normalized in {"off", "false", "no", "closed", "dry", "clear", "not_raining"}:
        return False

    numeric = _coerce_float(state.state)
    return bool(numeric and numeric > 0)


class AtmosLogicCoordinator(DataUpdateCoordinator[AtmosLogicRecommendation | None]):
    """Coordinator that snapshots Home Assistant state into recommendations."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.config_entry = entry
        self._unsubscribers: list[Callable[[], None]] = []
        self._planner = NotificationPlanner()
        self._rain_total: float | None = None
        self._rain_rose_at: datetime | None = None
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._room_recommendations: dict[str, AtmosLogicRecommendation] = {}
        self._forecasts: list[dict[str, Any]] = []
        self._forecast_hourly = False
        self._forecast_read_at: datetime | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}-{entry.entry_id}",
            update_interval=timedelta(minutes=UPDATE_INTERVAL_MINUTES),
        )

    @property
    def config(self) -> AtmosLogicConfig:
        """Build the current config snapshot from entry data and options."""

        merged = {**self.config_entry.data, **self.config_entry.options}
        return AtmosLogicConfig(
            indoor_temperature_entity=merged[CONF_INDOOR_TEMPERATURE_ENTITY],
            outdoor_temperature_entity=merged[CONF_OUTDOOR_TEMPERATURE_ENTITY],
            target_temperature=float(merged.get(CONF_TARGET_TEMPERATURE, DEFAULT_TARGET_TEMPERATURE)),
            comfort_margin=float(merged.get(CONF_COMFORT_MARGIN, DEFAULT_COMFORT_MARGIN)),
            strong_wind_threshold=float(merged.get(CONF_STRONG_WIND_THRESHOLD, DEFAULT_STRONG_WIND_THRESHOLD)),
            high_humidity_threshold=float(merged.get(CONF_HIGH_HUMIDITY_THRESHOLD, DEFAULT_HIGH_HUMIDITY_THRESHOLD)),
            rain_threshold=float(merged.get(CONF_RAIN_THRESHOLD, DEFAULT_RAIN_THRESHOLD)),
            mode=str(merged.get(CONF_MODE, DEFAULT_MODE)),
            laundry_enabled=bool(merged.get(CONF_LAUNDRY_ENABLED, DEFAULT_LAUNDRY_ENABLED)),
            laundry_sun=str(merged.get(CONF_LAUNDRY_SUN, DEFAULT_LAUNDRY_SUN)),
            laundry_wind=str(merged.get(CONF_LAUNDRY_WIND, DEFAULT_LAUNDRY_WIND)),
            laundry_covered=bool(merged.get(CONF_LAUNDRY_COVERED, DEFAULT_LAUNDRY_COVERED)),
            laundry_load=str(merged.get(CONF_LAUNDRY_LOAD, DEFAULT_LAUNDRY_LOAD)),
            windows_enabled=bool(merged.get(CONF_WINDOWS_ENABLED, DEFAULT_WINDOWS_ENABLED)),
            covers_enabled=bool(merged.get(CONF_COVERS_ENABLED, DEFAULT_COVERS_ENABLED)),
            notifications_enabled=bool(merged.get(CONF_NOTIFICATIONS_ENABLED, DEFAULT_NOTIFICATIONS_ENABLED)),
            notify_summary=bool(merged.get(CONF_NOTIFY_SUMMARY, DEFAULT_NOTIFY_SUMMARY)),
            notify_room_recommendations=bool(
                merged.get(CONF_NOTIFY_ROOM_RECOMMENDATIONS, DEFAULT_NOTIFY_ROOM_RECOMMENDATIONS)
            ),
            notify_window_open=bool(merged.get(CONF_NOTIFY_WINDOW_OPEN, DEFAULT_NOTIFY_WINDOW_OPEN)),
            notify_window_close=bool(merged.get(CONF_NOTIFY_WINDOW_CLOSE, DEFAULT_NOTIFY_WINDOW_CLOSE)),
            notify_cover_open=bool(merged.get(CONF_NOTIFY_COVER_OPEN, DEFAULT_NOTIFY_COVER_OPEN)),
            notify_cover_close=bool(merged.get(CONF_NOTIFY_COVER_CLOSE, DEFAULT_NOTIFY_COVER_CLOSE)),
            notify_laundry_good=bool(merged.get(CONF_NOTIFY_LAUNDRY_GOOD, DEFAULT_NOTIFY_LAUNDRY_GOOD)),
            binary_sensors_enabled=bool(merged.get(CONF_BINARY_SENSORS_ENABLED, DEFAULT_BINARY_SENSORS_ENABLED)),
            room_configs=build_room_configs(self.hass, merged),
            indoor_humidity_entity=merged.get(CONF_INDOOR_HUMIDITY_ENTITY) or None,
            outdoor_humidity_entity=merged.get(CONF_OUTDOOR_HUMIDITY_ENTITY) or None,
            rain_entity=merged.get(CONF_RAIN_ENTITY) or None,
            wind_speed_entity=merged.get(CONF_WIND_SPEED_ENTITY) or None,
            wind_gust_entity=merged.get(CONF_WIND_GUST_ENTITY) or None,
            solar_entity=merged.get(CONF_SOLAR_ENTITY) or None,
            climate_entity=merged.get(CONF_CLIMATE_ENTITY) or None,
            weather_entity=merged.get(CONF_WEATHER_ENTITY) or None,
        )

    async def async_setup(self) -> None:
        """Start listening to entity updates."""

        entity_ids = [
            entity_id
            for entity_id in self._watched_entities
            if entity_id is not None
        ]
        if entity_ids:
            self._unsubscribers.append(
                async_track_state_change_event(self.hass, entity_ids, self._handle_state_change)
            )
        self._planner.restore(await self._store.async_load())
        await self.async_config_entry_first_refresh()

    async def async_unload(self) -> None:
        """Remove all listeners."""

        while self._unsubscribers:
            unsubscribe = self._unsubscribers.pop()
            unsubscribe()

    @property
    def _watched_entities(self) -> tuple[str | None, ...]:
        config = self.config
        entities: list[str | None] = [
            config.indoor_temperature_entity,
            config.outdoor_temperature_entity,
            config.indoor_humidity_entity,
            config.outdoor_humidity_entity,
            config.rain_entity,
            config.wind_speed_entity,
            config.wind_gust_entity,
            config.solar_entity,
            config.climate_entity,
            config.weather_entity,
            *[room.temperature_entity for room in config.room_configs],
        ]
        deduped: list[str | None] = []
        for entity_id in entities:
            if entity_id is not None and entity_id not in deduped:
                deduped.append(entity_id)
        return tuple(deduped)

    @callback
    def _handle_state_change(self, _event: object) -> None:
        self.hass.async_create_task(self.async_request_refresh())

    async def _async_update_data(self) -> AtmosLogicRecommendation | None:
        config = self.config
        await self._read_forecasts(config)
        plans = self._laundry_plans(config) if config.laundry_enabled else {}
        recommendation = self._build_recommendation_for_entity(
            config,
            config.indoor_temperature_entity,
            plans=plans,
            humidity_entity=config.indoor_humidity_entity,
        )
        self._room_recommendations = {}
        for room in config.room_configs:
            self._room_recommendations[room.key] = self._build_recommendation_for_entity(
                config,
                room.temperature_entity,
                room_key=room.key,
                room_name=room.name,
                humidity_entity=humidity_entity_for(self.hass, room),
                windows=room.windows,
            )

        await self._maybe_notify(config, recommendation)
        return recommendation

    async def _read_forecasts(self, config: AtmosLogicConfig) -> None:
        """Ask the weather entity for its forecast, hourly if it has one."""

        now = dt_util.utcnow()
        if config.weather_entity is None:
            self._forecasts, self._forecast_hourly = [], False
            return
        if (
            self._forecast_read_at is not None
            and now - self._forecast_read_at < timedelta(minutes=FORECAST_INTERVAL_MINUTES)
        ):
            return

        for kind in ("hourly", "twice_daily", "daily"):
            try:
                response = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": config.weather_entity, "type": kind},
                    blocking=True,
                    return_response=True,
                )
            except HomeAssistantError as err:
                # This weather entity does not offer this kind of forecast.
                _LOGGER.debug("No %s forecast from %s: %s", kind, config.weather_entity, err)
                continue
            forecasts = ((response or {}).get(config.weather_entity) or {}).get("forecast")
            if forecasts:
                self._forecasts = list(forecasts)
                self._forecast_hourly = kind == "hourly"
                self._forecast_read_at = now
                return
        if self._forecast_read_at is not None and now - self._forecast_read_at > timedelta(hours=3):
            self._forecasts, self._forecast_hourly = [], False

    def _to_celsius(self, value: float | None, unit: str | None) -> float | None:
        if value is None or unit not in (UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.KELVIN):
            return value
        return TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)

    def _to_kmh(self, value: float | None, unit: str | None) -> float | None:
        if value is None or unit == UnitOfSpeed.KILOMETERS_PER_HOUR:
            return value
        if unit not in SpeedConverter.VALID_UNITS:
            return value
        return SpeedConverter.convert(value, unit, UnitOfSpeed.KILOMETERS_PER_HOUR)

    def _read_with_unit(self, entity_id: str | None, convert: Callable[..., float | None]) -> float | None:
        """Read a sensor in the unit of the calculations."""

        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return None
        return convert(_coerce_float(state.state), state.attributes.get("unit_of_measurement"))

    def _weather_hours(self, config: AtmosLogicConfig) -> list[WeatherHour]:
        """Measured weather for the current hour, then the forecast."""

        state = self.hass.states.get(config.weather_entity) if config.weather_entity else None
        if state is None or not self._forecast_hourly:
            return []

        temperature_unit = state.attributes.get("temperature_unit")
        wind_unit = state.attributes.get("wind_speed_unit")
        now = dt_util.utcnow()
        outdoor = self._read_with_unit(config.outdoor_temperature_entity, self._to_celsius)
        humidity = self._read_numeric(config.outdoor_humidity_entity)
        if humidity is None:
            humidity = self._read_state_attribute(state, "humidity")

        hours: list[WeatherHour] = []
        for forecast in self._forecasts:
            start = self._forecast_datetime(forecast)
            temperature = self._to_celsius(_coerce_float(forecast.get("temperature")), temperature_unit)
            if start is None or temperature is None:
                continue
            forecast_humidity = _coerce_float(forecast.get("humidity"))
            if forecast_humidity is None:
                if humidity is None or outdoor is None:
                    continue
                # Keep the water of the air as it is now: warmer means drier.
                forecast_humidity = min(
                    100.0,
                    humidity * saturation_pressure(outdoor) / saturation_pressure(temperature),
                )
            hours.append(
                WeatherHour(
                    start=start,
                    temperature=temperature,
                    humidity=forecast_humidity,
                    wind_speed=self._to_kmh(_coerce_float(forecast.get("wind_speed")), wind_unit) or 0.0,
                    condition=forecast.get("condition"),
                    precipitation=_coerce_float(forecast.get("precipitation")) or 0.0,
                    cloud_coverage=_coerce_float(forecast.get("cloud_coverage")),
                )
            )
        hours.sort(key=lambda hour: hour.start)
        if not hours:
            return []

        current = next((hour for hour in reversed(hours) if hour.start <= now), hours[0])
        later = [hour for hour in hours if hour.start > now]
        wind = self._read_with_unit(config.wind_speed_entity, self._to_kmh)
        raining = self._is_raining(config) if config.rain_entity else None
        condition = current.condition
        precipitation = current.precipitation
        if raining is not None:
            # A rain sensor is right about now, whatever the forecast said.
            precipitation = max(precipitation, 1.0) if raining else 0.0
            if raining:
                condition = "rainy"
            elif condition in RAIN_CONDITIONS:
                condition = "cloudy"
        measured = WeatherHour(
            start=now - timedelta(seconds=1),
            temperature=outdoor if outdoor is not None else current.temperature,
            humidity=humidity if humidity is not None else current.humidity,
            wind_speed=wind if wind is not None else current.wind_speed,
            condition=condition,
            precipitation=precipitation,
            cloud_coverage=current.cloud_coverage,
        )
        return [measured, *later]

    def _laundry_plans(self, config: AtmosLogicConfig) -> dict[str, DryingPlan]:
        """Simulate the drying of each kind of load."""

        hours = self._weather_hours(config)
        if len(hours) < 2:
            return {}
        setup = DryingSetup(
            latitude=self.hass.config.latitude,
            longitude=self.hass.config.longitude,
            sun=config.laundry_sun,
            wind=config.laundry_wind,
            covered=config.laundry_covered,
            rain_threshold=config.rain_threshold,
        )
        now = dt_util.now()
        return {load: plan(hours, now, water, setup) for load, water in LOADS.items()}

    def _airing(
        self,
        config: AtmosLogicConfig,
        reading: AtmosLogicInput,
        indoor_humidity: float | None,
    ) -> Airing:
        winds = [value for value in (reading.wind_speed, reading.wind_gust) if value is not None]
        return advise(
            reading.indoor_temperature,
            indoor_humidity,
            reading.outdoor_temperature,
            reading.outdoor_humidity,
            strong_wind=bool(winds) and max(winds) >= config.strong_wind_threshold,
        )

    def _fallback_recommendation(
        self,
        config: AtmosLogicConfig,
        *,
        missing_inputs: list[str | None],
    ) -> AtmosLogicRecommendation:
        missing = [entity_id for entity_id in missing_inputs if entity_id]
        return AtmosLogicRecommendation(
            home_mode="comfort",
            window_recommendation="neutral",
            cover_recommendation="neutral",
            laundry_score=50,
            laundry_recommendation="average",
            thermal_score=0,
            open_windows_recommended=False,
            close_windows_recommended=False,
            open_covers_recommended=False,
            close_covers_recommended=False,
            good_for_laundry=False,
            details={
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
                "inputs": {},
                "signals": {},
                "confidence": 0,
                "reasons": {
                    "home": ["missing_inputs"],
                    "room": ["missing_inputs"],
                    "window": ["missing_inputs"],
                    "cover": ["missing_inputs"],
                    "laundry": ["missing_inputs"],
                },
                "breakdown": {
                    "thermal_score": 0,
                    "laundry_components": [
                        {
                            "reason": "missing_inputs",
                            "delta": 0,
                            "missing": missing,
                        }
                    ],
                },
                "recommendations": {
                    "home_mode": "comfort",
                    "window_recommendation": "neutral",
                    "cover_recommendation": "neutral",
                    "laundry_recommendation": "average",
                },
                "summary": {
                    "home_mode": "comfort",
                    "window_recommendation": "neutral",
                    "cover_recommendation": "neutral",
                    "laundry_recommendation": "average",
                    "thermal_score": 0,
                    "laundry_score": 50,
                },
                "missing_inputs": missing,
                "data_valid": False,
            },
        )

    def _build_recommendation_for_entity(
        self,
        config: AtmosLogicConfig,
        indoor_temperature_entity: str,
        *,
        room_key: str | None = None,
        room_name: str | None = None,
        plans: dict[str, DryingPlan] | None = None,
        humidity_entity: str | None = None,
        windows: tuple[str, ...] = (),
    ) -> AtmosLogicRecommendation:
        reading = self._build_input(config, indoor_temperature_entity)
        if reading is None:
            recommendation = self._fallback_recommendation(
                config,
                missing_inputs=[
                    indoor_temperature_entity,
                    config.outdoor_temperature_entity,
                ],
            )
        else:
            reading.laundry_plans = plans or {}
            reading.airing = self._airing(config, reading, self._read_numeric(humidity_entity))
            if windows:
                self._add_window_sun(reading, windows)
            recommendation = compute_recommendation(config, reading)

        if room_key is not None:
            recommendation.details.setdefault(
                "room",
                {
                    "key": room_key,
                    "name": room_name or room_key,
                    "temperature_entity": indoor_temperature_entity,
                },
            )

        return recommendation

    async def _maybe_notify(self, config: AtmosLogicConfig, recommendation: AtmosLogicRecommendation) -> None:
        """Send what is worth telling, if anything."""

        before = self._planner.as_dict()
        notification = self._planner.update(
            config,
            dt_util.now(),
            recommendation,
            self._room_recommendations,
            language=self.hass.config.language,
        )
        if (said := self._planner.as_dict()) != before:
            await self._store.async_save(said)
        if notification is None:
            return

        domain, service = "notify", "notify"
        if not self.hass.services.has_service(domain, service):
            domain, service = "persistent_notification", "create"
        await self.hass.services.async_call(
            domain,
            service,
            {"title": notification.title, "message": notification.message},
            blocking=False,
        )

    @property
    def room_recommendations(self) -> dict[str, AtmosLogicRecommendation]:
        """Return the most recent room recommendations."""

        return self._room_recommendations

    def room_summary(self, room_key: str) -> dict[str, Any] | None:
        """Return a flattened attribute payload for a room sensor."""

        room = next((room for room in self.config.room_configs if room.key == room_key), None)
        recommendation = self._room_recommendations.get(room_key)
        if room is None or recommendation is None:
            return None

        details = recommendation.details
        return {
            "area_id": room.area_id,
            "name": room.name,
            "mode": recommendation.home_mode,
            "thermal_score": recommendation.thermal_score,
            "window_recommendation": recommendation.window_recommendation,
            "cover_recommendation": recommendation.cover_recommendation,
            "open_windows_recommended": recommendation.open_windows_recommended,
            "close_windows_recommended": recommendation.close_windows_recommended,
            "open_covers_recommended": recommendation.open_covers_recommended,
            "close_covers_recommended": recommendation.close_covers_recommended,
            "confidence": details.get("confidence", 0),
            "reasons": details.get("reasons", {}).get("room", []),
            "indoor_temperature": details.get("inputs", {}).get("indoor_temperature"),
            "outdoor_temperature": details.get("inputs", {}).get("outdoor_temperature"),
            "target_temperature": details.get("inputs", {}).get("target_temperature"),
            "airing": details.get("airing"),
            "windows": list(room.windows),
            "sun_on_windows": details.get("window_sun"),
            "cover_reasons": details.get("reasons", {}).get("cover", []),
        }

    def laundry_summary(self) -> dict[str, Any]:
        """Return a flattened attribute payload for the laundry sensor."""

        recommendation = self.data
        if recommendation is None:
            return {}

        details = recommendation.details
        inputs = details.get("inputs", {})
        signals = details.get("signals", {})
        breakdown = details.get("breakdown", {})
        return {
            "score": recommendation.laundry_score,
            "drying_window_hours": breakdown.get("laundry_drying_window_hours"),
            "drying_time_estimation": breakdown.get("laundry_drying_time_estimation"),
            "rain_risk": bool(signals.get("rain_detected") or signals.get("rain_forecast")),
            "rain_forecast": bool(signals.get("rain_forecast")),
            "rain_forecast_hours": inputs.get("weather_rain_forecast_hours"),
            "humidity": inputs.get("outdoor_humidity"),
            "wind": inputs.get("wind_speed") or inputs.get("wind_gust"),
            "temperature": inputs.get("outdoor_temperature"),
            "sunset_in_hours": inputs.get("sun_next_setting_hours"),
            "reasons": details.get("reasons", {}).get("laundry", []),
            "confidence": details.get("confidence", 0),
            "load": self.config.laundry_load,
            **(details.get("laundry_plan") or {}),
            "loads": details.get("laundry_loads") or {},
        }

    def airing_summary(self) -> dict[str, Any]:
        """Return which rooms need fresh air, the most humid first."""

        rooms = []
        for room in self.config.room_configs:
            recommendation = self._room_recommendations.get(room.key)
            airing = recommendation.details.get("airing") if recommendation else None
            if airing and airing["advice"] != "unknown":
                rooms.append({"name": room.name, "area_id": room.area_id, **airing})
        if not rooms and self.data is not None:
            airing = self.data.details.get("airing")
            if airing and airing["advice"] != "unknown":
                rooms.append({"name": None, "area_id": None, **airing})
        rooms.sort(key=lambda room: -(room["indoor_humidity"] or 0))
        to_air = [room for room in rooms if room["advice"] == "air_now"]
        for advice in ("air_now", "too_windy", "no_gain", "not_needed"):
            if any(room["advice"] == advice for room in rooms):
                break
        else:
            advice = "unknown"
        risks = {room["mould_risk"] for room in rooms}
        return {
            "advice": advice,
            "minutes": to_air[0]["minutes"] if to_air else None,
            "rooms_to_air": [room["name"] for room in to_air if room["name"]],
            "mould_risk": next((risk for risk in ("high", "medium", "low") if risk in risks), None),
            "rooms": rooms,
        }

    def home_summary(self, recommendation: AtmosLogicRecommendation | None = None) -> dict[str, Any]:
        """Return a flattened attribute payload for the house sensor."""

        recommendation = recommendation or self.data
        if recommendation is None:
            return {}

        details = recommendation.details
        rooms: list[dict[str, Any]] = []
        for room in self.config.room_configs:
            room_recommendation = self._room_recommendations.get(room.key)
            if room_recommendation is None:
                continue
            room_summary = self.room_summary(room.key)
            if room_summary is None:
                continue
            rooms.append(
                {
                    **room_summary,
                    "next_action_recommended": self._room_next_action(room_recommendation),
                }
            )

        global_score = self._global_score(rooms, recommendation)
        priority_room = self._priority_room(rooms)
        next_action = self._next_action(rooms)
        summary = recommendation.details.get("summary", {})

        return {
            "room_count": len(self.config.room_configs),
            "rooms": rooms,
            "next_action_recommended": next_action,
            "priority_room": priority_room.get("name") if priority_room else None,
            "global_score": global_score,
            "home_mode": recommendation.home_mode,
            "thermal_score": recommendation.thermal_score,
            "window_recommendation": recommendation.window_recommendation,
            "cover_recommendation": recommendation.cover_recommendation,
            "laundry_recommendation": recommendation.laundry_recommendation,
            "laundry_score": recommendation.laundry_score,
            "laundry_drying_window_hours": summary.get("laundry_drying_window_hours"),
            "laundry_drying_time_estimation": summary.get("laundry_drying_time_estimation"),
            "forecast_high_temperature": details.get("inputs", {}).get("weather_temperature_forecast_high"),
            "forecast_low_temperature": details.get("inputs", {}).get("weather_temperature_forecast_low"),
            "forecast_high_in_hours": details.get("inputs", {}).get("weather_temperature_forecast_high_hours"),
            "confidence": recommendation.details.get("confidence", 0),
            "reasons": recommendation.details.get("reasons", {}).get("home", []),
        }

    @staticmethod
    def _room_next_action(recommendation: AtmosLogicRecommendation) -> str:
        if recommendation.close_windows_recommended:
            return "close_windows"
        if recommendation.open_windows_recommended:
            return "open_windows"
        if recommendation.close_covers_recommended:
            return "close_covers"
        if recommendation.open_covers_recommended:
            return "open_covers"
        if recommendation.good_for_laundry:
            return "laundry"
        return "none"

    @classmethod
    def _priority_room(cls, rooms: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not rooms:
            return None
        return max(
            rooms,
            key=lambda room: (
                abs(float(room.get("thermal_score") or 0)),
                room.get("confidence", 0),
            ),
        )

    @classmethod
    def _next_action(cls, rooms: list[dict[str, Any]]) -> str:
        priority = {
            "close_windows": 5,
            "open_windows": 4,
            "close_covers": 3,
            "open_covers": 2,
            "laundry": 1,
            "none": 0,
        }
        best_action = "none"
        best_rank = 0
        for room in rooms:
            next_action = str(room.get("next_action_recommended") or "none")
            rank = priority.get(next_action, 0)
            if rank > best_rank:
                best_action = next_action
                best_rank = rank
        return best_action

    @staticmethod
    def _global_score(rooms: list[dict[str, Any]], recommendation: AtmosLogicRecommendation) -> int:
        scores = [int(room.get("thermal_score") or 0) for room in rooms]
        if not scores:
            return int(recommendation.thermal_score)
        return int(round(sum(scores) / len(scores)))

    def _build_input(self, config: AtmosLogicConfig, indoor_temperature_entity: str) -> AtmosLogicInput | None:
        indoor_temperature = self._read_with_unit(indoor_temperature_entity, self._to_celsius)
        outdoor_temperature = self._read_with_unit(config.outdoor_temperature_entity, self._to_celsius)
        if indoor_temperature is None or outdoor_temperature is None:
            return None

        weather_state = self.hass.states.get(config.weather_entity) if config.weather_entity else None
        climate_state = self.hass.states.get(config.climate_entity) if config.climate_entity else None
        sun_state = self.hass.states.get("sun.sun")

        rain_detected = self._is_raining(config)
        wind_speed = self._read_with_unit(config.wind_speed_entity, self._to_kmh)
        wind_gust = self._read_with_unit(config.wind_gust_entity, self._to_kmh)
        solar_value, solar_unit = self._read_solar(config.solar_entity)
        sun_above_horizon = self._sun_above_horizon(sun_state)
        weather_rain_forecast = self._weather_rain_forecast(weather_state, config.rain_threshold) if weather_state else False
        weather_rain_forecast_hours = (
            self._weather_rain_forecast_hours(weather_state, config.rain_threshold) if weather_state else None
        )
        (
            weather_temperature_forecast_high,
            weather_temperature_forecast_low,
            weather_temperature_forecast_high_hours,
        ) = self._weather_temperature_forecast(weather_state) if weather_state else (None, None, None)
        sun_next_setting_hours = self._time_until_attribute(sun_state, "next_setting")

        if weather_state is not None:
            weather_rain = self._weather_rain(weather_state, config.rain_threshold)
            # The rain sensor of the user is better than a regional weather service.
            if config.rain_entity is None:
                rain_detected = weather_rain

            if wind_speed is None:
                wind_speed = self._to_kmh(
                    self._read_state_attribute(weather_state, "wind_speed"),
                    weather_state.attributes.get("wind_speed_unit"),
                )
            if wind_gust is None:
                wind_gust = self._to_kmh(
                    self._read_state_attribute(weather_state, "wind_gust_speed"),
                    weather_state.attributes.get("wind_speed_unit"),
                )

            if solar_value is None:
                solar_value, solar_unit = self._weather_solar(weather_state)

            indoor_humidity = self._read_numeric(config.indoor_humidity_entity) if config.indoor_humidity_entity else None
            outdoor_humidity = (
                self._read_numeric(config.outdoor_humidity_entity)
                if config.outdoor_humidity_entity
                else self._read_state_attribute(weather_state, "humidity")
            )
        else:
            indoor_humidity = self._read_numeric(config.indoor_humidity_entity) if config.indoor_humidity_entity else None
            outdoor_humidity = self._read_numeric(config.outdoor_humidity_entity) if config.outdoor_humidity_entity else None

        if climate_state is not None:
            climate_current_temperature = self._read_state_attribute(climate_state, "current_temperature")
            climate_hvac_action = climate_state.attributes.get("hvac_action")
        else:
            climate_current_temperature = None
            climate_hvac_action = None

        if solar_value is None and weather_state is not None:
            solar_value, solar_unit = self._weather_solar(weather_state)

        if wind_speed is not None and wind_speed < 0:
            wind_speed = None
        if wind_gust is not None and wind_gust < 0:
            wind_gust = None

        return AtmosLogicInput(
            indoor_temperature=indoor_temperature,
            outdoor_temperature=outdoor_temperature,
            target_temperature=config.target_temperature,
            comfort_margin=config.comfort_margin,
            indoor_humidity=indoor_humidity,
            outdoor_humidity=outdoor_humidity,
            rain_detected=rain_detected,
            wind_speed=wind_speed,
            wind_gust=wind_gust,
            solar_value=solar_value,
            solar_unit=solar_unit,
            sun_above_horizon=sun_above_horizon,
            sun_next_setting_hours=sun_next_setting_hours,
            weather_rain_forecast=weather_rain_forecast,
            weather_rain_forecast_hours=weather_rain_forecast_hours,
            weather_temperature_forecast_high=weather_temperature_forecast_high,
            weather_temperature_forecast_low=weather_temperature_forecast_low,
            weather_temperature_forecast_high_hours=weather_temperature_forecast_high_hours,
            weather_condition=(
                weather_state.state if weather_state is not None and config.rain_entity is None else None
            ),
            forecast_available=bool(self._forecasts),
            climate_current_temperature=climate_current_temperature,
            climate_hvac_action=str(climate_hvac_action) if climate_hvac_action is not None else None,
        )

    def _add_window_sun(self, reading: AtmosLogicInput, windows: tuple[str, ...]) -> None:
        now = dt_util.now()
        latitude, longitude = self.hass.config.latitude, self.hass.config.longitude
        reading.window_sun = window_sun(windows, now, latitude, longitude)
        elevation = sun_direction(now, latitude, longitude)[0]
        if reading.solar_value is not None and "w/m" in (reading.solar_unit or "").lower() and elevation >= LOWEST_SUN:
            reading.sunshine = min(1.2, reading.solar_value / clear_sky(elevation))

    def _is_raining(self, config: AtmosLogicConfig) -> bool:
        """Read the rain sensor, whatever kind it is.

        The rain total of the day stays above zero until midnight: with such a
        sensor, it only rains while the total goes up.
        """

        state = self.hass.states.get(config.rain_entity) if config.rain_entity else None
        if state is None:
            return False
        value = self._read_numeric(config.rain_entity)
        if value is None:
            return self._read_bool(config.rain_entity)

        unit = str(state.attributes.get("unit_of_measurement") or "").lower()
        if state.attributes.get("device_class") != "precipitation" and unit not in ("mm", "cm", "in", "l/m²"):
            return value > 0
        now = dt_util.utcnow()
        if self._rain_total is not None and value > self._rain_total:
            self._rain_rose_at = now
        self._rain_total = value
        return self._rain_rose_at is not None and now - self._rain_rose_at <= timedelta(minutes=RAIN_MEMORY_MINUTES)

    def _read_numeric(self, entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        return _coerce_float(state.state)

    def _read_bool(self, entity_id: str | None) -> bool:
        if not entity_id:
            return False
        return _coerce_bool(self.hass.states.get(entity_id))

    def _read_solar(self, entity_id: str | None) -> tuple[float | None, str | None]:
        if not entity_id:
            return None, None
        state = self.hass.states.get(entity_id)
        if state is None:
            return None, None
        value = _coerce_float(state.state)
        if value is None:
            return None, None
        unit = state.attributes.get("unit_of_measurement")
        return value, str(unit) if unit is not None else None

    def _weather_rain(self, state: State, rain_threshold: float) -> bool:
        condition = str(state.state).lower()
        if condition in {"rainy", "pouring", "lightning-rainy", "snowy", "hail"}:
            return True
        precipitation = self._read_state_attribute(state, "precipitation")
        precipitation_intensity = self._read_state_attribute(state, "precipitation_intensity")
        return any(
            value is not None and value >= rain_threshold
            for value in (precipitation, precipitation_intensity)
        )

    def _weather_solar(self, state: State) -> tuple[float | None, str | None]:
        uv_index = self._read_state_attribute(state, "uv_index")
        if uv_index is not None:
            return uv_index, "uv_index"

        cloud_coverage = self._read_state_attribute(state, "cloud_coverage")
        if cloud_coverage is not None:
            return max(0.0, 100.0 - cloud_coverage), "%"

        return None, None

    def _sun_above_horizon(self, state: State | None) -> bool | None:
        if state is None:
            return None

        normalized = state.state.lower().strip()
        if normalized == "above_horizon":
            return True
        if normalized == "below_horizon":
            return False
        return None

    def _time_until_attribute(self, state: State | None, attribute: str) -> float | None:
        if state is None:
            return None

        value = state.attributes.get(attribute)
        if not isinstance(value, str):
            return None

        parsed = dt_util.parse_datetime(value)
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        return max(0.0, (parsed - dt_util.utcnow()).total_seconds() / 3600)

    def _weather_rain_forecast(self, state: State, rain_threshold: float) -> bool:
        return self._weather_rain_forecast_hours(state, rain_threshold) is not None

    def _weather_rain_forecast_hours(self, state: State, rain_threshold: float) -> float | None:
        forecasts = self._weather_forecasts(state)
        if not forecasts:
            return None

        horizon = dt_util.utcnow() + timedelta(hours=12)
        closest_hours: float | None = None
        for forecast in forecasts:
            if not isinstance(forecast, dict):
                continue

            forecast_time = self._forecast_datetime(forecast)
            if forecast_time is not None and forecast_time > horizon:
                continue

            condition = forecast.get("condition")
            rain_condition = isinstance(condition, str) and condition.lower().strip() in {
                "rainy",
                "pouring",
                "lightning-rainy",
                "snowy",
                "hail",
            }

            precipitation = _coerce_float(forecast.get("precipitation"))
            precipitation_intensity = _coerce_float(forecast.get("precipitation_intensity"))
            rain_amount = any(
                value is not None and value >= rain_threshold
                for value in (precipitation, precipitation_intensity)
            )
            if not rain_condition and not rain_amount:
                continue

            if forecast_time is None:
                return 0.0

            hours = max(0.0, (forecast_time - dt_util.utcnow()).total_seconds() / 3600)
            if closest_hours is None or hours < closest_hours:
                closest_hours = hours

        return closest_hours

    def _weather_temperature_forecast(
        self,
        state: State,
    ) -> tuple[float | None, float | None, float | None]:
        forecasts = self._weather_forecasts(state)
        if not forecasts:
            return None, None, None

        horizon = dt_util.utcnow() + timedelta(hours=24)
        today = dt_util.as_local(dt_util.utcnow()).date()
        forecast_high: float | None = None
        forecast_low: float | None = None
        forecast_high_hours: float | None = None

        unit = state.attributes.get("temperature_unit")
        for forecast in forecasts:
            if not isinstance(forecast, dict):
                continue

            forecast_time = self._forecast_datetime(forecast)
            if forecast_time is not None:
                local_time = dt_util.as_local(forecast_time)
                if local_time.date() != today:
                    continue
                if forecast_time > horizon:
                    continue
                hours = max(0.0, (forecast_time - dt_util.utcnow()).total_seconds() / 3600)
            else:
                hours = None

            temperature = self._to_celsius(_coerce_float(forecast.get("temperature")), unit)
            if temperature is not None:
                if forecast_high is None or temperature > forecast_high:
                    forecast_high = temperature
                    forecast_high_hours = hours
                if forecast_low is None or temperature < forecast_low:
                    forecast_low = temperature

            templow = self._to_celsius(_coerce_float(forecast.get("templow")), unit)
            if templow is not None and (forecast_low is None or templow < forecast_low):
                forecast_low = templow

        return forecast_high, forecast_low, forecast_high_hours

    def _weather_forecasts(self, _state: State) -> list[dict[str, Any]]:
        return [forecast for forecast in self._forecasts if isinstance(forecast, dict)]

    def _forecast_datetime(self, forecast: dict[str, object]):
        for key in ("datetime", "datetime_start", "time"):
            value = forecast.get(key)
            if isinstance(value, str):
                try:
                    parsed = dt_util.parse_datetime(value)
                    if parsed is not None and parsed.tzinfo is None:
                        return parsed.replace(tzinfo=timezone.utc)
                    return parsed
                except (ValueError, TypeError):
                    return None
        return None

    def _read_state_attribute(self, state: State, attribute: str) -> float | None:
        value = state.attributes.get(attribute)
        return _coerce_float(value)
