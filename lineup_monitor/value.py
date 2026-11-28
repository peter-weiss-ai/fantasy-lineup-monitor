"""Expected points: a blend of recent form and a projection, adjusted for role, injury and matchup.

Everything here ranks options; nothing here can create a "do this" alert. The
weights and thresholds are hand-set heuristics, not fitted parameters.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from .model import Player, WeekUsage, finite_number, normalize_team, play_probability

SNAP_DELTA = 15.0     # points of snap share between halves that count as a role change
TOUCH_HOLD = 0.75     # later-half touches must be at least this share of the earlier half
MIN_GAMES = 2         # games of evidence before recent form is used at all
FORM_WEIGHT = {"rising": 0.75, "falling": 0.25}  # weight on form; anything else blends 50/50
MARKET_DAMPING = 0.5  # exponent on (implied team total / mean implied total)
EVEN_LINES = frozenset({"", "EVEN", "PK", "PICK", "PICK'EM"})


@dataclass(frozen=True)
class Estimate:
    """An expected-points figure with the parts that produced it, so it can be explained."""
    value: float
    projection: Optional[float] = None
    form: Optional[float] = None
    trend: str = "unknown"
    snaps: Tuple[float, ...] = ()
    touches: Tuple[int, ...] = ()
    play_probability: float = 1.0
    market_factor: float = 1.0


def _mean(numbers: Sequence[float]) -> float:
    return sum(numbers) / len(numbers)


def recency_weighted(points: Sequence[float]) -> float:
    """Mean with weights 1, 2, 3, ... so one early outlier cannot carry the estimate."""
    weights = range(1, len(points) + 1)
    return sum(p * w for p, w in zip(points, weights)) / sum(weights)


def role_trend(history: Iterable[WeekUsage], snap_delta: float = SNAP_DELTA) -> str:
    """'rising', 'steady', 'falling' or 'unknown', from snap share and touches in games played.

    Compares the average of the earlier half of the games with the later half
    (with three games or fewer the halves are single games). Comparing the
    first game with the last lets one dip week decide the label. A bigger snap
    share only counts as rising if touches held up as well: more snaps with
    fewer touches is a blocking role, not a bigger one.
    """
    played = [week for week in history if week.played]
    snaps = [week.snap_share for week in played if week.snap_share is not None]
    if len(snaps) < 2:
        return "unknown"
    half = len(snaps) // 2
    delta = _mean(snaps[-half:]) - _mean(snaps[:half])
    touches = [week.touches for week in played]
    half = len(touches) // 2
    touches_held = _mean(touches[-half:]) >= TOUCH_HOLD * _mean(touches[:half])
    if delta >= snap_delta:
        return "rising" if touches_held else "steady"
    if delta <= -snap_delta:
        return "falling"
    return "steady"


def _parse_line(line: object, normalize: Callable[[object], str]) -> Tuple[Optional[str], float]:
    """'WIL -3' -> ('WIL', -3.0): the named team and its spread (negative means favored)."""
    text = str(line or "").strip()
    if text.upper() in EVEN_LINES or " " not in text:
        return None, 0.0
    team, _, number = text.rpartition(" ")
    try:
        spread = float(number)
    except ValueError:
        return None, 0.0
    return (normalize(team.strip()), spread) if math.isfinite(spread) else (None, 0.0)


def parse_implied_totals(games: object, aliases: Optional[Mapping[str, str]] = None
                         ) -> Tuple[Dict[str, float], Dict[str, str]]:
    """({team: implied points}, {team: opponent}) from game totals and spreads.

    Each game is {"home": "WIL", "away": "FRN", "total": 47.5, "line": "WIL -3"}.
    Implied points are (total - spread) / 2 for the named team and
    (total + spread) / 2 for the other. A missing or even line splits the total
    evenly. A game without a usable total still records the opponents but adds
    no implied points, so those teams get no adjustment.
    """
    def normalize(code: object) -> str:
        return normalize_team(code, aliases)

    implied: Dict[str, float] = {}
    opponents: Dict[str, str] = {}
    for game in games if isinstance(games, list) else []:
        if not isinstance(game, dict):
            continue
        home, away = normalize(game.get("home")), normalize(game.get("away"))
        if not home or not away or home == away:
            continue
        opponents[home], opponents[away] = away, home
        total = finite_number(game.get("total"))
        if total is None or not total > 0:
            continue
        named, spread = _parse_line(game.get("line"), normalize)
        if named not in (home, away) or abs(spread) >= total:
            named, spread = home, 0.0
        other = away if named == home else home
        implied[named], implied[other] = (total - spread) / 2, (total + spread) / 2
    return implied, opponents


def market_factor(player: Player, implied: Mapping[str, float], opponents: Mapping[str, str],
                  damping: float = MARKET_DAMPING) -> float:
    """Multiplier from implied team totals: above 1 when his team is expected to outscore the average.

    Damped on purpose: a projection already carries some matchup information,
    so this should tilt a close call, not outweigh a role. A defense uses its
    opponent's implied total, inverted. No data means no adjustment (1.0).
    """
    if not implied:
        return 1.0
    mean = _mean(list(implied.values()))
    if player.position == "DEF":
        faced = implied.get(opponents.get(player.team or "", ""))
        return (mean / faced) ** damping if faced else 1.0
    own = implied.get(player.team or "")
    return (own / mean) ** damping if own else 1.0


def expected_points(player: Player, projection: Optional[float], history: Sequence[WeekUsage] = (),
                    implied: Optional[Mapping[str, float]] = None,
                    opponents: Optional[Mapping[str, str]] = None) -> Estimate:
    """Blend recent form with the projection, then discount for injury and matchup.

    A rising role leans on the last two games (earlier games were played in a
    role he no longer has); a falling role leans on the projection; otherwise
    50/50. Form is an average over games he played, so it cannot see an injury:
    the play-probability discount is what keeps a Doubtful player from being
    valued as if he were healthy.
    """
    played = [week for week in history if week.played]
    trend = role_trend(played)
    form: Optional[float] = None
    if len(played) >= MIN_GAMES:
        points = [week.points for week in played]
        form = _mean(points[-2:]) if trend == "rising" else recency_weighted(points)
    if form is None:
        base = projection or 0.0
    elif projection is None:
        base = form
    else:
        weight = FORM_WEIGHT.get(trend, 0.5)
        base = weight * form + (1 - weight) * projection
    probability = play_probability(player.injury_status)
    factor = market_factor(player, implied or {}, opponents or {})
    return Estimate(round(base * probability * factor, 2), projection,
                    None if form is None else round(form, 2), trend,
                    tuple(w.snap_share for w in played if w.snap_share is not None),
                    tuple(w.touches for w in played), probability, round(factor, 3))
