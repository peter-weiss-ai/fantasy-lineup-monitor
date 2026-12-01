"""Data sources. Everything that touches files or the network lives here; the decision layer gets a Snapshot.

A DataSource returns raw JSON in the shapes of Sleeper's documented v1 API.
FixtureSource reads those shapes from a folder and SleeperSource fetches them,
so both go through the same parsers. Projections, the week's games (kickoffs,
byes, totals and spreads) and recent usage are separate JSON input files.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import ConfigError, read_json, write_json_atomic
from .model import Game, Player, Roster, Snapshot, WeekUsage, clean_text, finite_number, normalize_team, parse_time
from .value import parse_implied_totals

BASE_URL = "https://api.sleeper.app/v1"
USER_AGENT = "lineup-monitor/1.0"
REQUIRED = ("state", "league", "rosters", "players")
OPTIONAL = ("users", "trending")      # a failure here degrades the report instead of stopping it
NOT_STARTING = frozenset({"BN", "IR", "TAXI"})
PLAYERS_MAX_AGE = 24 * 3600           # Sleeper asks clients to fetch the full player list at most daily
MAX_RESPONSE_BYTES = 64 * 1024 * 1024  # the full player list is the largest answer, around 15 MB; more is refused


class SourceError(RuntimeError):
    """Data could not be fetched or has an unexpected shape."""


class DataSource:
    """Raw Sleeper-shaped JSON by name: state, league, rosters, users, players, trending."""

    def get(self, name: str) -> Any:
        raise NotImplementedError


class FixtureSource(DataSource):
    """Reads <folder>/<name>.json. Used for the bundled synthetic league, tests and offline replays."""

    def __init__(self, folder: str):
        if not os.path.isdir(folder):
            raise ConfigError(f"fixture folder not found: {folder}")
        self.folder = folder

    def get(self, name: str) -> Any:
        try:
            return read_json(os.path.join(self.folder, name + ".json"), f"fixture {name}.json")
        except ConfigError as err:
            raise SourceError(str(err)) from None


class SleeperSource(DataSource):
    """Sleeper's public, documented read-only v1 endpoints, with a timeout, a size limit and one retry each."""

    def __init__(self, league_id: str, cache_dir: Optional[str] = None, timeout: float = 15.0,
                 opener: Callable[..., Any] = urlopen, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.time):
        if not re.fullmatch(r"\d{1,30}", str(league_id or "")):
            raise ConfigError("league_id must be the number in your league's URL")
        self.league_id, self.timeout = str(league_id), timeout
        self.cache_dir = os.path.expanduser(cache_dir) if cache_dir else None
        self.opener, self.sleep, self.clock = opener, sleep, clock

    def url(self, name: str) -> str:
        league = f"/league/{self.league_id}"
        paths = {"state": "/state/nfl", "league": league, "rosters": league + "/rosters",
                 "users": league + "/users", "players": "/players/nfl",
                 "trending": "/players/nfl/trending/add?lookback_hours=24&limit=100"}
        return BASE_URL + paths[name]

    def get(self, name: str) -> Any:
        cache = os.path.join(self.cache_dir, "players.json") if self.cache_dir and name == "players" else None
        if cache and os.path.exists(cache) and self.clock() - os.path.getmtime(cache) < PLAYERS_MAX_AGE:
            try:
                with open(cache, encoding="utf-8") as handle:
                    return json.load(handle)
            except (OSError, ValueError):
                pass  # unreadable cache: fetch a fresh copy below
        data = self._fetch(self.url(name))
        if cache and isinstance(data, dict) and data:  # never cache an empty answer as the truth
            try:
                write_json_atomic(cache, data)
            except OSError:
                pass  # an unwritable cache only costs a fresh download next time
        return data

    def _fetch(self, url: str) -> Any:
        problem = "no response"
        for attempt in (1, 2):
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
                with self.opener(request, timeout=self.timeout) as response:
                    body = response.read(MAX_RESPONSE_BYTES + 1)
                if len(body) > MAX_RESPONSE_BYTES:  # not retried: a second copy would be no smaller
                    problem = f"the response is larger than {MAX_RESPONSE_BYTES // (1024 * 1024)} MB"
                    break
                return json.loads(body.decode("utf-8"))
            except HTTPError as err:
                problem = f"HTTP {err.code}"
                if err.code < 500 and err.code != 429:
                    break  # a client error will not fix itself on retry
            except (URLError, socket.timeout, TimeoutError, ConnectionError, http.client.HTTPException) as err:
                problem = str(getattr(err, "reason", err))
            except ValueError:
                problem = "response was not JSON"
            if attempt == 1:
                self.sleep(2.0)
        raise SourceError(f"{url}: {problem}")


# ---- parsers: raw Sleeper shapes -> typed records ----------------------------------------------------------

def _int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _kind(value: Any) -> str:
    """How a JSON value reads in an error message."""
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, (int, float)):
        return "a number"
    return {str: "text", dict: "an object"}.get(type(value), type(value).__name__)


