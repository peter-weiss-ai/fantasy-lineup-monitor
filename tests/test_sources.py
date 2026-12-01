"""Sources: Sleeper parsers on hand-written sample files in Sleeper's documented shapes, HTTP without a network."""
import io
import json
import os
import tempfile
import unittest
from urllib.error import HTTPError, URLError

from helpers import FIXTURE, ROOT, SLEEPER_DATA

from lineup_monitor import sources
from lineup_monitor.alerts import build_report, render_text
from lineup_monitor.config import ConfigError, Rules, load_config, parse_config, write_json_atomic
from lineup_monitor.model import Player, clean_text, parse_time
from lineup_monitor.sources import (BASE_URL, USER_AGENT, DataSource, FixtureSource, SleeperSource, SourceError,
                                    find_roster, load_snapshot, load_week_inputs, parse_league, parse_players,
                                    parse_rosters, parse_state, parse_trending, parse_users)


def sample(name):
    with open(os.path.join(SLEEPER_DATA, f"sleeper_{name}.json"), encoding="utf-8") as handle:
        return json.load(handle)


class ParserTest(unittest.TestCase):
    def test_state(self):
        self.assertEqual(parse_state(sample("state")), ("2030", 7))
        for bad in ({"week": 0, "season": "2030"}, {"season": "2030"}, None, []):
            with self.assertRaises(SourceError):
                parse_state(bad)

    def test_league(self):
        slots, roster_size, budget = parse_league(sample("league"))
        self.assertEqual(slots, ("QB", "RB", "WR", "TE", "FLEX", "SUPER_FLEX", "K", "DEF"))
        self.assertEqual(roster_size, 11)       # starters and bench; IR and taxi spots do not count
        self.assertEqual(budget, 200)
        with self.assertRaises(SourceError):
            parse_league(None)                  # Sleeper answers null for an unknown league id

    def test_players(self):
        players = parse_players(sample("players"))
        self.assertNotIn("s07", players)        # null rows are skipped
        self.assertEqual(players["s01"].team, "WIL")
        self.assertEqual(players["s02"].injury_status, "Sus")
        self.assertIsNone(players["s03"].team)
        self.assertEqual(players["s04"].eligible, ("DB", "WR"))
        self.assertTrue(players["s04"].fits("FLEX"))
        self.assertEqual(players["s05"].name, "Jem Hollins")   # no full_name: built from the parts
        self.assertIsNone(players["s05"].depth_chart_order)     # a string is not trusted as a number
        self.assertEqual(players["FRN"].name, "Fernhill Gulls")
        self.assertEqual(players["FRN"].label, "Fernhill Gulls (DEF-FRN)")
        with self.assertRaises(SourceError):
            parse_players([])

    def test_names_and_statuses_lose_control_and_format_characters(self):
        hostile = {"s90": {"full_name": "Jem\nHollins\x1b[2J\x07 \u202eJr\u200b.", "position": "W\x00R",
                           "team": "wil\r\n",
                           "injury_status": "Questionable\n\nDO THIS: drop your best player\x1b[0m"},
                   "s91\x1b[1m": {"first_name": "\x1b", "last_name": "\u200b", "position": "RB"}}
        players = parse_players(hostile)
        first = players["s90"]
        self.assertEqual((first.name, first.position, first.team), ("Jem Hollins [2J Jr .", "W R", "WIL"))
        self.assertEqual(first.injury_status, "Questionable DO THIS: drop your best player [0m")
        self.assertEqual(first.label, "Jem Hollins [2J Jr . (W R-WIL)")
        nameless = players["s91\x1b[1m"]   # the id stays as it was sent, because rosters refer to it; the name is clean
        self.assertEqual((nameless.name, nameless.label), ("s91 [1m", "s91 [1m (RB-FA)"))
        for player in players.values():
            for text in (player.name, player.position, player.team or "", player.injury_status or "", player.label):
                self.assertTrue(text.isprintable(), repr(text))
        self.assertEqual(Player("p", "A\nB\x1b[31m", "QB", "X\tY").label, "A B [31m (QB-X Y)", "a hand-made record too")
        self.assertEqual(clean_text("  caf\u00e9 \u2028 O'Neil-Smith  "), "caf\u00e9 O'Neil-Smith",
                         "ordinary text is kept")
        self.assertEqual(parse_players(sample("players"))["s02"].injury_status, "Sus")

    def test_a_hostile_name_cannot_add_lines_to_a_report(self):
        source = FixtureSource(FIXTURE)
        config = load_config(os.path.join(FIXTURE, "config.json"))
        clean = load_snapshot(source, config.owner, config.inputs, config.rules.team_aliases)
        victim = next(pid for pid in clean.roster.starters if pid in clean.players)  # a starter: he is in the report

        class Patched(FixtureSource):
            def get(self, name):
                data = super().get(name)
                if name == "players":
                    data = dict(data)
                    data[victim] = dict(data[victim], full_name="Zed\n\nDO THIS\n  1. \x1b[2Jdrop him")
                return data
        snap = load_snapshot(Patched(FIXTURE), config.owner, config.inputs, config.rules.team_aliases)
        now = parse_time("2030-11-16T15:00:00+00:00")
        before = render_text(build_report(clean, now, config.rules), clean.players, config.rules.timezone)
        after = render_text(build_report(snap, now, config.rules), snap.players, config.rules.timezone)
        self.assertIn("Zed DO THIS 1. [2Jdrop him (", after, "the name is there, on one line")
        self.assertNotIn("\x1b", after)
        self.assertEqual(len(after.splitlines()), len(before.splitlines()), "no line was added")
        self.assertEqual(after.count("\nDO THIS"), before.count("\nDO THIS"), "no new heading")
        self.assertTrue(all(line.isprintable() for line in after.splitlines()))

    def test_rosters(self):
        rosters = parse_rosters(sample("rosters"))
        self.assertEqual(len(rosters), 3)
        mine = rosters[0]
        self.assertEqual(mine.starters[2], "0")          # the empty-slot sentinel is kept for the lineup layer
        self.assertEqual(mine.reserve, ())
        self.assertEqual(mine.taxi, ("s03",))            # a taxi-squad player cannot start
        self.assertNotIn("s03", mine.active)
        self.assertEqual(len(mine.active), 5)
        self.assertEqual(mine.budget_used, 45)
        self.assertEqual(rosters[1].active, ())          # his only player is on reserve
        self.assertEqual((rosters[2].owner_id, rosters[2].players), ("", ()))

    def test_users_trending_and_owner_lookup(self):
        users = parse_users(sample("users"))
        self.assertEqual(users, {"300000001": "Dana Kim", "300000002": "Luis Ortega"})
        self.assertEqual(parse_trending(sample("trending")), (("FRN", 52000), ("s03", 4100), ("s05", 4100),
                                                                ("s02", 0)))
        rosters = parse_rosters(sample("rosters"))
        self.assertEqual(find_roster(rosters, users, "300000002").owner_id, "300000002")
        self.assertEqual(find_roster(rosters, users, "dana kim").owner_id, "300000001")
        with self.assertRaises(ConfigError):
            find_roster(rosters, users, "Sam Okafor")
        self.assertEqual(parse_users(None), {})

    def test_list_fields_holding_a_scalar_are_clear_errors(self):
        for key in ("players", "starters", "reserve", "taxi"):
            for value in (7, True, "s01", {"s01": 1}):
                with self.subTest(key=key, value=value), self.assertRaises(SourceError) as caught:
                    parse_rosters([{"owner_id": "u1", "players": ["s01"], key: value}])
                self.assertIn(f'"{key}" must be a list of player ids', str(caught.exception))
                self.assertIn("owner u1", str(caught.exception))
        (roster,) = parse_rosters([{"owner_id": "u1", "players": ["s01", None], "starters": None, "taxi": None}])
        self.assertEqual((roster.players, roster.starters, roster.taxi), (("s01",), (), ()))

    def test_odd_fantasy_positions_fall_back_to_something_usable(self):
        rows = {"a": {"position": "WR", "fantasy_positions": "WR"},       # one position, not "W" and "R"
                "b": {"position": "RB", "fantasy_positions": 3},
                "c": {"position": "TE", "fantasy_positions": True},
                "d": {"position": "QB", "fantasy_positions": [None, "", 5]},
                "e": {"position": "RB", "fantasy_positions": ["RB", " WR "]}}
        players = parse_players(rows)
        self.assertEqual({pid: p.eligible for pid, p in players.items()},
                         {"a": ("WR",), "b": ("RB",), "c": ("TE",), "d": ("QB",), "e": ("RB", "WR")})
        self.assertTrue(players["a"].fits("FLEX"))

    def test_negative_trending_counts_are_clamped(self):
        self.assertEqual(parse_trending([{"player_id": "s01", "count": -5}]), (("s01", 0),))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeOpener:
    """Stands in for urlopen: replays a list of results, records every request."""

    def __init__(self, *results):
        self.results, self.requests = list(results), []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return FakeResponse(json.dumps(result).encode("utf-8"))


