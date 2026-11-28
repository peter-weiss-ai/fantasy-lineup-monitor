"""Lineup invariants: one entry per slot, facts beat projections, eligibility, locks, swaps, empty slots."""
import random
import unittest
from datetime import timedelta

from helpers import at, index, player

from lineup_monitor.lineup import (_assign, best_lineup, lineup_changes, locked_teams, normalize_starters,
                                   unavailable_reason, within_lock_window)
from lineup_monitor.model import Game, ruled_out

SLOTS = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF")
BRUTE_FORCE_CASES = 1000
PAIRING_CASES = 500


class LineupShapeTest(unittest.TestCase):
    def test_one_entry_per_slot_and_none_for_an_unfillable_slot(self):
        roster = [player("q", "QB"), player("r1", "RB"), player("r2", "RB"), player("r3", "RB"),
                  player("w1", "WR"), player("w2", "WR"), player("k", "K"), player("d", "DEF")]
        values = {p.player_id: 5.0 for p in roster}
        lineup = best_lineup(SLOTS, [p.player_id for p in roster], index(roster), values)
        self.assertEqual(len(lineup), len(SLOTS))
        self.assertIsNone(lineup[SLOTS.index("TE")])   # nobody on the roster plays TE
        self.assertEqual(sum(pid is None for pid in lineup), 1)
        self.assertEqual({pid for pid in lineup if pid}, set(values))  # the third RB went to FLEX

    def test_empty_roster_gives_all_none(self):
        self.assertEqual(best_lineup(SLOTS, [], {}, {}), [None] * len(SLOTS))


class FactsBeatProjectionsTest(unittest.TestCase):
    def test_bye_or_ruled_out_player_with_inflated_projection_never_starts(self):
        for status in ("Out", "OUT", "out", "Sus", "IR", "PUP", "DNR"):
            with self.subTest(status=status):
                players = index([player("hurt", "RB", status=status), player("ok", "RB")])
                lineup = best_lineup(("RB",), ["hurt", "ok"], players, {"hurt": 99.0, "ok": 3.0})
                self.assertEqual(lineup, ["ok"])
        players = index([player("bye", "RB", team="GRN"), player("ok", "RB")])
        self.assertEqual(best_lineup(("RB",), ["bye", "ok"], players, {"bye": 99.0, "ok": 3.0}, {"GRN"}), ["ok"])
        players = index([player("cut", "RB", team=None), player("ok", "RB")])
        self.assertEqual(best_lineup(("RB",), ["cut", "ok"], players, {"cut": 99.0, "ok": 3.0}), ["ok"])

    def test_an_unavailable_player_is_not_used_even_to_fill_a_slot(self):
        players = index([player("hurt", "TE", status="Out")])
        self.assertEqual(best_lineup(("TE",), ["hurt"], players, {"hurt": 99.0}), [None])

    def test_status_matching_is_case_insensitive(self):
        for status in ("Out", "OUT", "out", " Sus ", "ir", "Cov"):
            self.assertTrue(ruled_out(status), status)
        for status in (None, "", "Questionable", "DOUBTFUL"):
            self.assertFalse(ruled_out(status), status)
        self.assertEqual(unavailable_reason(player("a", "WR", status="OUT"), set()), "out")
        self.assertIsNone(unavailable_reason(player("a", "WR", status="Questionable"), set()))


