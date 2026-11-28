"""Small builders for tests. Every player, team and number here is invented."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Dict, Iterable, Optional, Sequence

from lineup_monitor.model import Game, Player, Roster, Snapshot, WeekUsage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "fixtures", "league")
SLEEPER_DATA = os.path.join(ROOT, "tests", "data")
UTC = timezone.utc


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def player(pid: str, position: str, team: Optional[str] = "WIL", status: Optional[str] = None,
           eligible: Sequence[str] = (), depth: Optional[int] = None, years: Optional[int] = 5) -> Player:
    return Player(pid, f"Player {pid}", position, team, tuple(eligible) or (position,), status, depth, years)


def index(players: Iterable[Player]) -> Dict[str, Player]:
    return {p.player_id: p for p in players}


def usage(points: Sequence[float], snaps: Sequence[float] = (), touches: Sequence[int] = ()) -> tuple:
    return tuple(WeekUsage(week, pts, snaps[i] if snaps else None, touches[i] if touches else 0)
                 for i, (week, pts) in enumerate(zip(range(1, len(points) + 1), points)))


def snapshot(players: Iterable[Player], starters: Sequence[Optional[str]], bench: Sequence[str] = (),
             slots: Sequence[str] = ("QB", "RB", "WR", "TE", "FLEX", "K"), **extra) -> Snapshot:
    roster_ids = tuple(p for p in starters if p and p != "0") + tuple(bench)
    fields = dict(season="2030", week=5, slots=tuple(slots), roster_size=None, players=index(players),
                  roster=Roster("u1", roster_ids, tuple(starters)), rostered=frozenset(roster_ids),
                  budget_remaining=100,
                  games=(Game("WIL", "FRN", at("2030-10-06T18:00:00")),))
    fields.update(extra)
    return Snapshot(**fields)
