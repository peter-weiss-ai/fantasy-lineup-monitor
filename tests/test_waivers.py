"""Waivers: bid tiers, the next waiver run with an injected clock, emergency adds, drops, lineup gain."""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from helpers import at, player, snapshot

from lineup_monitor.model import Roster
from lineup_monitor.value import Estimate
from lineup_monitor.waivers import (drop_candidates, lineup_gain, next_waiver_run, pick_emergency_add,
                                    rank_free_agents, suggest_bid, unlocked_at)

UTC = timezone.utc


class BidTest(unittest.TestCase):
    def test_tiers(self):
        cases = [(250_000, (20, 30)), (200_000, (20, 30)), (199_999, (12, 20)), (100_000, (12, 20)),
                 (50_000, (5, 12)), (30_000, (5, 12)), (10_000, (2, 5)), (5_000, (2, 5)), (4_999, (1, 2)),
                 (0, (1, 2)), (None, (1, 2))]
        for count, expected in cases:
            with self.subTest(count=count):
                self.assertEqual(suggest_bid(count, 100), expected)

    def test_a_negative_count_is_treated_as_zero(self):
        self.assertEqual(suggest_bid(-5, 100), (1, 2))

    def test_no_budget_means_no_bid(self):
        self.assertIsNone(suggest_bid(250_000, 0))
        self.assertIsNone(suggest_bid(250_000, -5))

    def test_small_budget_still_gives_a_whole_number_range(self):
        self.assertEqual(suggest_bid(0, 3), (1, 1))
        self.assertEqual(suggest_bid(250_000, 7), (1, 2))


class NextWaiverRunTest(unittest.TestCase):
    def test_weekly_run_from_each_weekday(self):
        # Mon 11 Nov 2030 through Sun 17 Nov, at noon UTC; runs Tuesdays at 10:00 UTC.
        expected = {11: 12, 12: 19, 13: 19, 14: 19, 15: 19, 16: 19, 17: 19}
        for day, run_day in expected.items():
            with self.subTest(day=day):
                run = next_waiver_run(datetime(2030, 11, day, 12, tzinfo=UTC), {1}, (10, 0), UTC)
                self.assertEqual(run, datetime(2030, 11, run_day, 10, tzinfo=UTC))
                self.assertEqual(run.weekday(), 1)

    def test_run_time_boundary_is_strictly_after_now(self):
        self.assertEqual(next_waiver_run(at("2030-11-12T09:59:00"), {1}, (10, 0), UTC), at("2030-11-12T10:00:00"))
        self.assertEqual(next_waiver_run(at("2030-11-12T10:00:00"), {1}, (10, 0), UTC), at("2030-11-19T10:00:00"))

    def test_several_run_days_in_the_league_zone(self):
        league = timezone(timedelta(hours=-8))
        days = {1, 3, 5}                                       # Tuesday, Thursday and Saturday at 03:30
        monday = next_waiver_run(at("2030-11-11T12:00:00"), days, (3, 30), league)        # Mon 04:00 local
        self.assertEqual(monday, datetime(2030, 11, 12, 3, 30, tzinfo=league))
        before_run = next_waiver_run(at("2030-11-16T08:00:00"), days, (3, 30), league)    # Sat 00:00 local
        self.assertEqual(before_run, datetime(2030, 11, 16, 3, 30, tzinfo=league))
        after_run = next_waiver_run(at("2030-11-16T12:00:00"), days, (3, 30), league)     # Sat 04:00 local
        self.assertEqual(after_run, datetime(2030, 11, 19, 3, 30, tzinfo=league))
        sunday_night = next_waiver_run(at("2030-11-18T03:00:00"), days, (3, 30), league)  # Sun 19:00 local
        self.assertEqual(sunday_night, datetime(2030, 11, 19, 3, 30, tzinfo=league))

    def test_no_days_is_an_error(self):
        with self.assertRaises(ValueError):
            next_waiver_run(at("2030-11-11T12:00:00"), set(), (10, 0), UTC)


class UnlockedTest(unittest.TestCase):
    def test_kickoff_boundary(self):
        kick = {"WIL": at("2030-10-06T18:00:00")}
        self.assertTrue(unlocked_at(player("a", "RB"), kick, at("2030-10-06T17:59:59")))
        self.assertFalse(unlocked_at(player("a", "RB"), kick, at("2030-10-06T18:00:00")))
        self.assertTrue(unlocked_at(player("a", "RB", team="CST"), kick, at("2030-10-06T19:00:00")))


