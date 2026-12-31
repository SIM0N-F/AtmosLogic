"""Unit tests for AtmosLogic notification rules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from custom_components.atmoslogic.const import DEFAULT_TARGET_TEMPERATURE
from custom_components.atmoslogic.models import AtmosLogicConfig, AtmosLogicRecommendation
from custom_components.atmoslogic.notification_rules import NotificationPlanner


def make_config(**overrides: object) -> AtmosLogicConfig:
    """Create a config with notification defaults for tests."""

    data = {
        "indoor_temperature_entity": "sensor.indoor_temperature",
        "outdoor_temperature_entity": "sensor.outdoor_temperature",
        "target_temperature": DEFAULT_TARGET_TEMPERATURE,
        "comfort_margin": 0.5,
        "strong_wind_threshold": 35.0,
        "high_humidity_threshold": 80.0,
        "rain_threshold": 0.1,
        "mode": "auto",
        "laundry_enabled": True,
        "windows_enabled": True,
        "covers_enabled": True,
        "notifications_enabled": True,
        "notify_summary": False,
        "notify_room_recommendations": False,
        "notify_window_open": True,
        "notify_window_close": True,
        "notify_cover_open": True,
        "notify_cover_close": True,
        "notify_laundry_good": True,
        "indoor_humidity_entity": "sensor.indoor_humidity",
        "outdoor_humidity_entity": "sensor.outdoor_humidity",
        "rain_entity": "binary_sensor.rain",
        "wind_speed_entity": "sensor.wind_speed",
        "wind_gust_entity": "sensor.wind_gust",
        "solar_entity": "sensor.solar",
        "climate_entity": "climate.home",
        "weather_entity": "weather.home",
    }
    data.update(overrides)
    return AtmosLogicConfig(**data)


def make_recommendation(**overrides: object) -> AtmosLogicRecommendation:
    """Create a manual recommendation snapshot for notification tests."""

    data = {
        "home_mode": "comfort",
        "window_recommendation": "neutral",
        "cover_recommendation": "neutral",
        "laundry_score": 50,
        "laundry_recommendation": "average",
        "thermal_score": 0,
        "open_windows_recommended": False,
        "close_windows_recommended": False,
        "open_covers_recommended": False,
        "close_covers_recommended": False,
        "good_for_laundry": False,
        "details": {"inputs": {}, "reasons": {}, "confidence": 50},
    }
    data.update(overrides)
    return AtmosLogicRecommendation(**data)


NOON = datetime(2027, 7, 10, 12, 0, tzinfo=timezone(timedelta(hours=2)))


def room(name: str, action: str | None = None, reason: str | None = None, outside: float = 19.4):
    """Create the advice of one room."""

    flags = {f"{action}_recommended": True} if action else {}
    return make_recommendation(
        details={
            "inputs": {"outdoor_temperature": outside},
            "reasons": {"window": [reason] if reason else []},
            "room": {"name": name},
        },
        **flags,
    )


class NotificationsTest(unittest.TestCase):
    """Follow a house over time."""

    def setUp(self) -> None:
        self.config = make_config(notify_room_recommendations=True)
        self.planner = NotificationPlanner()
        self.now = NOON
        self.language = "fr"

    def after(self, minutes: float, home=None, **rooms):
        """Move forward and return the message sent."""

        self.now += timedelta(minutes=minutes)
        sent = self.planner.update(
            self.config, self.now, home or make_recommendation(), rooms, language=self.language
        )
        return (sent.title, sent.message) if sent else None

    def test_waits_then_says_it_once(self) -> None:
        bedroom = room("Chambre", "open_windows")
        self.assertIsNone(self.after(0, a=bedroom))
        self.assertIsNone(self.after(10, a=bedroom))
        self.assertEqual(self.after(5, a=bedroom), ("Ouvrir les fenêtres", "Chambre · 19° dehors"))
        for _ in range(40):
            self.assertIsNone(self.after(10, a=bedroom))

    def test_rooms_share_one_line(self) -> None:
        self.after(0, a=room("Chambre", "open_windows"), b=room("Bureau"))
        rooms = {"a": room("Chambre", "open_windows"), "b": room("Bureau", "open_windows")}
        self.after(8, **rooms)
        self.assertEqual(self.after(7, **rooms), ("Ouvrir les fenêtres", "Chambre, Bureau · 19° dehors"))
        self.assertIsNone(self.after(10, **rooms))

    def test_closed_windows_stay_quiet(self) -> None:
        """In winter the advice goes back to "close" many times a day."""

        for _ in range(30):
            self.assertIsNone(self.after(20, a=room("Chambre", "close_windows")))
            self.assertIsNone(self.after(20, a=room("Chambre")))

    def test_close_follows_open(self) -> None:
        self.after(0, a=room("Chambre", "open_windows"))
        self.after(15, a=room("Chambre", "open_windows"))
        self.after(60, a=room("Chambre", "close_windows", outside=27))
        self.assertEqual(
            self.after(15, a=room("Chambre", "close_windows", outside=27)),
            ("Fermer les fenêtres", "Chambre · 27° dehors"),
        )
        self.after(5, a=room("Chambre", "open_windows"))
        self.assertIsNone(self.after(30, a=room("Chambre", "open_windows")))
        self.assertIsNotNone(self.after(90, a=room("Chambre", "open_windows")))

    def test_rain_does_not_wait_even_at_night(self) -> None:
        self.now = NOON.replace(hour=22)
        self.after(0, a=room("Chambre", "open_windows"))
        self.after(15, a=room("Chambre", "open_windows"))
        self.assertEqual(
            self.after(180, a=room("Chambre", "close_windows", "rain_detected")),
            ("Fermer les fenêtres", "Chambre · pluie"),
        )

    def test_quiet_at_night_then_told_in_the_morning(self) -> None:
        self.now = NOON.replace(hour=23)
        for _ in range(47):
            self.assertIsNone(self.after(10, a=room("Chambre", "open_windows")))
        self.assertIsNotNone(self.after(10, a=room("Chambre", "open_windows")))

    def test_laundry_once_a_day(self) -> None:
        plan = {"dry_at": "2027-07-10T14:15:00+02:00", "bring_in_before": "2027-07-10T21:00:00+02:00"}
        good = make_recommendation(good_for_laundry=True, details={"laundry_plan": plan})
        self.after(0, good)
        self.assertEqual(self.after(15, good), ("Étendre le linge", "Sec vers 14:15, à rentrer avant 21:00"))
        self.after(60)
        self.after(60, good)
        self.assertIsNone(self.after(60, good))
        self.assertIsNotNone(self.after(21 * 60, good))

    def test_several_actions(self) -> None:
        self.language = "en"
        rooms = {"a": room("Bedroom", "open_windows"), "b": room("Office", "close_covers", outside=30)}
        self.after(0, **rooms)
        title, message = self.after(15, **rooms)
        self.assertEqual(title, "AtmosLogic")
        self.assertEqual(
            message.splitlines(), ["Open the windows: Bedroom · 19° outside", "Close the covers: Office · 30° outside"]
        )

    def test_switches(self) -> None:
        self.config = make_config(notify_room_recommendations=True, notify_window_open=False)
        self.after(0, a=room("Chambre", "open_windows"))
        self.assertIsNone(self.after(15, a=room("Chambre", "open_windows")))
        self.after(5, a=room("Chambre", "close_windows"))
        self.assertIsNotNone(self.after(15, a=room("Chambre", "close_windows")))
        self.config = make_config(notifications_enabled=False)
        self.assertIsNone(self.after(600, a=room("Chambre", "open_windows")))

    def test_home_without_rooms(self) -> None:
        self.config = make_config(notify_summary=True)
        home = room("", "open_windows")
        self.after(0, home, a=room("Chambre", "open_windows"))
        self.assertEqual(
            self.after(15, home)[1].splitlines(), ["Ouvrir les fenêtres : 19° dehors", "Maison : confort"]
        )

    def test_restart_does_not_repeat(self) -> None:
        self.after(0, a=room("Chambre", "open_windows"))
        self.after(15, a=room("Chambre", "open_windows"))
        saved = self.planner.as_dict()
        self.planner = NotificationPlanner()
        self.planner.restore(saved | {"broken": ["x"]})
        self.after(1, a=room("Chambre", "open_windows"))
        self.assertIsNone(self.after(60, a=room("Chambre", "open_windows")))


if __name__ == "__main__":
    unittest.main()
