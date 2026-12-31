"""Tests of AtmosLogic in Home Assistant."""

from datetime import datetime, timedelta
import math

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

BASE = {"indoor_temperature_entity": "sensor.inside", "outdoor_temperature_entity": "sensor.outside"}
FULL = BASE | {
    "outdoor_humidity_entity": "sensor.outside_humidity",
    "wind_speed_entity": "sensor.wind",
    "weather_entity": "weather.home",
}


@pytest.fixture
async def home(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Paris")
    hass.config.latitude, hass.config.longitude = 49.6, 4.3
    now = datetime(2027, 7, 10, 9, 0, tzinfo=dt_util.get_default_time_zone())
    freezer.move_to(now)
    hass.states.async_set("sensor.inside", "20", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.outside", "20", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.outside_humidity", "60")
    hass.states.async_set("sensor.wind", "3", {"unit_of_measurement": "m/s"})
    hass.states.async_set("weather.home", "sunny", {"temperature_unit": "°C", "wind_speed_unit": "km/h", "humidity": 60})
    hass.states.async_set("sun.sun", "above_horizon", {"next_setting": (now + timedelta(hours=12)).isoformat()})

    class Home:
        rain = set()
        hourly = True
        calls = 0

        async def forecasts(self, call):
            self.calls += 1
            if call.data["type"] != "hourly" and self.hourly or call.data["type"] == "hourly" and not self.hourly:
                raise HomeAssistantError("not supported")
            start = dt_util.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            result = []
            for offset in range(60):
                when = start + timedelta(hours=offset)
                warm = 0.5 + 0.5 * math.cos((when.hour - 15) / 24 * 2 * math.pi)
                wet = offset in self.rain
                result.append({
                    "datetime": when.isoformat(), "temperature": 15 + 12 * warm, "humidity": 85 - 40 * warm,
                    "wind_speed": 10, "condition": "rainy" if wet else "sunny", "precipitation": 1 if wet else 0,
                })
            return {"weather.home": {"forecast": result}}

        async def start(self, **options):
            entry = MockConfigEntry(domain="atmoslogic", title="AtmosLogic", data=FULL, options=options)
            entry.add_to_hass(hass)
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            return entry

    result = Home()
    hass.services.async_register("weather", "get_forecasts", result.forecasts, supports_response=SupportsResponse.ONLY)
    return result


async def test_setup_with_two_sensors_only(hass, home):
    result = await hass.config_entries.flow.async_init("atmoslogic", context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], BASE)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
    assert hass.states.get("sensor.atmoslogic_laundry").state in ("excellent", "good", "average", "poor", "impossible")
    assert hass.states.get("sensor.atmoslogic_airing").state == "unknown"


async def test_laundry_uses_the_forecast(hass, home):
    await home.start()
    state = hass.states.get("sensor.atmoslogic_laundry")
    assert state.state == "excellent"
    assert state.attributes["dries_if_hung_now"] is True
    assert state.attributes["dry_at"].startswith("2027-07-10T1")
    assert state.attributes["bring_in_reason"] == "night"
    assert set(state.attributes["loads"]) == {"light", "normal", "heavy"}
    assert hass.states.get("sensor.atmoslogic_home").attributes["forecast_high_temperature"] > 25


async def test_rain_later(hass, home):
    home.rain = set(range(0, 12))
    await home.start()
    state = hass.states.get("sensor.atmoslogic_laundry")
    assert state.state in ("poor", "impossible")
    assert state.attributes["bring_in_reason"] == "rain"
    assert state.attributes["best_start"].startswith("2027-07-11T")


async def test_the_station_wins_for_now(hass, home):
    await home.start(rain_entity="binary_sensor.rain")
    assert hass.states.get("sensor.atmoslogic_laundry").state == "excellent"
    hass.states.async_set("binary_sensor.rain", "on")
    await hass.async_block_till_done()
    coordinator = next(iter(hass.data["atmoslogic"].values()))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.atmoslogic_laundry")
    assert (state.state, state.attributes["dry_percent"]) == ("impossible", 0)
    assert home.calls == 1, "the forecast is read every 30 minutes, not at each change"


async def test_without_hourly_forecast(hass, home):
    home.hourly = False
    await home.start()
    state = hass.states.get("sensor.atmoslogic_laundry")
    assert state.state not in ("unknown", "unavailable")
    assert state.attributes["loads"] == {}


async def test_options(hass, home):
    entry = await home.start()
    assert entry.supports_options
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["menu_options"] == ["general", "laundry", "notifications", "rooms"]
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "laundry"})
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {"laundry_sun": "morning", "laundry_wind": "sheltered", "laundry_covered": False, "laundry_load": "heavy"},
    )
    await hass.async_block_till_done()
    assert flow["type"] == "create_entry"
    assert entry.options["laundry_sun"] == "morning"
    assert hass.states.get("sensor.atmoslogic_laundry").attributes["load"] == "heavy"
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "general"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], BASE)
    await hass.async_block_till_done()
    assert flow["type"] == "create_entry"
    assert entry.options["weather_entity"] is None, "an entity can be removed"
    assert entry.options["laundry_sun"] == "morning"


async def test_reconfigure(hass, home):
    entry = await home.start()
    flow = await entry.start_reconfigure_flow(hass)
    assert "reconfigure_laundry" in flow["menu_options"]
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "reconfigure_laundry"})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {"laundry_sun": "shade", "laundry_wind": "normal", "laundry_covered": True, "laundry_load": "light"},
    )
    await hass.async_block_till_done()
    assert flow["reason"] == "reconfigure_successful"
    assert entry.options["laundry_covered"] is True


