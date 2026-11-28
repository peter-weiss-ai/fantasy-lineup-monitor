"""Lineup core: availability facts, game locks, exact slot assignment and swap detection."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Collection, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from .model import EMPTY_SLOT, Game, Player, ruled_out, slot_accepts

# Objective tiers for the assignment, largest first: fill a slot, keep a healthy
# current starter, expected points (in cents), then tie-breaks. Each tier is
# larger than everything below it can add up to, and all of it is integer
# arithmetic, so the comparison is exact.
_FILL, _KEEP, _CENT = 10**15, 10**12, 10**4


@dataclass(frozen=True)
class Change:
    """One difference between the current lineup and a recommended one."""
    slot: str                        # where the outgoing player (or the gap) sits today
    player_out: Optional[str]        # None when the slot was simply empty
    player_in: Optional[str]         # None when nobody on the roster can fill the gap
    open_slot: Optional[str] = None  # with player_in None: the slot the recommended lineup leaves open
    # Starters who shift slots to make this change, in order from the gap: (player, from slot, to slot).
    # The last one leaves the slot that player_in takes, or open_slot. Empty when nobody shifts.
    moves: Tuple[Tuple[str, str, str], ...] = ()


def normalize_starters(starters: Sequence[object], slot_count: int) -> List[Optional[str]]:
    """Exactly one entry per slot, each player at most once.

    The "0" sentinel, blanks, missing entries and a repeat of an earlier entry
    become None. A player cannot fill two slots, and the swap pairing below
    relies on that.
    """
    cleaned: List[Optional[str]] = []
    for raw in list(starters)[:slot_count]:
        text = "" if raw is None else str(raw).strip()
        cleaned.append(None if text in ("", EMPTY_SLOT) or text in cleaned else text)
    return cleaned + [None] * (slot_count - len(cleaned))


def unavailable_reason(player: Player, bye_teams: Collection[str]) -> Optional[str]:
    """Why a player is certain to score nothing this week, or None. Facts only, never a projection."""
    if ruled_out(player.injury_status):
        return "out"
    if not player.team:
        return "no_team"
    if player.team in bye_teams:
        return "bye"
    return None


def kickoffs(games: Iterable[Game]) -> Dict[str, datetime]:
    """Team -> its kickoff this week (the earliest one if a team is listed twice)."""
    times: Dict[str, datetime] = {}
    for game in games:
        for team in (game.home, game.away):
            if team not in times or game.kickoff < times[team]:
                times[team] = game.kickoff
    return times


def locked_teams(games: Iterable[Game], now: datetime) -> FrozenSet[str]:
    """Teams whose game has kicked off: their players can no longer be moved."""
    return frozenset(team for team, kickoff in kickoffs(games).items() if kickoff <= now)


def within_lock_window(games: Iterable[Game], teams: Collection[str], now: datetime,
                       lead_minutes: int = 90) -> Optional[Game]:
    """The first game involving one of `teams` with kickoff - lead <= now < kickoff, else None.

    That window is the only time a pre-lock check can help: the inactive list
    is out and the slot has not locked yet.
    """
    lead = timedelta(minutes=lead_minutes)
    for game in sorted(games, key=lambda g: g.kickoff):
        if {game.home, game.away} & set(teams) and timedelta(0) < game.kickoff - now <= lead:
            return game
    return None


def _assign(cost: List[List[int]]) -> List[int]:
    """Minimum-cost assignment of every row to its own column (Hungarian method).

    Needs at least as many columns as rows (with more rows the method never
    finishes, so that is refused). Returns the column chosen for each row.
    """
    # Standard Kuhn-Munkres (Hungarian) algorithm with potentials, in its common O(n^2 m) textbook form:
    # u and v are the row and column potentials, `least` the smallest reduced cost seen per column.
    n, m = len(cost), (len(cost[0]) if cost else 0)
    if n > m:
        raise ValueError(f"assignment needs at least as many columns as rows, got {n} rows and {m} columns")
    u, v = [0] * (n + 1), [0] * (m + 1)
    match = [0] * (m + 1)  # match[j]: the 1-based row assigned to column j, 0 while free
    way = [0] * (m + 1)
    for row in range(1, n + 1):
        match[0], j0 = row, 0
        least: List[float] = [math.inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], math.inf, 0
            for j in range(1, m + 1):
                if used[j]:
                    continue
                reduced = cost[i0 - 1][j - 1] - u[i0] - v[j]
                if reduced < least[j]:
                    least[j], way[j] = reduced, j0
                if least[j] < delta:
                    delta, j1 = least[j], j
            for j in range(m + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    least[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            match[j0] = match[way[j0]]
            j0 = way[j0]
    columns = [0] * n
    for j in range(1, m + 1):
        if match[j]:
            columns[match[j] - 1] = j - 1
    return columns


def best_lineup(slots: Sequence[str], roster_ids: Iterable[str], players: Mapping[str, Player],
                values: Mapping[str, float], bye_teams: Collection[str] = frozenset(),
                locked: Collection[str] = frozenset(), starters: Sequence[object] = (),
                keep_current: bool = False) -> List[Optional[str]]:
    """One entry per slot, in slot order: a player id, or None when nobody available fits.

    Invariants, enforced here by construction instead of by callers:
      * a player on bye, officially ruled out or without a team never fills a slot,
        whatever his projection says;
      * a current starter whose game has kicked off stays pinned to his slot, and a
        locked bench player is never selected;
      * the result always has len(slots) entries, so it can be indexed against `slots`,
        and names each player at most once (a repeated starter counts once).
    The assignment is exact, so a multi-position player cannot strand a slot that
    another arrangement would fill. With keep_current=True every healthy current
    starter keeps a place, and values only decide who fills the gaps.
    """
    current = normalize_starters(starters, len(slots))
    lineup: List[Optional[str]] = [None] * len(slots)
    for i, pid in enumerate(current):
        player = players.get(pid) if pid else None
        if pid and (player is None or player.team in locked):
            lineup[i] = pid  # frozen: his game has started, or there is no record to judge him by
    pinned = {pid for pid in lineup if pid}
    candidates = dict.fromkeys(list(roster_ids) + [pid for pid in current if pid])
    pool = [pid for pid in candidates
            if pid in players and pid not in pinned and players[pid].team not in locked
            and unavailable_reason(players[pid], bye_teams) is None]
    open_slots = [i for i, pid in enumerate(lineup) if pid is None]
    if not open_slots or not pool:
        return lineup
    kept = {pid for pid in current if pid} if keep_current else set()

    def cost(i: int, pid: str) -> int:
        own_slot = current[i] == pid
        if not (players[pid].fits(slots[i]) or (own_slot and pid in kept)):
            return 1  # worse than the free "leave it empty" column, so never chosen
        value = values.get(pid, 0.0)
        cents = int(round(max(-100.0, min(1000.0, value)) * 100)) if math.isfinite(value) else 0
        # Ties: leave the most flexible slot open, then avoid moving a player for no gain.
        tie = 20 * (9 - min(9, len(slot_accepts(slots[i])))) + (10 if own_slot else 0)
        return -(_FILL + (_KEEP if pid in kept else 0) + cents * _CENT + tie)

    matrix = [[cost(i, pid) for pid in pool] + [0] * len(open_slots) for i in open_slots]
    for i, column in zip(open_slots, _assign(matrix)):
        if column < len(pool):
            lineup[i] = pool[column]
    return lineup


def lineup_total(lineup: Iterable[Optional[str]], values: Mapping[str, float]) -> float:
    return sum(values.get(pid, 0.0) for pid in lineup if pid)


def _shifts_into(gap: int, current: Sequence[Optional[str]], recommended: Sequence[Optional[str]],
                 slots: Sequence[str]) -> Tuple[Tuple[Tuple[str, str, str], ...], int]:
    """The starters who shift to fill `gap`, and the index where the shifting stops.

    Walks the recommended lineup back from the gap: the player it puts at
    `gap` started at index i1, the player it puts at i1 started at i2, and so
    on, until an index that holds a newcomer or nobody. Each player appears at
    most once in each lineup, so the walk never revisits an index; the bound
    on the loop only guards against a hang. A move between two slots of the
    same name (RB to RB) changes nothing a manager can see, so it is left out.
    """
    started = {pid: i for i, pid in enumerate(current) if pid}
    moves: List[Tuple[str, str, str]] = []
    at = gap
    for _ in range(len(slots)):
        pid = recommended[at]
        if pid is None or pid not in started or started[pid] == at:
            break
        if slots[started[pid]] != slots[at]:
            moves.append((pid, slots[started[pid]], slots[at]))
        at = started[pid]
    return tuple(moves), at


def lineup_changes(slots: Sequence[str], starters: Sequence[object],
                   recommended: Sequence[Optional[str]]) -> List[Change]:
    """Who actually enters and exits, compared as sets and not slot by slot, with the moves in between.

    The optimizer is free to move a player between interchangeable slots (RB2
    and FLEX, say), so an index-by-index diff reports reshuffles as
    substitutions. Instead, each gap (a slot whose current player leaves, or
    an empty one) is traced back through the recommended lineup: a newcomer
    who takes the gap's own slot fills it directly; otherwise a starter moves
    into the gap from his old slot, another may move into that one, and so on
    until the chain reaches the slot a newcomer takes, or a slot left open.

    Each newcomer is reached from exactly one gap, so the changes taken
    together rebuild the recommended lineup, and each one can be described on
    its own without contradicting the others.
    """
    current = normalize_starters(starters, len(slots))
    recommended = normalize_starters(recommended, len(slots))
    staying = {pid for pid in current if pid} & {pid for pid in recommended if pid}
    changes = []
    for i, pid in enumerate(current):
        if pid in staying:
            continue
        moves, end = _shifts_into(i, current, recommended, slots)
        newcomer = recommended[end] if recommended[end] not in staying else None
        changes.append(Change(slots[i], pid, newcomer, None if newcomer else slots[end], moves))
    return changes