class EmergencyAddTest(unittest.TestCase):
    def setUp(self):
        self.kick = {"WIL": at("2030-10-06T18:00:00"), "LAK": at("2030-10-03T00:15:00")}
        self.pool = [player("taken", "K"), player("wr", "WR"), player("backup", "K", depth=2),
                     player("hurt", "K", status="IR"), player("bye", "K", team="GRN"),
                     player("early", "K", team="LAK"), player("good", "K"), player("next", "K", team="CST")]
        trending = tuple((p.player_id, 1000 - i) for i, p in enumerate(self.pool))
        self.snap = snapshot(self.pool, ["0"], slots=("K",), trending=trending,
                             rostered=frozenset({"taken"}), bye_teams=frozenset({"GRN"}))

    def test_first_trending_player_who_passes_every_check_wins(self):
        pick = pick_emergency_add("K", self.snap, self.kick, at("2030-10-05T12:00:00"))
        self.assertEqual(pick, ("good", 994))

    def test_exclusions_and_no_candidate(self):
        run = at("2030-10-05T12:00:00")
        self.assertEqual(pick_emergency_add("K", self.snap, self.kick, run, exclude={"good"})[0], "next")
        self.assertIsNone(pick_emergency_add("K", self.snap, self.kick, run, exclude={"good", "next"}))
        self.assertIsNone(pick_emergency_add("TE", self.snap, self.kick, run))

    def test_a_claim_that_runs_after_kickoff_cannot_help(self):
        self.assertEqual(pick_emergency_add("K", self.snap, self.kick, at("2030-10-06T19:00:00"))[0], "next")

    def test_without_a_trending_candidate_the_best_projected_free_agent_is_chosen(self):
        projections = {"good": 7.0, "next": 9.0, "hurt": 20.0, "backup": 15.0, "bye": 12.0, "taken": 30.0}
        snap = replace(self.snap, trending=(), projections=projections)

        def estimate(pid):
            return Estimate(projections.get(pid, 0.0), projections.get(pid))

        run = at("2030-10-05T12:00:00")
        self.assertEqual(pick_emergency_add("K", snap, self.kick, run, estimate=estimate), ("next", None))
        self.assertEqual(pick_emergency_add("K", snap, self.kick, run, exclude={"next"}, estimate=estimate),
                         ("good", None))
        self.assertIsNone(pick_emergency_add("K", snap, self.kick, run))   # no estimate, no fallback
        no_data = replace(snap, projections={})
        self.assertIsNone(pick_emergency_add("K", no_data, self.kick, run, estimate=estimate))


class DropOrderTest(unittest.TestCase):
    def test_established_players_first_then_flagged_ones(self):
        pool = [player("s", "RB"), player("low", "RB"), player("mid", "WR"), player("young", "WR", years=1),
                player("hurt", "WR", status="Out"), player("played", "RB", team="LAK")]
        snap = snapshot(pool, ["s"], bench=["low", "mid", "young", "hurt", "played"], slots=("RB",))
        values = {"s": 10.0, "low": 2.0, "mid": 5.0, "young": 1.0, "hurt": 0.0, "played": 0.5}
        kick = {"LAK": at("2030-10-03T00:15:00")}
        order = drop_candidates(snap, ["s"], values, kick, at("2030-10-05T12:00:00"))
        self.assertEqual(order, [("low", None), ("mid", None), ("hurt", "out"), ("young", "early_career")])

    def test_a_bye_week_zero_never_decides_a_drop(self):
        # "star" is on bye and projects nothing this week; his recent form says what he is usually worth.
        pool = [player("s", "RB"), player("star", "RB", team="GRN"), player("depth", "WR"),
                player("bye_k", "K", team="GRN"), player("unknown", "WR", team="GRN")]
        snap = snapshot(pool, ["s"], bench=["star", "depth", "bye_k", "unknown"], slots=("RB",),
                        bye_teams=frozenset({"GRN"}))
        values = {"s": 10.0, "star": 0.0, "depth": 6.0, "bye_k": 0.0, "unknown": 0.0}
        form = {"star": 14.4, "bye_k": 4.5, "depth": 5.0}
        order = drop_candidates(snap, ["s"], values, {}, at("2030-10-05T12:00:00"), form)
        # The kicker on bye is still a sensible drop: his usual output is the lowest on the bench.
        self.assertEqual(order, [("bye_k", None), ("depth", None), ("star", None), ("unknown", "bye")])
        # Without form, a player on bye is flagged for a human look rather than offered as a free drop.
        order = drop_candidates(snap, ["s"], values, {}, at("2030-10-05T12:00:00"))
        self.assertEqual(order, [("depth", None), ("bye_k", "bye"), ("star", "bye"), ("unknown", "bye")])