def _id_list(row: Mapping[str, Any], key: str, where: str) -> List[Any]:
    """A list field of player ids; null or missing is an empty list, any other shape is an error."""
    value = row.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise SourceError(f"{where}: \"{key}\" must be a list of player ids, not {_kind(value)}")
    return value


def _positions(value: Any, position: str) -> Tuple[str, ...]:
    """fantasy_positions as a tuple: a lone string is one position, and anything unusable falls back to
    the player's position, so one odd row in a 10,000-player file costs nothing."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        value = []
    return tuple(str(p).strip() for p in value if isinstance(p, str) and p.strip()) or (position,)


def parse_state(raw: Any) -> Tuple[str, int]:
    week = _int(raw.get("week")) if isinstance(raw, dict) else None
    season = str(raw.get("season") or "") if isinstance(raw, dict) else ""
    if not season or not week or week < 1:
        raise SourceError("state has no current season and week (is it the off-season?)")
    return season, week


def parse_league(raw: Any) -> Tuple[Tuple[str, ...], int, int]:
    """(starting slots, roster size outside reserve and taxi, total waiver budget)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("roster_positions"), list):
        raise SourceError("league not found or has no roster_positions (check league_id)")
    positions = [str(p) for p in raw["roster_positions"]]
    slots = tuple(p for p in positions if p not in NOT_STARTING)
    settings = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
    return slots, sum(p not in ("IR", "TAXI") for p in positions), _int(settings.get("waiver_budget")) or 0


def parse_players(raw: Any) -> Dict[str, Player]:
    if not isinstance(raw, dict):
        raise SourceError("players must be an object keyed by player id")
    players: Dict[str, Player] = {}
    for pid, row in raw.items():
        if not isinstance(row, dict):
            continue
        # The name, position, team and status are printed in every report and alert: cleaned to plain single
        # lines here, where the records are built, so no label can carry control or format characters.
        position = clean_text(row.get("position") or "")
        eligible = _positions(row.get("fantasy_positions"), position)
        name = clean_text(row.get("full_name") or " ".join(str(row[k]) for k in ("first_name", "last_name")
                                                           if row.get(k))) or clean_text(pid)
        status = clean_text(row.get("injury_status") or "")
        players[str(pid)] = Player(str(pid), name, position, clean_text(normalize_team(row.get("team"))) or None,
                                   eligible, status or None,
                                   _int(row.get("depth_chart_order")), _int(row.get("years_exp")))
    return players


def parse_rosters(raw: Any) -> List[Roster]:
    if not isinstance(raw, list):
        raise SourceError("rosters must be a list")
    rosters = []
    for number, row in enumerate(raw, 1):
        if not isinstance(row, dict):
            continue
        settings = row.get("settings") if isinstance(row.get("settings"), dict) else {}
        where = f"rosters: entry {number} (owner {row.get('owner_id') or 'none'})"
        ids = {key: _id_list(row, key, where) for key in ("players", "starters", "reserve", "taxi")}
        rosters.append(Roster(str(row.get("owner_id") or ""),
                              tuple(str(p) for p in ids["players"] if p is not None),
                              tuple(None if p is None else str(p) for p in ids["starters"]),
                              tuple(str(p) for p in ids["reserve"] if p is not None),
                              _int(settings.get("waiver_budget_used")) or 0,
                              tuple(str(p) for p in ids["taxi"] if p is not None)))
    return rosters


def parse_users(raw: Any) -> Dict[str, str]:
    """{user id: display name}."""
    return {str(u["user_id"]): str(u.get("display_name") or u["user_id"])
            for u in raw if isinstance(u, dict) and u.get("user_id")} if isinstance(raw, list) else {}


def parse_trending(raw: Any) -> Tuple[Tuple[str, int], ...]:
    rows = [(str(r["player_id"]), max(0, _int(r.get("count")) or 0))
            for r in raw if isinstance(r, dict) and r.get("player_id")] if isinstance(raw, list) else []
    return tuple(sorted(rows, key=lambda row: -row[1]))  # stable: equal counts keep feed order


def find_roster(rosters: Sequence[Roster], users: Mapping[str, str], owner: str,
                users_problem: Optional[str] = None) -> Roster:
    """The owner's roster, by user id, or by display name (case-insensitive) when users are known.

    `users_problem` says why the users list is missing. A display name can only
    be matched through that list, so the error then names the real cause.
    """
    wanted = {owner} | {uid for uid, name in users.items() if name.lower() == owner.lower()}
    for roster in rosters:
        if roster.owner_id in wanted:
            return roster
    if users_problem:
        raise SourceError(f"cannot find the roster for {owner!r}: no roster has that user id, and display names "
                          f"cannot be matched because the league's users list is unavailable ({users_problem}); "
                          "try again later, or set owner to your Sleeper user id")
    raise ConfigError(f"no roster owned by {owner!r}; set owner to your Sleeper user id or display name")


# ---- week inputs: projections, games, usage ---------------------------------------------------------------

