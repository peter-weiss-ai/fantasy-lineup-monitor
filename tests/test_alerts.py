"""Decisions: only facts are certain, keys are stable, dedupe sends each action set once, text is separate."""
import json
import os
import random
import unittest
from dataclasses import replace

from helpers import FIXTURE, at, player, snapshot

from lineup_monitor.alerts import Decision, as_dict, build_report, is_state, plan_alert, render_text
from lineup_monitor.config import Rules, load_config
from lineup_monitor.model import Player, Roster
from lineup_monitor.sources import FixtureSource, load_snapshot

RULES = Rules(waiver_days=(0, 1, 2, 3, 4, 5, 6), waiver_time=(12, 0))
SATURDAY = at("2030-10-05T15:00:00")


def fixture_report(**changes):
    config = load_config(os.path.join(FIXTURE, "config.json"))
    snap = load_snapshot(FixtureSource(FIXTURE), config.owner, config.inputs)
    snap = replace(snap, **changes) if changes else snap
    return build_report(snap, config.clock, config.rules), snap, config


class FixtureReportTest(unittest.TestCase):
    def test_certain_decisions_are_exactly_the_facts(self):
        report, _, _ = fixture_report()
        certain = [(d.kind, d.slot, d.reason) for d in report.decisions if d.certain]
        self.assertEqual(certain, [("start", "RB", "bye"), ("start", "TE", "out"), ("start", "FLEX", "empty"),
                                   ("add", "K", "bye")])

    def test_emergency_add_fires_and_skips_ineligible_trending_players(self):
        report, _, _ = fixture_report()
        (add,) = [d for d in report.decisions if d.kind == "add"]
        # The three most-added kickers are rostered, a backup and already locked; the fourth is chosen.
        self.assertEqual((add.player_in, add.facts["adds_24h"], add.facts["bid"]), ("p33", 18900, (1, 3)))
        self.assertNotIn("drop", add.facts)  # the roster has an open spot

    def test_advice_is_never_certain(self):
        report, _, _ = fixture_report()
        advice = {d.kind for d in report.decisions if not d.certain}
        self.assertEqual(advice, {"game_time", "upgrade", "waiver"})
        (game_time,) = [d for d in report.decisions if d.kind == "game_time"]
        self.assertEqual((game_time.player_out, game_time.player_in), ("p04", "p11"))
        self.assertEqual(game_time.facts["decide_by"], at("2030-11-17T18:00:00"))

    def test_rendering_and_json_come_from_the_same_records(self):
        report, snap, config = fixture_report()
        text = render_text(report, snap.players, config.rules.timezone)
        for heading in ("DO THIS", "WORTH A LOOK", "WAIVER TARGETS", "LINEUP AFTER THE DO THIS MOVES"):
            self.assertIn(heading, text)
        data = json.loads(json.dumps(as_dict(report, snap.players), allow_nan=False))
        self.assertEqual(len(data["decisions"]), len(report.decisions))
        self.assertEqual(len(data["lineup"]), len(snap.slots))
        self.assertEqual([row["player_id"] for row in data["lineup"] if row["needs_claim"]], ["p33"])

    def test_the_lineup_listing_includes_the_claim(self):
        report, snap, config = fixture_report()
        self.assertIn(("K", "p33"), report.lineup)
        self.assertEqual(report.pending, {"p33"})
        text = render_text(report, snap.players, config.rules.timezone)
        self.assertRegex(text, r"K +Arlo Finch \(K-WIL\) +9\.0  after the claim")
        self.assertNotIn("(empty)", text)

    def test_full_roster_add_names_a_drop(self):
        report, _, _ = fixture_report(roster_size=14)
        (add,) = [d for d in report.decisions if d.kind == "add"]
        # The lowest-valued established bench player who can still be dropped before the claim runs is
        # the kicker on bye; the locked running back is never offered as a drop.
        self.assertEqual((add.facts["drop"], add.facts["drop_review"]), ("p14", None))

    def test_a_starter_on_bye_with_a_zero_projection_is_not_the_drop(self):
        # Regression: with a full roster and the running back on bye given 0.0 for this week (as the
        # projections file allows), the emergency kicker claim used to name him as the drop.
        _, snap, _ = fixture_report()
        report, snap, config = fixture_report(roster_size=14, projections=dict(snap.projections, p03=0.0))
        (add,) = [d for d in report.decisions if d.kind == "add"]
        self.assertEqual((add.facts["drop"], add.facts["drop_review"]), ("p14", None))
        text = " ".join(render_text(report, snap.players, config.rules.timezone).split())
        self.assertIn("Drop Remy Falk (K-IRN).", text)
        self.assertNotIn("Drop Marlo Quint", text)

    def test_no_eligible_free_agent_means_unfillable(self):
        _, snap, _ = fixture_report()
        report, _, _ = fixture_report(rostered=snap.rostered | {"p33"})   # the one usable kicker is taken
        self.assertIn(("unfillable", "K"), [(d.kind, d.slot) for d in report.decisions if d.certain])
        self.assertIn(("K", None), report.lineup)

    def test_a_trending_outage_falls_back_to_the_best_free_agent_with_data(self):
        report, snap, config = fixture_report(trending=())
        (add,) = [d for d in report.decisions if d.kind == "add"]
        self.assertEqual((add.player_in, add.facts["adds_24h"]), ("p33", None))
        text = " ".join(render_text(report, snap.players, config.rules.timezone).split())
        self.assertIn("Add Arlo Finch (K-WIL). Not on the trending list.", text)

    def test_waiver_targets_are_measured_after_the_emergency_add(self):
        _, snap, _ = fixture_report()
        spare = Player("p50", "Wes Calder", "K", "RDW", ("K",), None, 1, 4)
        report, _, _ = fixture_report(players=dict(snap.players, p50=spare),
                                      projections=dict(snap.projections, p50=8.0))
        self.assertEqual([d.player_in for d in report.decisions if d.kind == "add"], ["p33"])
        waivers = [d.player_in for d in report.decisions if d.kind == "waiver"]
        self.assertNotIn("p50", waivers)        # the K slot is already filled by the claim above
        self.assertTrue(waivers)

    def test_missing_games_become_a_certain_data_notice(self):
        _, snap, _ = fixture_report()
        problem = "the games file is for week 11, not week 12"
        report, _, _ = fixture_report(games=(), bye_teams=frozenset(), implied={}, opponents={},
                                      games_problem=problem)
        certain = [d for d in report.decisions if d.certain]
        self.assertEqual((certain[0].kind, certain[0].key, certain[0].facts["problem"]),
                         ("data", "data:games_unknown", problem))
        self.assertNotIn("bye", [d.reason for d in certain])   # no bye facts without the games file
        text = render_text(report, snap.players, RULES.timezone)
        self.assertIn("1. Inputs: the games file is for week 11, not week 12.", text)