class EligibilityTest(unittest.TestCase):
    def test_multi_position_player_fills_wr_and_flex_but_keeps_primary_label(self):
        hybrid = player("h", "DB", eligible=("DB", "WR"))
        players = index([hybrid, player("w", "WR")])
        self.assertEqual(best_lineup(("WR", "FLEX"), ["h", "w"], players, {"h": 10.0, "w": 8.0}), ["h", "w"])
        self.assertEqual(best_lineup(("WR",), ["h"], players, {"h": 10.0}), ["h"])
        self.assertTrue(hybrid.fits("FLEX"))
        self.assertIn("(DB-", hybrid.label)

    def test_exact_assignment_fills_slots_a_greedy_pass_would_strand(self):
        # Greedy by slot order puts the RB in FLEX and leaves RB empty.
        players = index([player("r", "RB"), player("w", "WR")])
        self.assertEqual(best_lineup(("FLEX", "RB"), ["r", "w"], players, {"r": 10.0, "w": 6.0}), ["w", "r"])

    def test_ties_fill_the_narrow_slot_and_leave_flex_open(self):
        # Both arrangements fill one slot for 10 points. An open FLEX slot keeps the widest choice of
        # free agents for the gap.
        players = index([player("r", "RB")])
        self.assertEqual(best_lineup(("FLEX", "RB"), ["r"], players, {"r": 10.0}), [None, "r"])

    def test_ties_do_not_move_a_player_for_no_gain(self):
        players = index([player("w1", "WR"), player("w2", "WR")])
        values = {"w1": 8.0, "w2": 8.0}
        self.assertEqual(best_lineup(("WR", "FLEX"), ["w2", "w1"], players, values, starters=["w1", "w2"]),
                         ["w1", "w2"])

    def test_non_finite_values_count_as_zero(self):
        players = index([player("a", "RB"), player("b", "RB")])
        self.assertEqual(best_lineup(("RB",), ["a", "b"], players, {"a": float("nan"), "b": 1.0}), ["b"])

    def test_matches_brute_force_on_random_rosters(self):
        rng = random.Random(7)
        slots = ("QB", "RB", "RB", "WR", "TE", "FLEX", "SUPER_FLEX")
        positions = ("QB", "RB", "WR", "TE", "K")
        for case in range(BRUTE_FORCE_CASES):
            roster = [player(f"p{i}", rng.choice(positions), status=rng.choice((None, None, None, "Out")))
                      for i in range(rng.randint(2, 9))]
            players = index(roster)
            values = {p.player_id: round(rng.uniform(0, 25), 2) for p in roster}
            lineup = best_lineup(slots, list(players), players, values)
            self.assertEqual(len(lineup), len(slots))
            self.assertEqual(len({p for p in lineup if p}), sum(1 for p in lineup if p))
            got = (sum(1 for p in lineup if p), round(sum(values[p] for p in lineup if p), 2))
            self.assertEqual(got, brute_force(slots, roster, values), f"case {case}")


def brute_force(slots, roster, values):
    """(slots filled, total) of the best assignment, by trying every one."""
    usable = [p for p in roster if unavailable_reason(p, set()) is None]
    best = (0, 0.0)

    def walk(i, used, filled, total):
        nonlocal best
        if i == len(slots):
            best = max(best, (filled, round(total, 2)))
            return
        walk(i + 1, used, filled, total)
        for p in usable:
            if p.player_id not in used and p.fits(slots[i]):
                walk(i + 1, used | {p.player_id}, filled + 1, total + values[p.player_id])

    walk(0, frozenset(), 0, 0.0)
    return best


class LockTest(unittest.TestCase):
    def setUp(self):
        self.players = index([player("start", "RB", team="LAK", status="Out"), player("benchlocked", "RB", team="LAK"),
                              player("bench", "RB", team="WIL")])
        self.values = {"start": 0.0, "benchlocked": 20.0, "bench": 5.0}

    def test_locked_starter_is_pinned_even_when_ruled_out(self):
        lineup = best_lineup(("RB",), list(self.players), self.players, self.values, locked={"LAK"},
                             starters=["start"])
        self.assertEqual(lineup, ["start"])
        self.assertEqual(lineup_changes(("RB",), ["start"], lineup), [])

    def test_locked_bench_player_is_never_selected(self):
        players = dict(self.players, start=player("start", "RB", team="WIL", status="Out"))
        lineup = best_lineup(("RB",), list(players), players, self.values, locked={"LAK"}, starters=["start"])
        self.assertEqual(lineup, ["bench"])

    def test_locked_teams_are_those_whose_game_has_kicked_off(self):
        games = [Game("LAK", "PRA", at("2030-10-03T00:15:00")), Game("WIL", "FRN", at("2030-10-06T18:00:00"))]
        self.assertEqual(locked_teams(games, at("2030-10-06T17:59:59")), {"LAK", "PRA"})
        self.assertEqual(locked_teams(games, at("2030-10-06T18:00:00")), {"LAK", "PRA", "WIL", "FRN"})