def _week_file(path: Optional[str], what: str, week: int, warnings: List[str],
               problems: Dict[str, str]) -> Optional[dict]:
    """The parsed file, or None after recording why it cannot be used (missing or for another week)."""
    problem = None
    data = None
    if not path:
        problem = f"no {what} file is configured"
    elif not os.path.exists(path):
        problem = f"the {what} file was not found ({path})"
    else:
        data = read_json(path, f"{what} file")
        if not isinstance(data, dict):
            raise ConfigError(f"{what} file must be a JSON object ({path})")
        if "week" in data and str(data["week"]) != str(week):
            problem = f"the {what} file is for week {data['week']}, not week {week}"
    if problem is None:
        return data
    problems[what] = problem
    warnings.append(problem + ("; it was ignored" if data is not None else ""))
    return None


def _usage_week(row: Any) -> WeekUsage:
    try:
        snaps = row.get("snap_share")
        points, share = finite_number(row["points"]), None if snaps is None else finite_number(snaps)
        if points is None or (snaps is not None and share is None):
            raise ValueError("not a finite number")
        return WeekUsage(int(row["week"]), points, share, int(row.get("touches", 0)), bool(row.get("played", True)))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise ConfigError(f"usage file: each week needs numeric week and points, got {row!r}") from None


def load_week_inputs(inputs: Mapping[str, Optional[str]], week: int,
                     aliases: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Read the three input files. Missing or stale files become warnings; malformed ones are errors."""
    warnings: List[str] = []
    problems: Dict[str, str] = {}
    out: Dict[str, Any] = {"projections": {}, "games": (), "byes": frozenset(), "implied": {},
                           "opponents": {}, "usage": {}}
    data = _week_file(inputs.get("projections"), "projections", week, warnings, problems)
    if data is not None:
        points = data.get("points")
        if not isinstance(points, dict):
            raise ConfigError("projections file needs a \"points\" object: {player id: points}")
        projections: Dict[str, float] = {}
        for pid, raw_points in points.items():
            if isinstance(raw_points, bool) or not isinstance(raw_points, (int, float)):
                continue  # null or text: treated as no projection
            number = finite_number(raw_points)
            if number is None:
                raise ConfigError(f"projections file: {pid} has a number too large to use")
            projections[str(pid)] = number
        out["projections"] = projections
    data = _week_file(inputs.get("games"), "games", week, warnings, problems)
    out["games_problem"] = problems.get("games")
    if data is None:
        warnings.append("without this week's games, byes and kickoff locks are unknown: no bye alerts")
    else:
        rows = data.get("games") or []
        if not isinstance(rows, list) or not isinstance(data.get("byes", []), list):
            raise ConfigError("games file needs a \"games\" list and a \"byes\" list")
        games = []
        for row in rows:
            try:
                games.append(Game(normalize_team(row["home"], aliases), normalize_team(row["away"], aliases),
                                  parse_time(row["kickoff"])))
            except (KeyError, TypeError, ValueError) as err:
                raise ConfigError(f"games file: bad game {row!r}: {err}") from None
        out["games"] = tuple(games)
        out["byes"] = frozenset(normalize_team(t, aliases) for t in data.get("byes", []))
        out["implied"], out["opponents"] = parse_implied_totals(rows, aliases)
    usage_path = inputs.get("usage")
    data = read_json(usage_path, "usage file") if usage_path and os.path.exists(usage_path) else None
    if data is None:
        warnings.append("no usage file: values use projections alone and role trends are unknown")
    elif not isinstance(data, dict):
        raise ConfigError("usage file must map player id -> list of weeks")
    else:
        out["usage"] = {str(pid): tuple(sorted(map(_usage_week, weeks), key=lambda u: u.week))
                        for pid, weeks in data.items() if isinstance(weeks, list)}
    out["warnings"] = warnings
    return out


def load_snapshot(source: DataSource, owner: str, inputs: Mapping[str, Optional[str]],
                  aliases: Optional[Mapping[str, str]] = None) -> Snapshot:
    """Fetch, parse and join everything for one run. Required data failing raises SourceError."""
    raw = {name: source.get(name) for name in REQUIRED}
    warnings: List[str] = []
    failed: Dict[str, str] = {}
    for name in OPTIONAL:
        try:
            raw[name] = source.get(name)
        except SourceError as err:
            raw[name], failed[name] = None, str(err)
            warnings.append(f"{name} unavailable ({err}); continuing without it")
    season, week = parse_state(raw["state"])
    slots, roster_size, budget = parse_league(raw["league"])
    rosters = parse_rosters(raw["rosters"])
    if "users" not in failed and not isinstance(raw["users"], list):
        failed["users"] = "the response was not a list of users"
    mine = find_roster(rosters, parse_users(raw["users"]), owner, failed.get("users"))
    week_inputs = load_week_inputs(inputs, week, aliases)
    return Snapshot(season, week, slots, roster_size, parse_players(raw["players"]), mine,
                    frozenset(p for r in rosters for p in r.players), max(0, budget - mine.budget_used),
                    week_inputs["games"], week_inputs["byes"], week_inputs["projections"],
                    week_inputs["usage"], week_inputs["implied"], week_inputs["opponents"],
                    parse_trending(raw["trending"]), tuple(warnings + week_inputs["warnings"]),
                    str(raw["league"].get("league_id") or ""), week_inputs["games_problem"])