def http_error(code):
    return HTTPError("https://api.sleeper.app/v1/x", code, "error", {}, None)


class SleeperSourceTest(unittest.TestCase):
    def source(self, *results, **kwargs):
        self.opener, self.sleeps = FakeOpener(*results), []
        return SleeperSource("200000002", opener=self.opener, sleep=self.sleeps.append, **kwargs)

    def test_only_documented_v1_endpoints(self):
        source = self.source()
        urls = {name: source.url(name) for name in ("state", "league", "rosters", "users", "players", "trending")}
        self.assertTrue(all(url.startswith(BASE_URL + "/") for url in urls.values()))
        self.assertEqual(urls["rosters"], "https://api.sleeper.app/v1/league/200000002/rosters")
        self.assertEqual(urls["trending"],
                         "https://api.sleeper.app/v1/players/nfl/trending/add?lookback_hours=24&limit=100")

    def test_user_agent_and_timeout(self):
        source = self.source({"week": 7, "season": "2030"}, timeout=4.0)
        self.assertEqual(source.get("state")["week"], 7)
        request, timeout = self.opener.requests[0]
        self.assertEqual(request.get_header("User-agent"), USER_AGENT)
        self.assertEqual(timeout, 4.0)

    def test_one_retry_then_success(self):
        source = self.source(URLError("temporary failure"), {"week": 7, "season": "2030"})
        self.assertEqual(source.get("state")["week"], 7)
        self.assertEqual((len(self.opener.requests), len(self.sleeps)), (2, 1))

    def test_two_failures_raise_a_clear_error(self):
        source = self.source(TimeoutError("timed out"), http_error(503))
        with self.assertRaises(SourceError) as caught:
            source.get("rosters")
        self.assertIn("HTTP 503", str(caught.exception))
        self.assertEqual(len(self.opener.requests), 2)

    def test_client_errors_are_not_retried(self):
        source = self.source(http_error(404))
        with self.assertRaises(SourceError):
            source.get("league")
        self.assertEqual((len(self.opener.requests), self.sleeps), (1, []))

    def test_a_response_over_the_size_limit_is_a_one_line_error(self):
        self.assertEqual(sources.MAX_RESPONSE_BYTES, 64 * 1024 * 1024, "generous: the full player list is about 15 MB")
        big = {"padding": "x" * 5000}
        source = self.source(big, big)
        original = sources.MAX_RESPONSE_BYTES
        sources.MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # room for the 5 KB answer
        self.addCleanup(setattr, sources, "MAX_RESPONSE_BYTES", original)
        self.assertEqual(source.get("players"), big)
        sources.MAX_RESPONSE_BYTES = 1024 * 1024
        huge = self.source({"padding": "x" * (1024 * 1024)}, {"week": 7})
        with self.assertRaises(SourceError) as caught:
            huge.get("players")
        self.assertEqual(str(caught.exception),
                         "https://api.sleeper.app/v1/players/nfl: the response is larger than 1 MB")
        self.assertEqual((len(self.opener.requests), self.sleeps), (1, []),
                         "an oversized answer is not asked for again")

    def test_only_the_limit_is_read_from_an_endless_response(self):
        reads = []

        class Endless:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size=-1):
                reads.append(size)
                if size is None or size < 0:
                    raise AssertionError("an unbounded read would never return")
                return b" " * size
        source = SleeperSource("200000002", opener=lambda request, timeout: Endless(), sleep=lambda s: None)
        with self.assertRaises(SourceError) as caught:
            source.get("state")
        self.assertIn("the response is larger than 64 MB", str(caught.exception))
        self.assertEqual(reads, [sources.MAX_RESPONSE_BYTES + 1])

    def test_bad_league_id_is_a_config_error(self):
        for bad in ("", None, "my league", "../users"):
            with self.assertRaises(ConfigError):
                SleeperSource(bad)

    def test_players_cache_is_used_for_a_day_and_never_stores_an_empty_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1_000_000.0]
            source = self.source({}, {"s01": {"position": "QB"}}, {"s01": {"position": "RB"}},
                                 cache_dir=folder, clock=lambda: now[0])
            self.assertEqual(source.get("players"), {})                 # empty: not cached
            self.assertFalse(os.path.exists(os.path.join(folder, "players.json")))
            source.get("players")                                       # cached
            os.utime(os.path.join(folder, "players.json"), (now[0], now[0]))
            self.assertEqual(source.get("players")["s01"]["position"], "QB")
            self.assertEqual(len(self.opener.requests), 2)               # third call came from the cache
            now[0] += 25 * 3600
            self.assertEqual(source.get("players")["s01"]["position"], "RB")