class CertaintyTest(unittest.TestCase):
    def test_a_projection_gap_alone_never_creates_a_certain_decision(self):
        pool = [player("starter", "WR"), player("bench", "WR")]
        snap = snapshot(pool, ["starter"], bench=["bench"], slots=("WR",),
                        projections={"starter": 4.0, "bench": 40.0})
        report = build_report(snap, SATURDAY, RULES)
        self.assertEqual([d for d in report.decisions if d.certain], [])
        self.assertEqual([(d.kind, d.player_in, d.player_out) for d in report.decisions],
                         [("upgrade", "bench", "starter")])

    def test_a_locked_starter_gets_no_advice(self):
        pool = [player("starter", "WR", team="WIL", status="Out"), player("bench", "WR", team="FRN")]
        snap = snapshot(pool, ["starter"], bench=["bench"], slots=("WR",), projections={"bench": 9.0})
        report = build_report(snap, at("2030-10-06T18:30:00"), RULES)  # WIL-FRN kicked off at 18:00
        self.assertEqual(report.decisions, ())

    def test_an_upgrade_that_needs_a_reshuffle_says_where_he_plays(self):
        pool = [player("r1", "RB"), player("w1", "WR"), player("w2", "WR"), player("rb_bench", "RB")]
        snap = snapshot(pool, ["r1", "w1", "w2"], bench=["rb_bench"], slots=("RB", "WR", "FLEX"),
                        projections={"r1": 15.0, "w1": 4.0, "w2": 9.0, "rb_bench": 12.0})
        report = build_report(snap, SATURDAY, RULES)
        (upgrade,) = [d for d in report.decisions if d.kind == "upgrade"]
        self.assertEqual((upgrade.slot, upgrade.player_in, upgrade.player_out, upgrade.facts["plays"]),
                         ("WR", "rb_bench", "w1", "FLEX"))
        self.assertEqual(upgrade.facts["moves"], (("w2", "FLEX", "WR"),))
        text = " ".join(render_text(report, snap.players, RULES.timezone).split())
        self.assertIn("consider Player rb_bench (RB-WIL) over Player w1 (WR-WIL) (he would play FLEX, with "
                      "Player w2 (WR-WIL) moving from FLEX to WR), 12.0 vs 4.0 expected.", text)

    def test_a_swap_that_needs_a_reshuffle_names_every_move(self):
        pool = [player("a", "RB"), player("b", "RB", status="Out"), player("c", "RB"), player("w", "WR")]
        snap = snapshot(pool, ["a", "b", "c"], bench=["w"], slots=("RB", "RB", "FLEX"),
                        projections={"a": 12.0, "c": 9.0, "w": 7.0})
        report = build_report(snap, SATURDAY, RULES)
        (swap,) = [d for d in report.decisions if d.certain]
        self.assertEqual((swap.slot, swap.player_out, swap.player_in, swap.facts["moves"]),
                         ("RB", "b", "w", (("c", "FLEX", "RB"),)))
        self.assertEqual(swap.key, "start:RB:b:w")       # the moves explain the action; they are not its key
        text = render_text(report, snap.players, RULES.timezone)
        self.assertIn("1. RB: Player b (RB-WIL) is ruled out (Out). Move Player c (RB-WIL) from FLEX to RB and "
                      "start Player w (WR-WIL) at FLEX.", " ".join(text.split()))
        self.assertIn("FLEX  Player w (WR-WIL)", text)

    def test_reshuffles_for_two_gaps_are_described_separately_and_agree(self):
        # Nobody healthy plays RB, so RB stays empty; the WR gap is filled by moving the FLEX receiver to WR
        # and starting the tight end at FLEX. Neither sentence may point at the other gap.
        pool = [player("r", "RB", status="Out"), player("w", "WR", status="Out"), player("w2", "WR"),
                player("t", "TE")]
        snap = snapshot(pool, ["r", "w", "w2"], bench=["t"], slots=("RB", "WR", "FLEX"),
                        projections={"w2": 9.0, "t": 6.0})
        report = build_report(snap, SATURDAY, RULES)
        text = " ".join(render_text(report, snap.players, RULES.timezone).split())
        self.assertIn("1. RB: Player r (RB-WIL) is ruled out (Out). Nobody on the roster can play RB, and no "
                      "eligible free agent", text)
        self.assertIn("2. WR: Player w (WR-WIL) is ruled out (Out). Move Player w2 (WR-WIL) from FLEX to WR and "
                      "start Player t (TE-WIL) at FLEX.", text)
        self.assertEqual(report.lineup, (("RB", None), ("WR", "w2"), ("FLEX", "t")))

    def test_an_add_for_a_slot_left_open_by_a_reshuffle_names_both_slots(self):
        # RB2 is ruled out, the FLEX starter moves to RB, and FLEX is the slot left open.
        pool = [player("a", "RB"), player("b", "RB", status="Out"), player("c", "RB"), player("fa", "WR")]
        snap = snapshot(pool, ["a", "b", "c"], slots=("RB", "RB", "FLEX"), roster_size=10,
                        projections={"a": 12.0, "c": 9.0, "fa": 6.0}, trending=(("fa", 500),))
        report = build_report(snap, SATURDAY, RULES)
        (add,) = [d for d in report.decisions if d.certain]
        self.assertEqual((add.kind, add.slot, add.player_out, add.player_in, add.facts["vacated"]),
                         ("add", "FLEX", "b", "fa", "RB"))
        self.assertEqual(add.key, "add:FLEX:b:fa")
        text = " ".join(render_text(report, snap.players, RULES.timezone).split())
        self.assertIn("1. RB: Player b (RB-WIL) is ruled out (Out). Move Player c (RB-WIL) from FLEX to RB, "
                      "which leaves FLEX open. Nobody on the roster can play FLEX. Add Player fa (WR-WIL).", text)
        self.assertEqual(report.lineup, (("RB", "a"), ("RB", "c"), ("FLEX", "fa")))
        report = build_report(replace(snap, rostered=snap.rostered | {"fa"}), SATURDAY, RULES)
        (unfillable,) = [d for d in report.decisions if d.certain]
        self.assertEqual((unfillable.kind, unfillable.slot, unfillable.facts),
                         ("unfillable", "FLEX", {"vacated": "RB", "moves": (("c", "FLEX", "RB"),)}))
        self.assertIn("1. RB: Player b (RB-WIL) is ruled out (Out). Move Player c (RB-WIL) from FLEX to RB, "
                      "which leaves FLEX open. Nobody on the roster can play FLEX, and no eligible free agent",
                      " ".join(render_text(report, snap.players, RULES.timezone).split()))

    def test_a_starter_not_on_the_roster_or_named_twice_is_cleared_with_a_note(self):
        pool = [player("q", "QB"), player("r", "RB"), player("w", "WR"), player("bench_w", "WR"),
                player("stranger", "WR"), player("held", "RB", status="IR")]
        roster = Roster("u1", ("q", "r", "w", "bench_w", "held"), ("q", "w", "stranger", "held"), ("held",))
        snap = snapshot(pool, [], slots=("QB", "RB", "WR", "FLEX"), roster=roster, rostered=frozenset(),
                        projections={"q": 15.0, "r": 9.0, "w": 8.0, "bench_w": 6.0, "stranger": 20.0},
                        trending=(("stranger", 900),))
        snap = replace(snap, roster=replace(roster, starters=("q", "q", "stranger", "held")))
        report = build_report(snap, SATURDAY, RULES)
        ids = [pid for _, pid in report.lineup if pid]
        self.assertEqual(len(ids), len(set(ids)))                    # nobody fills two slots
        self.assertTrue(set(ids) <= {"q", "r", "w", "bench_w"})
        self.assertEqual(len(report.warnings), 3)
        self.assertIn("names Player q (QB-WIL) twice", report.warnings[0])
        self.assertIn("puts Player stranger (WR-WIL) at WR", report.warnings[1])
        self.assertIn("puts Player held (RB-WIL) at FLEX", report.warnings[2])
        self.assertEqual([(d.kind, d.slot, d.player_in) for d in report.decisions if d.certain],
                         [("start", "RB", "r"), ("start", "WR", "w"), ("start", "FLEX", "bench_w")])
        # Nobody holds "stranger", so he is what the data says he is: a free agent, offered only as advice.
        self.assertEqual([(d.kind, d.player_in) for d in report.decisions if not d.certain],
                         [("waiver", "stranger")])
        self.assertIn("DATA NOTES", render_text(report, snap.players, RULES.timezone))

    def test_inconsistent_starters_never_crash_or_repeat_a_player(self):
        # Seeded property test: random starters lists, including players from other rosters, free agents,
        # unknown ids, reserve players and repeats. Every run must render, and nobody may fill two slots.
        _, base, config = fixture_report()
        ids = sorted(base.players) + ["0", "unknown-id"]
        rng = random.Random(20301116)
        for run in range(150):
            starters = [rng.choice(ids) if rng.random() < 0.35 else pid for pid in base.roster.starters]
            snap = replace(base, roster=replace(base.roster, starters=tuple(starters)),
                           roster_size=rng.choice((None, 14, 15)))
            with self.subTest(run=run, starters=starters):
                report = build_report(snap, config.clock, config.rules)
                render_text(report, snap.players, config.rules.timezone)
                json.dumps(as_dict(report, snap.players), allow_nan=False)
                chosen = [pid for _, pid in report.lineup if pid]
                self.assertEqual(len(chosen), len(set(chosen)))
                self.assertTrue(set(chosen) <= set(base.roster.active) | report.pending)

    def test_questionable_starter_is_advice_only(self):
        pool = [player("starter", "WR", status="Questionable"), player("bench", "WR")]
        snap = snapshot(pool, ["starter"], bench=["bench"], slots=("WR",),
                        projections={"starter": 12.0, "bench": 8.0})
        report = build_report(snap, SATURDAY, RULES)
        self.assertEqual([(d.kind, d.certain) for d in report.decisions], [("game_time", False)])