class LockWindowTest(unittest.TestCase):
    kickoff = at("2030-10-06T18:00:00")
    games = [Game("WIL", "FRN", kickoff)]

    def window(self, minutes_before, teams=("WIL",)):
        return within_lock_window(self.games, set(teams), self.kickoff - timedelta(minutes=minutes_before))

    def test_boundaries(self):
        self.assertIsNotNone(self.window(90))                   # exactly 90 minutes out
        self.assertIsNone(self.window(90 + 1 / 60))             # one second earlier
        self.assertIsNotNone(self.window(1 / 60))               # one second before kickoff
        self.assertIsNone(self.window(0))                       # kicked off
        self.assertIsNone(self.window(-30))                     # already started
        self.assertIsNone(self.window(30, teams=("CST",)))      # not one of the given teams
        self.assertIsNotNone(within_lock_window(self.games, {"FRN"}, self.kickoff - timedelta(minutes=45), 60))


class SwapDetectionTest(unittest.TestCase):
    def test_reshuffle_between_interchangeable_slots_is_not_a_swap(self):
        slots = ("RB", "RB", "FLEX")
        players = index([player("a", "RB"), player("b", "RB", status="Out"), player("c", "RB"), player("w", "WR")])
        values = {"a": 12.0, "b": 0.0, "c": 9.0, "w": 7.0}
        recommended = best_lineup(slots, list(players), players, values, starters=["a", "b", "c"], keep_current=True)
        self.assertEqual(recommended, ["a", "c", "w"])          # c moved from FLEX to RB, w took FLEX
        changes = lineup_changes(slots, ["a", "b", "c"], recommended)
        self.assertEqual([(ch.player_out, ch.player_in, ch.moves) for ch in changes],
                         [("b", "w", (("c", "FLEX", "RB"),))])

    def test_two_forced_swaps_are_paired_by_eligibility(self):
        slots = ("RB", "TE")
        players = index([player("rb", "RB", team="GRN"), player("te", "TE", status="Out"),
                         player("rb2", "RB"), player("te2", "TE")])
        values = {"rb": 15.0, "te": 0.0, "rb2": 5.0, "te2": 9.0}
        recommended = best_lineup(slots, list(players), players, values, {"GRN"}, starters=["rb", "te"],
                                  keep_current=True)
        changes = lineup_changes(slots, ["rb", "te"], recommended)
        self.assertEqual([(ch.slot, ch.player_out, ch.player_in) for ch in changes],
                         [("RB", "rb", "rb2"), ("TE", "te", "te2")])

    def test_dual_eligible_player_is_paired_with_the_slot_he_takes(self):
        # A greedy pairing gives the WR gap to A (highest value, fits both) and leaves the RB-only B for
        # the WR slot. The recommended lineup has B at RB and A at WR, and the changes must say the same.
        slots = ("RB", "WR")
        players = index([player("rbout", "RB", team="GRN"), player("wrout", "WR", status="Out"),
                         player("A", "WR", eligible=("RB", "WR")), player("B", "RB")])
        values = {"rbout": 15.0, "wrout": 0.0, "A": 10.0, "B": 5.0}
        recommended = best_lineup(slots, list(players), players, values, {"GRN"}, starters=["rbout", "wrout"],
                                  keep_current=True)
        self.assertEqual(recommended, ["B", "A"])
        changes = lineup_changes(slots, ["rbout", "wrout"], recommended)
        self.assertEqual([(ch.slot, ch.player_out, ch.player_in) for ch in changes],
                         [("RB", "rbout", "B"), ("WR", "wrout", "A")])

    def test_a_newcomer_is_paired_with_the_gap_his_moves_lead_to(self):
        # Nobody healthy plays RB. The FLEX receiver moves to WR and the tight end takes FLEX, so the tight
        # end belongs to the WR gap and RB is the slot left open. Matching newcomers to gaps by eligibility
        # gave him the RB gap instead (he fits neither), and both sentences came out wrong.
        slots = ("RB", "WR", "FLEX")
        players = index([player("r", "RB", status="Out"), player("w", "WR", status="Out"), player("w2", "WR"),
                         player("t", "TE")])
        recommended = best_lineup(slots, list(players), players, {"w2": 9.0, "t": 6.0}, starters=["r", "w", "w2"],
                                  keep_current=True)
        self.assertEqual(recommended, [None, "w2", "t"])
        changes = lineup_changes(slots, ["r", "w", "w2"], recommended)
        self.assertEqual([(ch.slot, ch.player_out, ch.player_in, ch.open_slot, ch.moves) for ch in changes],
                         [("RB", "r", None, "RB", ()), ("WR", "w", "t", None, (("w2", "FLEX", "WR"),))])

    def test_a_chain_of_moves_is_listed_in_order(self):
        # The RB is out; the FLEX back moves to RB, the SUPER_FLEX receiver moves to FLEX, and the
        # quarterback on the bench takes SUPER_FLEX.
        slots = ("RB", "FLEX", "SUPER_FLEX")
        players = index([player("r", "RB", status="Out"), player("f", "RB"), player("s", "WR"), player("q", "QB")])
        recommended = best_lineup(slots, list(players), players, {"f": 9.0, "s": 8.0, "q": 7.0},
                                  starters=["r", "f", "s"], keep_current=True)
        self.assertEqual(recommended, ["f", "s", "q"])
        (change,) = lineup_changes(slots, ["r", "f", "s"], recommended)
        self.assertEqual((change.player_in, change.moves),
                         ("q", (("f", "FLEX", "RB"), ("s", "SUPER_FLEX", "FLEX"))))

    def test_a_move_between_slots_of_the_same_name_is_not_listed(self):
        slots = ("RB", "RB", "FLEX")
        players = index([player("a", "RB"), player("b", "RB", status="Out"), player("c", "RB"), player("w", "WR")])
        # A recommended lineup that also moves a from the second RB slot to the first: only the move a
        # manager can see is named.
        (change,) = lineup_changes(slots, ["b", "a", "c"], ["a", "c", "w"])
        self.assertEqual((change.player_in, change.moves), ("w", (("c", "FLEX", "RB"),)))

    def test_pairing_agrees_with_the_recommended_lineup_on_random_rosters(self):
        rng = random.Random(11)
        slots = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "SUPER_FLEX")
        for case in range(PAIRING_CASES):
            roster = []
            for i in range(rng.randint(4, 14)):
                position = rng.choice(("QB", "RB", "WR", "TE"))
                eligible = (position,) if rng.random() < 0.7 else tuple(rng.sample(("RB", "WR", "TE"), 2))
                roster.append(player(f"p{i}", eligible[0], team=rng.choice(("WIL", "GRN")), eligible=eligible,
                                     status=rng.choice((None, None, None, "Out"))))
            players = index(roster)
            values = {pid: round(rng.uniform(0, 25), 2) for pid in players}
            starters = [pid for pid in rng.sample(list(players), min(len(players), len(slots)))]
            starters = [pid if rng.random() < 0.9 else "0" for pid in starters]
            recommended = best_lineup(slots, list(players), players, values, {"GRN"}, starters=starters,
                                      keep_current=True)
            changes = lineup_changes(slots, starters, recommended)
            current = normalize_starters(starters, len(slots))
            gaps = [i for i, pid in enumerate(current) if pid is None or pid not in recommended]
            incoming = [pid for pid in recommended if pid and pid not in set(current)]
            with self.subTest(case=case):
                self.assertEqual([ch.slot for ch in changes], [slots[i] for i in gaps])
                self.assertEqual(sorted(ch.player_in for ch in changes if ch.player_in), sorted(incoming))
                open_slots = [slots[i] for i, pid in enumerate(recommended) if pid is None]
                for ch, i in zip(changes, gaps):
                    if ch.player_in and recommended[i] != ch.player_in:
                        # Anyone not paired with his own slot takes a slot a moved starter vacated.
                        self.assertNotIn(recommended.index(ch.player_in), gaps)
                    # The moves form a chain from the gap to the newcomer's slot, or to a slot left open.
                    end = ch.slot
                    for pid, old, new in ch.moves:
                        self.assertEqual((new, old), (end, slots[current.index(pid)]))
                        self.assertEqual(slots[recommended.index(pid)], new)
                        end = old
                    if ch.player_in:
                        self.assertEqual(slots[recommended.index(ch.player_in)], end)
                    else:
                        self.assertEqual(ch.open_slot, end)
                        open_slots.remove(end)
                # Taken together, the moves name every starter whose slot changes, each once.
                moved = [pid for ch in changes for pid, _, _ in ch.moves]
                shifted = [pid for i, pid in enumerate(current) if pid and pid in recommended
                           and slots[recommended.index(pid)] != slots[i]]
                self.assertEqual(sorted(moved), sorted(shifted))

    def test_narrow_slots_are_paired_before_flex(self):
        slots = ("FLEX", "RB")
        players = index([player("f", "WR", team="GRN"), player("r", "RB", status="Out"),
                         player("rb", "RB"), player("wr", "WR")])
        values = {"f": 15.0, "r": 0.0, "rb": 10.0, "wr": 8.0}
        recommended = best_lineup(slots, list(players), players, values, {"GRN"}, starters=["f", "r"],
                                  keep_current=True)
        changes = lineup_changes(slots, ["f", "r"], recommended)
        self.assertEqual([(ch.slot, ch.player_out, ch.player_in) for ch in changes],
                         [("FLEX", "f", "wr"), ("RB", "r", "rb")])

    def test_keep_current_keeps_healthy_starters_whatever_the_projection(self):
        players = index([player("starter", "WR"), player("bench", "WR")])
        values = {"starter": 4.0, "bench": 30.0}
        kept = best_lineup(("WR",), list(players), players, values, starters=["starter"], keep_current=True)
        self.assertEqual(kept, ["starter"])
        self.assertEqual(best_lineup(("WR",), list(players), players, values, starters=["starter"]), ["bench"])


