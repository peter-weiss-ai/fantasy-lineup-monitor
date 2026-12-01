"""Typed records and status rules shared by every module. Pure data: no I/O, no clock."""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import FrozenSet, Mapping, Optional, Tuple

# Statuses that mean a certain zero this week. Stored upper-case and always
# compared through ruled_out(): feeds send title case ("Out", "Sus"), so a raw
# membership test would silently treat those players as available.
LONG_TERM_STATUSES = frozenset({"IR", "PUP", "NA", "COV", "SUS", "DNR"})
RULED_OUT_STATUSES = LONG_TERM_STATUSES | {"OUT"}
# Rough chance that a player with a game-time tag plays. Hand-set, not fitted.
PLAY_PROBABILITY = {"QUESTIONABLE": 0.75, "DOUBTFUL": 0.25}

EMPTY_SLOT = "0"  # Sleeper marks an empty starting slot with the string "0"
SLOT_ACCEPTS = {
    "FLEX": frozenset({"RB", "WR", "TE"}),
    "WRRB_FLEX": frozenset({"RB", "WR"}),
    "REC_FLEX": frozenset({"WR", "TE"}),
    "SUPER_FLEX": frozenset({"QB", "RB", "WR", "TE"}),
    "IDP_FLEX": frozenset({"DL", "LB", "DB"}),
}
# Positions where only one player per team scores: a backup there is worth
# about zero while the starter is healthy, whatever his recent box scores say.
SINGLE_STARTER_POSITIONS = frozenset({"QB", "K", "DEF"})


def slot_accepts(slot: str) -> FrozenSet[str]:
    """Positions a roster slot takes. A plain slot takes only its own position."""
    return SLOT_ACCEPTS.get(slot, frozenset({slot}))


def ruled_out(status: Optional[str]) -> bool:
    """True when the status is an official 'will not play' (case-insensitive)."""
    return bool(status) and str(status).strip().upper() in RULED_OUT_STATUSES


def play_probability(status: Optional[str]) -> float:
    """1.0 healthy, 0.0 ruled out, a discount for Questionable and Doubtful."""
    if not status:
        return 1.0
    if ruled_out(status):
        return 0.0
    return PLAY_PROBABILITY.get(str(status).strip().upper(), 1.0)


def finite_number(value: object) -> Optional[float]:
    """The value as a float when it is a finite JSON number, else None (booleans, NaN, huge ints)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def clean_text(value: object) -> str:
    """Text from a data feed as one plain line.

    Control and format characters (escape sequences, line breaks, zero-width
    and direction marks) become spaces, and runs of spaces collapse. Player
    names and statuses go through here before a label is built, so a feed
    cannot add lines to a report or an alert, or recolor a terminal.
    """
    text = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") else ch for ch in str(value))
    return " ".join(text.split())


def normalize_team(code: object, aliases: Optional[Mapping[str, str]] = None) -> str:
    """Upper-case team code, with feed-specific spellings mapped to one canonical form."""
    text = str(code or "").strip().upper()
    return (aliases or {}).get(text, text)


def parse_time(text: object) -> datetime:
    """An ISO-8601 timestamp with a UTC offset, as an aware datetime."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("expected an ISO-8601 timestamp such as 2030-11-17T18:00:00+00:00")
    cleaned = text.strip()
    if cleaned[-1] in "Zz":  # fromisoformat only accepts a trailing Z from Python 3.11
        cleaned = cleaned[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(cleaned)
    except ValueError:
        raise ValueError(f"{text!r} is not an ISO-8601 timestamp") from None
    if moment.tzinfo is None:
        raise ValueError(f"{text!r} has no UTC offset; write it like 2030-11-17T18:00:00+00:00")
    return moment


@dataclass(frozen=True)
class Player:
    player_id: str
    name: str
    position: str                       # primary position: for display only
    team: Optional[str] = None
    eligible: Tuple[str, ...] = ()      # every position he can fill: for slot eligibility
    injury_status: Optional[str] = None
    depth_chart_order: Optional[int] = None
    years_exp: Optional[int] = None

    def fits(self, slot: str) -> bool:
        """Slot eligibility uses the full position list, never the primary position alone."""
        return bool(slot_accepts(slot) & set(self.eligible or (self.position,)))

    @property
    def label(self) -> str:
        """The player as reports and alerts name him, as one plain line whatever the record holds."""
        return clean_text(f"{self.name} ({self.position}-{self.team or 'FA'})")

    @property
    def is_backup(self) -> bool:
        order = self.depth_chart_order
        return self.position in SINGLE_STARTER_POSITIONS and order is not None and order > 1

    @property
    def early_career(self) -> bool:
        """First or second season, or unknown: a low projection here is the least reliable."""
        return self.years_exp is None or self.years_exp <= 1


@dataclass(frozen=True)
class WeekUsage:
    """One completed week for one player: output and role."""
    week: int
    points: float
    snap_share: Optional[float] = None  # percent of team offensive snaps, 0 to 100
    touches: int = 0                    # carries plus targets
    played: bool = True


@dataclass(frozen=True)
class Game:
    home: str
    away: str
    kickoff: datetime                   # timezone-aware


@dataclass(frozen=True)
class Roster:
    owner_id: str
    players: Tuple[str, ...]
    starters: Tuple[Optional[str], ...]  # raw, may hold the empty-slot sentinel
    reserve: Tuple[str, ...] = ()
    budget_used: int = 0
    taxi: Tuple[str, ...] = ()

    @property
    def active(self) -> Tuple[str, ...]:
        """Everyone who could start: the roster minus the reserve (IR) and taxi lists."""
        return tuple(p for p in self.players if p not in self.reserve and p not in self.taxi)


@dataclass(frozen=True)
class Snapshot:
    """Everything the decision layer needs for one run. Built once by sources.load_snapshot."""
    season: str
    week: int
    slots: Tuple[str, ...]              # starting slots, in lineup order
    roster_size: Optional[int]          # players allowed outside the reserve list; None if unknown
    players: Mapping[str, Player]
    roster: Roster
    rostered: FrozenSet[str]            # every player id on any roster in the league
    budget_remaining: int = 0
    games: Tuple[Game, ...] = ()
    bye_teams: FrozenSet[str] = frozenset()
    projections: Mapping[str, float] = field(default_factory=dict)
    usage: Mapping[str, Tuple[WeekUsage, ...]] = field(default_factory=dict)
    implied: Mapping[str, float] = field(default_factory=dict)   # team -> implied points
    opponents: Mapping[str, str] = field(default_factory=dict)   # team -> this week's opponent
    trending: Tuple[Tuple[str, int], ...] = ()  # (player id, add count), most added first
    warnings: Tuple[str, ...] = ()
    league_id: str = ""
    games_problem: Optional[str] = None  # why this week's games are unknown; None when they are known