class DedupeTest(unittest.TestCase):
    def test_key_uses_ids_not_numbers(self):
        a = Decision("add", True, "K", "p33", "p14", "bye", {"bid": (1, 3), "adds_24h": 18900})
        b = Decision("add", True, "K", "p33", "p14", "bye", {"bid": (2, 5), "adds_24h": 25000})
        self.assertEqual(a.key, b.key)
        self.assertEqual(a.key, "add:K:p14:p33")

    def test_keys_survive_projection_drift(self):
        first, snap, _ = fixture_report()
        drifted = {pid: points * 1.04 for pid, points in snap.projections.items()}
        second, _, _ = fixture_report(projections=drifted)
        keys = [d.key for d in first.decisions if d.certain]
        self.assertEqual(keys, [d.key for d in second.decisions if d.certain])

    def test_a_key_changes_only_when_the_recommended_player_changes(self):
        pool = [player("s", "WR", status="Out"), player("b1", "WR"), player("b2", "WR")]

        def start_key(b1, b2):
            snap = snapshot(pool, ["s"], bench=["b1", "b2"], slots=("WR",), projections={"b1": b1, "b2": b2})
            (decision,) = [d for d in build_report(snap, SATURDAY, RULES).decisions if d.certain]
            return decision.key

        self.assertEqual(start_key(8.0, 7.0), "start:WR:s:b1")
        self.assertEqual(start_key(8.6, 7.9), "start:WR:s:b1")   # numbers moved, order did not
        self.assertEqual(start_key(7.0, 8.0), "start:WR:s:b2")   # a different player is a new action

    def test_identical_action_set_alerts_once(self):
        report, _, _ = fixture_report()
        fresh, state = plan_alert(report, {})
        self.assertEqual(len(fresh), 4)
        again, state_again = plan_alert(report, state)
        self.assertEqual(again, [])
        self.assertEqual(state_again, state)

    def test_resolved_action_clears_and_alerts_again_if_it_returns(self):
        report, _, _ = fixture_report()
        _, state = plan_alert(report, {})
        fewer = replace(report, decisions=tuple(d for d in report.decisions if d.kind != "add"))
        fresh, state = plan_alert(fewer, state)
        self.assertEqual(fresh, [])
        fresh, _ = plan_alert(report, state)
        self.assertEqual([d.kind for d in fresh], ["add"])

    def test_new_week_or_bad_state_starts_fresh(self):
        report, _, _ = fixture_report()
        _, state = plan_alert(report, {})
        self.assertEqual(len(plan_alert(replace(report, week=13), state)[0]), 4)
        period = state["leagues"][report.league]["period"]
        junk = {"leagues": {report.league: {"period": period, "sent": "junk"}}}
        self.assertEqual(len(plan_alert(report, junk)[0]), 4)
        self.assertEqual(len(plan_alert(report, {"leagues": "junk"})[0]), 4)

    def test_two_leagues_can_share_one_state_file(self):
        first, _, _ = fixture_report()
        second = replace(first, league="200000002/u9")
        _, state = plan_alert(first, {})
        fresh, state = plan_alert(second, state)
        self.assertEqual(len(fresh), 4)                  # the other league's actions are its own
        self.assertEqual(plan_alert(first, state)[0], [])  # and they did not reset the first league's
        self.assertEqual(plan_alert(second, state)[0], [])
        self.assertTrue(is_state(state) and is_state({}))
        self.assertFalse(is_state({"period": "2030-12", "sent": []}) or is_state([]))
        self.assertEqual(first.league, "100000001/u1")


if __name__ == "__main__":
    unittest.main()
