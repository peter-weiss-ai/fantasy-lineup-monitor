"""Valuation: play probability, role trend, the blend, implied team totals."""
import unittest

from helpers import player, usage

from lineup_monitor.model import WeekUsage, play_probability
from lineup_monitor.value import (expected_points, market_factor, parse_implied_totals, recency_weighted,
                                  role_trend)


class PlayProbabilityTest(unittest.TestCase):
    def test_discounts(self):
        self.assertEqual(play_probability("Questionable"), 0.75)
        self.assertEqual(play_probability("QUESTIONABLE"), 0.75)
        self.assertEqual(play_probability("Doubtful"), 0.25)
        self.assertEqual(play_probability("Out"), 0.0)
        self.assertEqual(play_probability("IR"), 0.0)
        self.assertEqual(play_probability(None), 1.0)
        self.assertEqual(play_probability(""), 1.0)

    def test_discount_flows_through_expected_points(self):
        for status, expected in ((None, 10.0), ("Questionable", 7.5), ("Doubtful", 2.5), ("Out", 0.0)):
            with self.subTest(status=status):
                est = expected_points(player("a", "WR", status=status), 10.0)
                self.assertEqual(est.value, expected)
                self.assertEqual(est.play_probability, play_probability(status))


class RoleTrendTest(unittest.TestCase):
    def test_steady_starters_with_a_dip_week_stay_steady(self):
        # Endpoint comparisons would call both of these rising (+26 and +19 points of snap share).
        self.assertEqual(role_trend(usage([5, 5, 5, 5], [40, 61, 52, 66], [5, 6, 5, 6])), "steady")
        self.assertEqual(role_trend(usage([5, 5, 5, 5], [62, 70, 69, 81], [5, 6, 5, 6])), "steady")

    def test_genuine_promotion_is_rising(self):
        self.assertEqual(role_trend(usage([2, 3, 11, 14], [24, 30, 68, 74], [2, 3, 7, 8])), "rising")

    def test_more_snaps_with_collapsing_touches_is_not_rising(self):
        self.assertEqual(role_trend(usage([9, 8, 3, 2], [30, 35, 70, 75], [10, 9, 2, 1])), "steady")

    def test_falling_and_unknown(self):
        self.assertEqual(role_trend(usage([9, 9, 4, 3], [80, 78, 50, 45], [8, 8, 4, 3])), "falling")
        self.assertEqual(role_trend(usage([9], [80], [8])), "unknown")
        self.assertEqual(role_trend(usage([9, 9])), "unknown")          # no snap data at all

    def test_games_not_played_are_ignored(self):
        weeks = (WeekUsage(1, 0.0, 0.0, 0, played=False), WeekUsage(2, 9.0, 60.0, 6), WeekUsage(3, 9.0, 62.0, 6))
        self.assertEqual(role_trend(weeks), "steady")


class BlendTest(unittest.TestCase):
    def test_recency_weighting(self):
        self.assertAlmostEqual(recency_weighted([10.0, 0.0]), 10 / 3)
        self.assertAlmostEqual(recency_weighted([4.0]), 4.0)

    def test_rising_role_leans_on_the_last_two_games(self):
        history = usage([2, 3, 12, 14], [24, 30, 68, 74], [2, 3, 7, 8])
        est = expected_points(player("a", "WR"), 6.0, history)
        self.assertEqual(est.trend, "rising")
        self.assertEqual(est.form, 13.0)
        self.assertEqual(est.value, round(0.75 * 13.0 + 0.25 * 6.0, 2))

    def test_falling_role_leans_on_the_projection(self):
        history = usage([12, 12, 4, 4], [80, 78, 50, 45], [8, 8, 4, 3])
        est = expected_points(player("a", "WR"), 8.0, history)
        self.assertEqual(est.trend, "falling")
        self.assertEqual(est.value, round(0.25 * recency_weighted([12, 12, 4, 4]) + 0.75 * 8.0, 2))

    def test_missing_pieces(self):
        self.assertEqual(expected_points(player("a", "WR"), None).value, 0.0)
        self.assertEqual(expected_points(player("a", "WR"), 7.0, usage([20.0])).value, 7.0)   # one game is not form
        self.assertEqual(expected_points(player("a", "WR"), None, usage([6.0, 9.0])).value, 8.0)


class ImpliedTotalsTest(unittest.TestCase):
    def implied(self, line, total=47.5, aliases=None, home="WIL", away="FRN"):
        game = {"home": home, "away": away, "total": total}
        if line is not None:
            game["line"] = line
        return parse_implied_totals([game], aliases)

    def test_favorite_and_underdog(self):
        implied, opponents = self.implied("WIL -3")
        self.assertEqual(implied, {"WIL": 25.25, "FRN": 22.25})
        self.assertEqual(opponents, {"WIL": "FRN", "FRN": "WIL"})
        self.assertEqual(self.implied("FRN +3")[0], {"WIL": 25.25, "FRN": 22.25})

    def test_even_missing_and_unreadable_lines_split_the_total(self):
        for line in ("EVEN", "PK", None, "", "WIL abc", "CST -4", "-3"):
            with self.subTest(line=line):
                self.assertEqual(self.implied(line)[0], {"WIL": 23.75, "FRN": 23.75})

    def test_a_spread_as_large_as_the_total_is_not_trusted(self):
        # It would give one team zero or negative points, so the total is split evenly instead.
        for line in ("WIL -47.5", "WIL -60", "FRN +50", "WIL nan", "WIL -inf"):
            with self.subTest(line=line):
                self.assertEqual(self.implied(line)[0], {"WIL": 23.75, "FRN": 23.75})
        self.assertEqual(self.implied("WIL -47")[0], {"WIL": 47.25, "FRN": 0.25})

    def test_missing_total_keeps_opponents_but_no_implied_points(self):
        for total in (None, 0, "47.5", True, 10 ** 400):
            with self.subTest(total=total):
                implied, opponents = self.implied("WIL -3", total=total)
                self.assertEqual(implied, {})
                self.assertEqual(opponents["WIL"], "FRN")

    def test_team_aliases(self):
        implied, _ = self.implied("lks -2", total=40.0, aliases={"LKS": "LAK"}, home="LKS", away="frn")
        self.assertEqual(implied, {"LAK": 21.0, "FRN": 19.0})

    def test_junk_rows_are_skipped(self):
        self.assertEqual(parse_implied_totals("not a list"), ({}, {}))
        self.assertEqual(parse_implied_totals([None, {"home": "WIL", "away": "WIL", "total": 40}]), ({}, {}))

    def test_market_factor(self):
        implied, opponents = {"WIL": 25.0, "FRN": 20.0}, {"WIL": "FRN", "FRN": "WIL"}
        self.assertAlmostEqual(market_factor(player("a", "WR", team="WIL"), implied, opponents), (25 / 22.5) ** 0.5)
        self.assertAlmostEqual(market_factor(player("d", "DEF", team="WIL"), implied, opponents), (22.5 / 20) ** 0.5)
        self.assertEqual(market_factor(player("a", "WR", team="WIL"), {}, {}), 1.0)
        self.assertEqual(market_factor(player("a", "WR", team="CST"), implied, opponents), 1.0)
        self.assertEqual(market_factor(player("d", "DEF", team="CST"), implied, opponents), 1.0)


if __name__ == "__main__":
    unittest.main()
