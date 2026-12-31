"""Tests of the drying simulation."""

from datetime import datetime, timedelta, timezone
import math
import unittest

from custom_components.atmoslogic.drying import (
    LOADS,
    DryingSetup,
    WeatherHour,
    plan,
    rate,
    simulate,
    sun_position,
)

TZ = timezone(timedelta(hours=2))
SUMMER = datetime(2027, 7, 10, tzinfo=TZ)


def weather(day=SUMMER, low=15, high=27, dry=45, wet=85, wind=10, sky="sunny", rain=(), step=1):
    hours = []
    for hour in range(0, 72, step):
        warm = 0.5 + 0.5 * math.cos((hour % 24 - 15) / 24 * 2 * math.pi)
        raining = hour in rain
        hours.append(
            WeatherHour(
                day + timedelta(hours=hour),
                low + (high - low) * warm,
                wet - (wet - dry) * warm,
                wind,
                "rainy" if raining else sky,
                1.0 if raining else 0.0,
            )
        )
    return hours


def setup(**changes):
    return DryingSetup(49.6, 4.3, **changes)


def hang(hour, hours=None, load="normal", **changes):
    return simulate(hours or weather(), SUMMER + timedelta(hours=hour), LOADS[load], setup(**changes))


class DryingTest(unittest.TestCase):
    def test_summer_morning_dries_fast(self):
        result = hang(9)
        self.assertLess(result.dry_at - result.start, timedelta(hours=3))
        self.assertEqual(result.end_reason, "night")
        self.assertEqual(rate(result)[0], "excellent")

    def test_never_at_night(self):
        for hour in (0, 3, 22, 23):
            result = hang(hour)
            self.assertIsNone(result.dry_at, hour)
            self.assertEqual((rate(result)[0], result.end_reason), ("impossible", "night"))

    def test_not_just_before_night(self):
        result = hang(20)
        self.assertIsNone(result.dry_at)
        self.assertEqual(result.end_reason, "night")
        self.assertNotIn(rate(result)[0], ("excellent", "good"))

    def test_rain_stops_everything(self):
        result = hang(9, weather(rain=(10,)))
        self.assertIsNone(result.dry_at)
        self.assertEqual((result.end.hour, result.end_reason), (10, "rain"))
        self.assertIsNotNone(hang(9, weather(rain=(10,)), covered=True).dry_at)

    def test_bring_in_before_the_rain(self):
        result = hang(9, weather(rain=(16,)))
        self.assertIsNotNone(result.dry_at)
        self.assertEqual((result.end.hour, result.end_reason), (16, "rain"))

    def test_where_the_line_is_matters(self):
        def hours(**changes):
            result = hang(8, **changes)
            return (result.dry_at - result.start).total_seconds()

        self.assertLess(hours(sun="morning"), hours(sun="afternoon"))
        self.assertLess(hours(sun="all_day"), hours(sun="shade"))
        self.assertLess(hours(wind="exposed"), hours(wind="sheltered"))
        self.assertLess(hang(8, load="light").dry_at, hang(8, load="heavy").dry_at)

    def test_cold_fog_does_not_dry(self):
        hours = weather(low=1, high=3, dry=97, wet=100, wind=2, sky="fog")
        self.assertIsNone(hang(10, hours).dry_at)
        self.assertIn(rate(hang(10, hours))[0], ("poor", "impossible"))

    def test_next_good_time(self):
        rainy_day = weather(rain=range(0, 24))
        now = SUMMER + timedelta(hours=10, minutes=5)
        advice = plan(rainy_day, now, LOADS["normal"], setup())
        self.assertIsNone(advice.now.dry_at)
        self.assertEqual(advice.best.start.day, 11)
        self.assertIn(advice.best.start.hour, range(7, 14))
        all_rain = weather(rain=range(72))
        self.assertIsNone(plan(all_rain, now, LOADS["normal"], setup()).best)

    def test_evening_question_gives_tomorrow_morning(self):
        advice = plan(weather(), SUMMER + timedelta(hours=21), LOADS["normal"], setup(sun="morning"))
        self.assertEqual(advice.best.start.day, 11)

    def test_three_hour_forecasts(self):
        coarse = hang(9, weather(step=3))
        fine = hang(9)
        self.assertLess(abs(coarse.dry_at - fine.dry_at), timedelta(minutes=45))

    def test_unknown_future(self):
        self.assertEqual(hang(9, weather()[:10]).end_reason, "forecast_end")
        self.assertEqual(simulate([], SUMMER, 0.3, setup()).end_reason, "forecast_end")

    def test_sun(self):
        # Solar noon near Reims is around 13:49 in summer time.
        elevation, angle = sun_position(SUMMER + timedelta(hours=13, minutes=49), 49.6, 4.3)
        self.assertAlmostEqual(angle, 0, delta=1)
        self.assertAlmostEqual(elevation, 62.6, delta=0.5)
        self.assertLess(sun_position(SUMMER + timedelta(hours=8), 49.6, 4.3)[1], 0)


if __name__ == "__main__":
    unittest.main()
