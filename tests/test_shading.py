"""Tests of the sun on the windows."""

from datetime import datetime, timedelta, timezone
import unittest

from custom_components.atmoslogic.models import AtmosLogicInput
from custom_components.atmoslogic.recommendation_engine import compute_recommendation
from custom_components.atmoslogic.shading import WindowSun, clear_sky, sun_direction, window_sun
from tests.test_notifications import make_config

LAT, LON = 49.6, 4.3
SUMMER = datetime(2027, 7, 10, tzinfo=timezone(timedelta(hours=2)))
WINTER = datetime(2026, 12, 31, tzinfo=timezone(timedelta(hours=1)))


def sun(windows, day, hour, minute=0):
    return window_sun(windows, day.replace(hour=hour, minute=minute), LAT, LON)


class SunTest(unittest.TestCase):
    def test_direction(self):
        # Home Assistant gave 169.02 and 17.01 at 12:02 for the same place.
        elevation, azimuth = sun_direction(WINTER.replace(hour=12, minute=2), LAT, LON)
        self.assertAlmostEqual(azimuth, 169, delta=0.7)
        self.assertAlmostEqual(elevation, 17, delta=0.4)
        self.assertLess(sun_direction(SUMMER.replace(hour=8), LAT, LON)[1], 90)
        self.assertGreater(sun_direction(SUMMER.replace(hour=20), LAT, LON)[1], 270)

    def test_south(self):
        noon = sun(["south"], SUMMER, 13)
        self.assertTrue(noon.now)
        self.assertEqual(noon.until.hour, 16)
        morning = sun(["south"], SUMMER, 8)
        self.assertFalse(morning.now or morning.soon)
        self.assertEqual(morning.next_start.hour, 11)

    def test_north(self):
        self.assertFalse(sun(["north"], SUMMER, 13).now)
        self.assertIsNone(sun(["north"], WINTER, 8).next_start)
        # The low sun of a summer evening is too short to move the covers.
        self.assertIsNone(sun(["north"], SUMMER, 13).next_start)

    def test_east_then_west(self):
        both = ["east", "west"]
        self.assertTrue(sun(both, SUMMER, 9).now)
        self.assertTrue(sun(both, SUMMER, 18).now)
        self.assertTrue(sun(["west"], SUMMER, 18).now)
        self.assertFalse(sun(["west"], SUMMER, 9).now)

    def test_soon(self):
        start = sun(["west"], SUMMER, 9).next_start
        self.assertTrue(window_sun(["west"], start - timedelta(minutes=30), LAT, LON).soon)
        self.assertFalse(window_sun(["west"], start - timedelta(minutes=90), LAT, LON).soon)

    def test_clear_sky(self):
        self.assertAlmostEqual(clear_sky(62), 910, delta=30)
        self.assertEqual(clear_sky(-1), 0)


class CoversTest(unittest.TestCase):
    def cover(self, lit=False, soon=False, **values):
        data = {
            "indoor_temperature": 24, "outdoor_temperature": 25, "target_temperature": 21, "comfort_margin": 0.5,
            "weather_temperature_forecast_high": 30, "sunshine": 0.9, "sun_above_horizon": True,
        } | values
        reading = AtmosLogicInput(**data, window_sun=WindowSun(lit, lit or soon))
        return compute_recommendation(make_config(), reading).cover_recommendation

    def test_warm_day(self):
        self.assertEqual(self.cover(lit=True), "close")
        self.assertEqual(self.cover(soon=True), "close")
        self.assertEqual(self.cover(), "open")
        self.assertEqual(self.cover(lit=True, sunshine=0.2), "neutral")
        self.assertEqual(self.cover(outdoor_temperature=33), "close")
        self.assertEqual(self.cover(lit=True, sun_above_horizon=False), "neutral")

    def test_cool_morning_before_a_hot_day(self):
        self.assertEqual(self.cover(lit=True, indoor_temperature=21, outdoor_temperature=17), "close")

    def test_winter(self):
        cold = {"indoor_temperature": 17, "outdoor_temperature": 6, "weather_temperature_forecast_high": 8}
        self.assertEqual(self.cover(lit=True, **cold), "open")
        self.assertEqual(self.cover(**cold), "neutral")
        self.assertEqual(self.cover(lit=True, sunshine=0.1, **cold), "neutral")

    def test_wind(self):
        self.assertEqual(self.cover(wind_speed=60), "close")


if __name__ == "__main__":
    unittest.main()