class EmptySlotTest(unittest.TestCase):
    def test_sentinel_blank_and_missing_entries_become_none(self):
        self.assertEqual(normalize_starters(["a", "0", None, "", " "], 6), ["a", None, None, None, None, None])
        self.assertEqual(normalize_starters(["a", "b", "c"], 2), ["a", "b"])

    def test_an_empty_slot_is_reported_with_no_outgoing_player(self):
        players = index([player("w", "WR"), player("r", "RB")])
        values = {"w": 8.0, "r": 6.0}
        for empty in ("0", None):
            recommended = best_lineup(("WR", "FLEX"), list(players), players, values, starters=["w", empty],
                                      keep_current=True)
            changes = lineup_changes(("WR", "FLEX"), ["w", empty], recommended)
            self.assertEqual([(ch.slot, ch.player_out, ch.player_in) for ch in changes], [("FLEX", None, "r")])

    def test_a_gap_nobody_can_fill_names_the_slot_left_open(self):
        players = index([player("a", "RB"), player("b", "RB", status="Out"), player("c", "RB")])
        values = {"a": 9.0, "b": 0.0, "c": 7.0}
        recommended = best_lineup(("RB", "RB", "FLEX"), ["a", "b", "c"], players, values,
                                  starters=["a", "b", "c"], keep_current=True)
        self.assertEqual(recommended.count(None), 1)
        (change,) = lineup_changes(("RB", "RB", "FLEX"), ["a", "b", "c"], recommended)
        self.assertEqual((change.player_out, change.player_in, change.open_slot), ("b", None, "FLEX"))


