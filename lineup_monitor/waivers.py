"""Waiver-wire logic: when a claim processes, who can be added or dropped, and what a pickup is worth."""
from __future__ import annotations

from datetime import datetime, timedelta, tzinfo
from typing import Callable, Collection, Container, Dict, List, Mapping, Optional, Sequence, Tuple

from .lineup import best_lineup, lineup_total, unavailable_reason
from .model import Player, Snapshot
from .value import Estimate

# (minimum adds in the trending list, low %, high % of the remaining budget)
BID_TIERS = ((200_000, 20, 30), (100_000, 12, 20), (30_000, 5, 12), (5_000, 2, 5), (0, 0, 2))


def suggest_bid(trending_count: Optional[int], budget_remaining: int) -> Optional[Tuple[int, int]]:
    """A rough (low, high) bid from platform-wide add volume and the budget left; None with no budget.

    Always a range, never one number: add counts measure demand across every
    league on the platform and say nothing about what this league will pay.
    """
    if budget_remaining <= 0:
        return None
    count = max(0, trending_count or 0)
    low_pct, high_pct = next((low, high) for floor, low, high in BID_TIERS if count >= floor)
    low = max(1, (budget_remaining * low_pct + 50) // 100)
    return low, max(low, (budget_remaining * high_pct + 50) // 100)


def next_waiver_run(now: datetime, weekdays: Collection[int], run_clock: Tuple[int, int],
                    tz: tzinfo) -> datetime:
    """When a claim placed at `now` will process: the next configured run strictly after it.

    `weekdays` uses Monday = 0. The run time is wall-clock time in the league's zone.
    """
    if not set(weekdays) & set(range(7)):
        raise ValueError("no waiver run days configured")
    local = now.astimezone(tz)
    run = local.replace(hour=run_clock[0], minute=run_clock[1], second=0, microsecond=0)
    if run <= local:
        run += timedelta(days=1)
    while run.weekday() not in weekdays:
        run += timedelta(days=1)
    return run


def unlocked_at(player: Player, kickoff_by_team: Mapping[str, datetime], when: datetime) -> bool:
    """True if the player's game has not kicked off by `when`.

    Two rules hang on this. A claim cannot drop a player whose game started
    before the claim processes (the whole claim is rejected, and the lock lasts
    the rest of the week, not just until the final whistle). And adding a
    player after his kickoff cannot help this week's lineup.
    """
    kickoff = kickoff_by_team.get(player.team or "")
    return kickoff is None or kickoff > when


def _can_fill(pid: str, open_slot: str, snap: Snapshot, kickoff_by_team: Mapping[str, datetime],
              run_at: datetime, exclude: Container[str]) -> bool:
    player = snap.players.get(pid)
    if player is None or pid in snap.rostered or pid in exclude:
        return False
    if not player.fits(open_slot) or player.is_backup:
        return False
    return unavailable_reason(player, snap.bye_teams) is None and unlocked_at(player, kickoff_by_team, run_at)


def pick_emergency_add(open_slot: str, snap: Snapshot, kickoff_by_team: Mapping[str, datetime],
                       run_at: datetime, exclude: Container[str] = (),
                       estimate: Optional[Callable[[str], Estimate]] = None
                       ) -> Optional[Tuple[str, Optional[int]]]:
    """(player id, add count or None) of the free agent to claim for `open_slot` this week.

    The trending list arrives ranked by demand, so the first candidate to pass
    every check wins. When no trending player passes (or the trending feed is
    down), the eligible free agent with the highest expected points among those
    with a projection or usage history is chosen instead, so the answer never
    depends on one optional feed. Skipped either way: anyone already rostered,
    anyone who does not fit the slot, anyone ruled out, on bye or without a
    team, a backup at a single-starter position, and anyone whose game starts
    before the claim runs.
    """
    for pid, count in snap.trending:
        if _can_fill(pid, open_slot, snap, kickoff_by_team, run_at, exclude):
            return pid, count
    if estimate is None:
        return None
    scored = [(estimate(pid).value, pid) for pid in snap.players
              if (pid in snap.projections or pid in snap.usage)
              and _can_fill(pid, open_slot, snap, kickoff_by_team, run_at, exclude)]
    scored = [(value, pid) for value, pid in scored if value > 0]
    if not scored:
        return None
    best = min(scored, key=lambda item: (-item[0], item[1]))
    return best[1], None


def drop_candidates(snap: Snapshot, lineup: Collection[Optional[str]], values: Mapping[str, float],
                    kickoff_by_team: Mapping[str, datetime], run_at: datetime,
                    form: Optional[Mapping[str, float]] = None) -> List[Tuple[str, Optional[str]]]:
    """Bench players in the order to consider dropping them: [(player id, review reason or None)].

    A drop is permanent, so this week's zero must not decide it. Players are
    ranked by expected points, lowest first, except that a player on bye is
    ranked by his recent form (`form`): a starter on bye projects nothing this
    week only because his team is not playing. Established healthy players
    come before anyone whose number is a poor guide, and those are flagged for
    a human look instead of being presented as an ordinary drop: "out" (ruled
    out this week), "bye" (on bye with no recent form to rank him by) and
    "early_career" (first or second season, where projections are least reliable).
    """
    known_form = form or {}
    safe: List[Tuple[float, str]] = []
    review: List[Tuple[float, str, str]] = []
    for pid in snap.roster.active:
        player = snap.players.get(pid)
        if player is None or pid in lineup or not unlocked_at(player, kickoff_by_team, run_at):
            continue
        value = values.get(pid, 0.0)
        reason = unavailable_reason(player, snap.bye_teams)
        flag = "out" if reason == "out" else None
        if reason == "bye":
            if pid in known_form:
                value = known_form[pid]
            else:
                flag = "bye"
        if flag is None and player.early_career:
            flag = "early_career"
        if flag is None:
            safe.append((value, pid))
        else:
            review.append((value, pid, flag))
    return [(pid, None) for _, pid in sorted(safe)] + [(pid, flag) for _, pid, flag in sorted(review)]


def lineup_gain(pid: str, value: float, snap: Snapshot, values: Mapping[str, float],
                locked: Collection[str], pending: Sequence[str] = ()) -> float:
    """Points this week's best lineup gains if `pid` (worth `value`) joins the roster.

    Position-aware by construction: a running back is worth his full value
    when a running back slot is empty, and nothing when every slot he fits
    already holds someone better. A "beats my weakest starter" floor gets both
    of those cases wrong. `pending` players (claims already recommended, with
    their values in `values`) count as rostered, so the gain is measured after
    those claims and a second kicker is not offered for a slot one already fills.
    """
    trial = dict(values)
    trial[pid] = value
    base = snap.roster.active + tuple(p for p in pending if p not in snap.roster.active)
    totals = []
    for roster_ids, worth in ((base, values), (base + (pid,), trial)):
        lineup = best_lineup(snap.slots, roster_ids, snap.players, worth, snap.bye_teams,
                             locked, snap.roster.starters)
        totals.append(lineup_total(lineup, worth))
    return round(totals[1] - totals[0], 2)


def rank_free_agents(snap: Snapshot, values: Mapping[str, float], estimate: Callable[[str], Estimate],
                     locked: Collection[str], kickoff_by_team: Mapping[str, datetime], run_at: datetime,
                     min_gain: float = 2.5, limit: int = 3, per_position: int = 5,
                     pending: Sequence[str] = ()) -> List[Tuple[str, float, Estimate]]:
    """Free agents ranked by marginal lineup gain, best first: [(player id, gain, estimate)].

    Only players with a projection or usage history are considered, and only
    the `per_position` highest expected values at each position go through the
    optimizer. Cutting across positions instead would fill the shortlist with
    quarterbacks, whose raw numbers are high but who rarely add anything.
    `pending` claims are treated as already on the roster (see lineup_gain).
    """
    candidates: List[Tuple[str, Estimate]] = []
    for pid, player in snap.players.items():
        if pid in snap.rostered or pid in pending or player.is_backup:
            continue
        if pid not in snap.projections and pid not in snap.usage:
            continue
        if unavailable_reason(player, snap.bye_teams) or not unlocked_at(player, kickoff_by_team, run_at):
            continue
        found = estimate(pid)
        if found.value > 0:
            candidates.append((pid, found))
    candidates.sort(key=lambda item: (-item[1].value, item[0]))
    shortlist: List[Tuple[str, Estimate]] = []
    taken: Dict[str, int] = {}
    for pid, found in candidates:
        position = snap.players[pid].position
        if taken.get(position, 0) < per_position:
            taken[position] = taken.get(position, 0) + 1
            shortlist.append((pid, found))
    ranked = [(pid, lineup_gain(pid, found.value, snap, values, locked, pending), found)
              for pid, found in shortlist]
    ranked = [item for item in ranked if item[1] >= min_gain]
    ranked.sort(key=lambda item: (-item[1], item[0]))
    return ranked[:limit]