async def test_airing_finds_the_humidity_of_the_room(hass, home):
    area = ar.async_get(hass).async_create("Bathroom")
    other = MockConfigEntry(domain="test")
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=other.entry_id, identifiers={("test", "1")})
    registry = er.async_get(hass)
    warm = registry.async_get_or_create("sensor", "test", "t", device_id=device.id, original_device_class="temperature")
    damp = registry.async_get_or_create("sensor", "test", "h", device_id=device.id, original_device_class="humidity")
    hass.states.async_set(warm.entity_id, "18")
    hass.states.async_set(damp.entity_id, "82")
    hass.states.async_set("sensor.outside", "4")
    await home.start(room_configs=[{"area_id": area.id, "temperature_entity": warm.entity_id}])
    state = hass.states.get("sensor.atmoslogic_airing")
    assert state.state == "air_now"
    assert state.attributes["rooms_to_air"] == ["Bathroom"]
    assert (state.attributes["minutes"], state.attributes["mould_risk"]) == (5, "high")


async def test_fahrenheit(hass, home):
    hass.states.async_set("sensor.inside", "68", {"unit_of_measurement": "°F"})
    hass.states.async_set("sensor.outside", "68", {"unit_of_measurement": "°F"})
    await home.start()
    assert hass.states.get("sensor.atmoslogic_laundry").attributes["temperature"] == pytest.approx(20)


async def test_notification(hass, home, freezer, hass_storage):
    hass.config.language = "fr"
    calls = async_mock_service(hass, "notify", "notify")
    entry = await home.start(notifications_enabled=True, notify_laundry_good=True, notify_window_open=False)
    coordinator = hass.data["atmoslogic"][entry.entry_id]
    assert not calls
    for _ in range(3):
        freezer.tick(timedelta(minutes=10))
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["title"] == "Étendre le linge"
    assert calls[0].data["message"].startswith("Sec vers 1")
    key = f"atmoslogic.{entry.entry_id}"
    assert "laundry:home" in hass_storage[key]["data"]
    await hass.config_entries.async_remove(entry.entry_id)
    assert key not in hass_storage


async def test_export(hass, home):
    calls = async_mock_service(hass, "persistent_notification", "create")
    await home.start()
    await hass.services.async_call("atmoslogic", "export_configuration", {}, blocking=True)
    await hass.async_block_till_done()
    assert "sensor.outside" in calls[0].data["message"]


async def test_covers_follow_the_sun(hass, home, freezer):
    hass.config.language = "fr"
    calls = async_mock_service(hass, "notify", "notify")
    registry = ar.async_get(hass)
    kitchen, office = registry.async_create("Cuisine"), registry.async_create("Bureau")
    hass.states.async_set("sensor.warm", "24")
    hass.states.async_set("sensor.outside", "25", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.solar", "700", {"unit_of_measurement": "W/m²"})
    entry = await home.start(solar_entity="sensor.solar", room_configs=[])
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    configure = hass.config_entries.options.async_configure
    flow = await configure(flow["flow_id"], {"next_step_id": "rooms"})
    flow = await configure(flow["flow_id"], {"room_areas": [kitchen.id, office.id]})
    flow = await configure(flow["flow_id"], {"room_temperature_entity": "sensor.warm", "room_windows": ["south"]})
    flow = await configure(flow["flow_id"], {"room_temperature_entity": "sensor.warm", "room_windows": ["north"]})
    await hass.async_block_till_done()
    assert [room["windows"] for room in entry.options["room_configs"]] == [["south"], ["north"]]
    hass.config_entries.async_update_entry(
        entry,
        options=entry.options
        | {
            "notifications_enabled": True, "notify_room_recommendations": True, "notify_window_open": False,
            "notify_cover_open": True, "notify_cover_close": True,
        },
    )
    await hass.config_entries.async_reload(entry.entry_id)

    async def wait_until(hour):
        while dt_util.now().hour < hour:
            freezer.tick(timedelta(minutes=10))
            hass.states.async_set("sensor.solar", "800" if dt_util.now().hour < 17 else "500", {"unit_of_measurement": "W/m²"})
            await hass.data["atmoslogic"][entry.entry_id].async_refresh()
            await hass.async_block_till_done()

    await wait_until(12)
    state = hass.states.get("sensor.atmoslogic_cuisine")
    assert state.attributes["cover_recommendation"] == "close"
    assert state.attributes["sun_on_windows"]["now"] is True
    assert hass.states.get("sensor.atmoslogic_bureau").attributes["cover_recommendation"] == "open"
    assert [call.data["title"] for call in calls] == ["Fermer les volets"]
    assert calls[0].data["message"].startswith("Cuisine · soleil jusqu’à 16:")
    await wait_until(19)
    messages = [(call.data["title"], call.data["message"]) for call in calls]
    assert messages[1:] == [("Ouvrir les volets", "Cuisine · le soleil est passé")]


async def test_rain_total_of_the_day(hass, home, freezer):
    def rain(value):
        hass.states.async_set("sensor.rain", value, {"unit_of_measurement": "mm", "device_class": "precipitation"})

    async def raining():
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        return hass.states.get("sensor.atmoslogic_laundry").state == "impossible"

    rain("2.4")
    entry = await home.start(rain_entity="sensor.rain")
    coordinator = hass.data["atmoslogic"][entry.entry_id]
    assert not await raining()
    rain("2.6")
    assert await raining()
    freezer.tick(timedelta(minutes=31))
    assert not await raining()
    rain("0")
    assert not await raining()