class RepeatedStarterTest(unittest.TestCase):
    """A hand-made starters list can name one player twice. He fills one slot, and nothing hangs."""

    def test_a_repeat_becomes_an_empty_slot(self):
        self.assertEqual(normalize_starters(["a", "b", "a", "0", "b"], 5), ["a", "b", None, None, None])

    def test_a_locked_repeat_is_pinned_once(self):
        players = index([player("w", "WR", team="LAK"), player("x", "WR")])
        lineup = best_lineup(("WR", "WR"), ["w", "x"], players, {"w": 9.0, "x": 5.0}, locked={"LAK"},
                             starters=["w", "w"])
        self.assertEqual(lineup, ["w", "x"])

    def test_pairing_finishes_when_a_starter_is_listed_twice(self):
        # The second "w" used to leave more incoming players than gaps, and the assignment never returned.
        players = index([player("w", "WR"), player("x", "WR")])
        changes = lineup_changes(("WR", "WR"), ["w", "w"], ["w", "x"])
        self.assertEqual([(ch.slot, ch.player_out, ch.player_in) for ch in changes], [("WR", None, "x")])
        changes = lineup_changes(("WR", "WR"), ["w", "x"], ["w", "w"])
        self.assertEqual([(ch.slot, ch.player_out, ch.player_in) for ch in changes], [("WR", "x", None)])

    def test_the_assignment_refuses_more_rows_than_columns(self):
        with self.assertRaises(ValueError):
            _assign([[0], [0]])
        self.assertEqual(_assign([[0, -1], [-1, 0]]), [1, 0])


if __name__ == "__main__":
    unittest.main()