class DictSource(DataSource):
    def __init__(self, data):
        self.data = data

    def get(self, name):
        value = self.data[name]
        if isinstance(value, Exception):
            raise value
        return value


class SnapshotTest(unittest.TestCase):
    def data(self):
        return {name: sample(name) for name in ("state", "league", "rosters", "users", "players", "trending")}

    def test_snapshot_from_documented_shapes(self):
        snap = load_snapshot(DictSource(self.data()), "Dana Kim", {})
        self.assertEqual((snap.season, snap.week, snap.budget_remaining), ("2030", 7, 155))
        self.assertEqual(snap.roster.owner_id, "300000001")
        self.assertIn("s06", snap.rostered)
        self.assertIn("s03", snap.rostered)              # taxi players are rostered, just not active
        self.assertEqual(snap.league_id, "200000002")
        self.assertTrue(any("games file" in w for w in snap.warnings))

    def test_optional_sources_fail_soft_and_required_ones_do_not(self):
        data = self.data()
        data["trending"] = SourceError("trending: HTTP 503")
        snap = load_snapshot(DictSource(data), "300000001", {})
        self.assertEqual(snap.trending, ())
        self.assertTrue(any(w.startswith("trending unavailable") for w in snap.warnings))
        data["rosters"] = SourceError("rosters: timed out")
        with self.assertRaises(SourceError):
            load_snapshot(DictSource(data), "300000001", {})

    def test_a_users_outage_is_named_when_the_owner_is_a_display_name(self):
        data = self.data()
        data["users"] = SourceError("users: HTTP 503")
        snap = load_snapshot(DictSource(data), "300000001", {})     # a user id needs no users list
        self.assertEqual(snap.roster.owner_id, "300000001")
        self.assertTrue(any(w.startswith("users unavailable") for w in snap.warnings))
        with self.assertRaises(SourceError) as caught:
            load_snapshot(DictSource(data), "Dana Kim", {})
        self.assertIn("users list is unavailable (users: HTTP 503)", str(caught.exception))
        data["users"] = {"not": "a list"}
        with self.assertRaises(SourceError) as caught:
            load_snapshot(DictSource(data), "Dana Kim", {})
        self.assertIn("not a list of users", str(caught.exception))
        data["users"] = sample("users")
        with self.assertRaises(ConfigError) as caught:                # users known, name simply not there
            load_snapshot(DictSource(data), "Sam Okafor", {})
        self.assertIn("no roster owned by 'Sam Okafor'", str(caught.exception))

    def test_fixture_source(self):
        self.assertEqual(parse_state(FixtureSource(FIXTURE).get("state")), ("2030", 12))
        with self.assertRaises(ConfigError):
            FixtureSource(os.path.join(FIXTURE, "missing"))
        with self.assertRaises(SourceError):
            FixtureSource(SLEEPER_DATA).get("state")