class LineupGainTest(unittest.TestCase):
    slots = ("RB", "WR", "FLEX")

    def test_running_back_adds_full_value_when_the_rb_slot_is_empty(self):
        pool = [player("w1", "WR"), player("w2", "WR"), player("new", "RB")]
        snap = snapshot(pool, ["0", "w1", "w2"], slots=self.slots)
        self.assertEqual(lineup_gain("new", 6.0, snap, {"w1": 10.0, "w2": 8.0}, set()), 6.0)

    def test_receiver_adds_nothing_when_wr_and_flex_hold_better_players(self):
        pool = [player("r", "RB"), player("w1", "WR"), player("w2", "WR"), player("new", "WR")]
        snap = snapshot(pool, ["r", "w1", "w2"], slots=self.slots)
        self.assertEqual(lineup_gain("new", 9.0, snap, {"r": 10.0, "w1": 12.0, "w2": 11.0}, set()), 0.0)

    def test_rank_free_agents_by_gain_and_skip_ineligible(self):
        pool = [player("r", "RB"), player("w", "WR"), player("fa_rb", "RB"), player("fa_wr", "WR"),
                player("fa_out", "RB", status="Out"), player("fa_qb2", "QB", depth=2), player("fa_none", "RB")]
        projections = {"fa_rb": 14.0, "fa_wr": 9.0, "fa_out": 20.0, "fa_qb2": 25.0}
        snap = snapshot(pool, ["r", "w", "0"], slots=self.slots, projections=projections)
        values = {"r": 10.0, "w": 8.0}

        def estimate(pid):
            return Estimate(projections[pid], projections[pid])

        ranked = rank_free_agents(snap, values, estimate, set(), {}, at("2030-10-05T12:00:00"), min_gain=2.5)
        self.assertEqual([(pid, gain) for pid, gain, _ in ranked], [("fa_rb", 14.0), ("fa_wr", 9.0)])
        ranked = rank_free_agents(snap, values, estimate, set(), {}, at("2030-10-05T12:00:00"), min_gain=10)
        self.assertEqual([pid for pid, _, _ in ranked], ["fa_rb"])

    def test_shortlist_is_per_position_so_high_raw_numbers_do_not_crowd_out_a_real_gain(self):
        qbs = [player(f"qb{i}", "QB") for i in range(30)]   # more than a cross-position cut of 25 would keep
        pool = [player("q", "QB"), player("r", "RB"), player("fa_rb", "RB")] + qbs
        projections = dict({p.player_id: 20.0 + i * 0.3 for i, p in enumerate(qbs)}, fa_rb=7.0)  # all below "q"
        snap = snapshot(pool, ["q", "r"], slots=("QB", "RB"), projections=projections)

        def estimate(pid):
            return Estimate(projections[pid], projections[pid])

        ranked = rank_free_agents(snap, {"q": 30.0, "r": 3.0}, estimate, set(), {}, at("2030-10-05T12:00:00"),
                                  per_position=5)
        self.assertEqual([(pid, gain) for pid, gain, _ in ranked], [("fa_rb", 4.0)])

    def test_a_pending_claim_counts_as_rostered(self):
        pool = [player("r", "RB"), player("claimed", "K"), player("other_k", "K")]
        snap = snapshot(pool, ["r", "0"], slots=("RB", "K"))
        values = {"r": 10.0, "claimed": 9.0}
        self.assertEqual(lineup_gain("other_k", 8.0, snap, values, set()), 8.0)
        self.assertEqual(lineup_gain("other_k", 8.0, snap, values, set(), pending=["claimed"]), 0.0)
        self.assertEqual(lineup_gain("other_k", 11.0, snap, values, set(), pending=["claimed"]), 2.0)

        def estimate(pid):
            return Estimate({"claimed": 9.0, "other_k": 8.0}[pid], 8.0)

        snap = replace(snap, projections={"claimed": 9.0, "other_k": 8.0})
        ranked = rank_free_agents(snap, values, estimate, set(), {}, at("2030-10-05T12:00:00"), pending=["claimed"])
        self.assertEqual(ranked, [])

    def test_roster_record_is_not_changed(self):
        roster = Roster("u1", ("r",), ("r",))
        pool = [player("r", "RB"), player("new", "RB")]
        snap = snapshot(pool, ["r"], slots=("RB", "FLEX"), roster=roster)
        lineup_gain("new", 5.0, snap, {"r": 4.0}, set())
        self.assertEqual(snap.roster.players, ("r",))


if __name__ == "__main__":
    unittest.main()
