"""Tests of the airing advice."""

import unittest

from custom_components.atmoslogic.airing import absolute_humidity, advise


class AiringTest(unittest.TestCase):
    def test_absolute_humidity(self):
        self.assertAlmostEqual(absolute_humidity(20, 100), 17.3, delta=0.2)

    def test_cold_wet_outside_still_dries_the_house(self):
        advice = advise(19, 80, 5, 95)
        self.assertEqual((advice.advice, advice.minutes, advice.mould_risk), ("air_now", 10, "high"))

    def test_other_answers(self):
        self.assertEqual(advise(20, 45, 5, 90).advice, "not_needed")
        self.assertEqual(advise(24, 65, 22, 85).advice, "no_gain")
        self.assertEqual(advise(19, 80, 5, 95, strong_wind=True).advice, "too_windy")
        self.assertEqual(advise(19, None, 5, 95).advice, "unknown")

    def test_shorter_when_colder(self):
        self.assertLess(advise(19, 80, 0, 90).minutes, advise(19, 90, 12, 80).minutes)


if __name__ == "__main__":
    unittest.main()