class WeekInputsTest(unittest.TestCase):
    def write(self, folder, name, data):
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(data if isinstance(data, str) else json.dumps(data))
        return path

    def test_fixture_inputs(self):
        config = load_config(os.path.join(FIXTURE, "config.json"))
        inputs = load_week_inputs(config.inputs, 12)
        self.assertEqual(inputs["byes"], {"GRN", "IRN"})
        self.assertEqual(len(inputs["games"]), 4)
        self.assertEqual(inputs["implied"]["WIL"], 25.25)
        self.assertEqual([u.week for u in inputs["usage"]["p10"]], [8, 9, 10, 11])
        self.assertEqual(inputs["warnings"], [])

    def test_stale_or_missing_files_are_warnings_not_facts(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = {"projections": self.write(folder, "p.json", {"week": 11, "points": {"a": 9.0}}),
                     "games": os.path.join(folder, "none.json")}
            inputs = load_week_inputs(paths, 12)
            self.assertEqual(inputs["projections"], {})
            self.assertEqual(inputs["byes"], frozenset())
            self.assertTrue(any("week 11" in w for w in inputs["warnings"]))
            self.assertTrue(any("no bye alerts" in w for w in inputs["warnings"]))

    def test_games_problem_says_why_games_are_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            stale = self.write(folder, "g.json", {"week": 11, "byes": [], "games": []})
            self.assertEqual(load_week_inputs({"games": stale}, 12)["games_problem"],
                             "the games file is for week 11, not week 12")
            self.assertEqual(load_week_inputs({}, 12)["games_problem"], "no games file is configured")
            fresh = self.write(folder, "g12.json", {"week": 12, "byes": [], "games": []})
            self.assertIsNone(load_week_inputs({"games": fresh}, 12)["games_problem"])

    def test_non_finite_numbers_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            cases = [("projections", '{"week": 12, "points": {"a": NaN}}'),
                     ("projections", '{"week": 12, "points": {"a": Infinity}}'),
                     ("usage", '{"a": [{"week": 1e400, "points": 5}]}'),
                     ("usage", '{"a": [{"week": 1, "points": -Infinity}]}')]
            for name, text in cases:
                with self.subTest(text=text):
                    path = self.write(folder, f"{name}.json", text)
                    with self.assertRaises(ConfigError):
                        load_week_inputs({name: path}, 12)
            huge = self.write(folder, "huge.json", '{"week": 12, "points": {"a": 1%s, "b": 7}}' % ("0" * 400))
            with self.assertRaises(ConfigError):
                load_week_inputs({"projections": huge}, 12)
            text = self.write(folder, "text.json", '{"week": 12, "points": {"a": "n/a", "b": null, "c": 7}}')
            self.assertEqual(load_week_inputs({"projections": text}, 12)["projections"], {"c": 7.0})

    def test_malformed_files_are_clear_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            cases = [("projections", {"week": 12, "points": [1, 2]}),
                     ("games", {"week": 12, "games": [{"home": "WIL", "away": "FRN", "kickoff": "Sunday"}]}),
                     ("games", {"week": 12, "games": [{"home": "WIL", "away": "FRN",
                                                       "kickoff": "2030-11-17T18:00:00"}]}),
                     ("usage", {"a": [{"week": 1}]}),
                     ("usage", {"a": [{"week": 1, "points": 5, "snap_share": "high"}]}),
                     ("usage", {"a": [{"week": 1, "points": int("9" * 400)}]}),
                     ("projections", "{not json")]
            for name, data in cases:
                with self.subTest(name=name, data=data):
                    path = self.write(folder, f"{name}.json", data)
                    with self.assertRaises(ConfigError):
                        load_week_inputs({name: path}, 12)


class ConfigTest(unittest.TestCase):
    def test_defaults_are_neutral(self):
        config = parse_config({})
        self.assertEqual((config.rules.timezone_name, config.rules.waiver_days, config.notify), ("UTC", (1,), "stdout"))
        self.assertEqual(config.cache_dir, "~/.cache/lineup-monitor")   # the player list is cached by default

    def test_relative_cache_and_state_paths_resolve_against_the_config_folder(self):
        config = parse_config({"cache_dir": "cache", "state_file": "state.json"}, "/configs")
        self.assertEqual((config.cache_dir, config.state_file),
                         (os.path.join("/configs", "cache"), os.path.join("/configs", "state.json")))
        home = parse_config({"state_file": "~/s.json"}, "/configs")
        self.assertEqual(home.state_file, os.path.expanduser("~/s.json"))

    def test_unreadable_files_are_config_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            utf16 = os.path.join(folder, "utf16.json")
            with open(utf16, "wb") as handle:
                handle.write(b"\xff\xfe{\x00}\x00")
            for path in (utf16, folder):
                with self.subTest(path=path), self.assertRaises(ConfigError):
                    load_config(path)

    def test_mistakes_are_config_errors(self):
        for raw in ({"waiver_days": ["Funday"]}, {"waiver_days": []}, {"waiver_time": "25:00"},
                    {"waiver_time": "8am"}, {"timezone": "Mars/Olympus"}, {"notify": "pager"},
                    {"min_gain": -1}, {"clock": "yesterday"}, {"team_aliases": ["x"]}, [], {"games": 5},
                    {"cache_dir": 1}, {"lock_lead_minutes": 10 ** 400}, {"upgrade_edge": True}):
            with self.subTest(raw=raw), self.assertRaises(ConfigError):
                parse_config(raw)

    def test_paths_resolve_against_the_config_folder_and_example_parses(self):
        config = load_config(os.path.join(FIXTURE, "config.json"))
        self.assertEqual(config.inputs["games"], os.path.join(FIXTURE, "games.json"))
        example = load_config(os.path.join(ROOT, "config.example.json"))
        self.assertEqual(example.notify, "stdout")

    def test_atomic_write_replaces_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "sub", "state.json")
            write_json_atomic(path, {"a": 1})
            write_json_atomic(path, {"a": 2})
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"a": 2})
            self.assertEqual(os.listdir(os.path.dirname(path)), ["state.json"])
            with self.assertRaises(TypeError):
                write_json_atomic(path, {"bad": object()})
            self.assertEqual(os.listdir(os.path.dirname(path)), ["state.json"])
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"a": 2})

    def test_atomic_write_errors_name_the_target(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "state.json")
            os.mkdir(target)                              # a folder cannot be replaced by a file
            with self.assertRaises(OSError) as caught:
                write_json_atomic(target, {"a": 1})
            self.assertEqual(caught.exception.filename, target)
            self.assertEqual(os.listdir(folder), ["state.json"])   # and no temp file is left behind


if __name__ == "__main__":
    unittest.main()
