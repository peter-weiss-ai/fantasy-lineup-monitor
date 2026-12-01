"""Decisions as records, then text. Only facts create a certain decision; everything else is advice.

Certain ("do this"): a starter on bye, ruled out or without a team, an empty
slot, or a missing games file (without it there are no bye or lock facts, so
silence would mislead). Projections choose who replaces him, but never decide
whether a move is needed. Advice: game-time questions, projection edges and
waiver targets, always shown with the numbers behind them.
"""
from __future__ import annotations

import textwrap
from dataclasses import dataclass, field, replace
from datetime import datetime, tzinfo
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from .config import Rules
from .lineup import best_lineup, kickoffs, lineup_changes, locked_teams, normalize_starters, unavailable_reason
from .model import Player, Snapshot, clean_text, play_probability
from .value import Estimate, expected_points
from .waivers import drop_candidates, next_waiver_run, pick_emergency_add, rank_free_agents, suggest_bid

WIDTH = 96
REASONS = {"bye": "is on bye", "out": "is ruled out", "no_team": "is not on a team", "empty": ""}
DROP_CAUTIONS = {
    "out": "he is ruled out, so this week's zero may understate him",
    "bye": "he is on bye and has no recent form to go on, so this week's zero may understate him",
    "early_career": "early in his career, so his projection is the least reliable",
}


@dataclass(frozen=True)
class Decision:
    kind: str                        # certain: data, start, add, unfillable; advice: game_time, upgrade, waiver
    certain: bool
    slot: Optional[str] = None
    player_in: Optional[str] = None
    player_out: Optional[str] = None
    reason: str = ""                 # for a certain decision, the fact behind it
    facts: Mapping[str, Any] = field(default_factory=dict)  # numbers and moves to explain it, never the key

    @property
    def key(self) -> str:
        """Stable identity for dedupe: action, slot and player ids. Numbers and times drift; these do not."""
        if self.kind == "data":
            return f"data:{self.reason}"
        return ":".join((self.kind, self.slot or "-", self.player_out or "-", self.player_in or "-"))


@dataclass(frozen=True)
class Report:
    season: str
    week: int
    now: datetime
    next_run: datetime
    lineup: Tuple[Tuple[str, Optional[str]], ...]   # (slot, player id) after the certain moves and claims
    locked: FrozenSet[str]
    decisions: Tuple[Decision, ...]
    estimates: Mapping[str, Estimate]
    warnings: Tuple[str, ...] = ()
    league: str = ""                                # league and owner, so one state file can serve several
    pending: FrozenSet[str] = frozenset()           # free agents in `lineup` who still need a claim


def checked_snapshot(snap: Snapshot) -> Snapshot:
    """The snapshot with a starters list the roster can back, and a data note for each entry cleared.

    Sleeper only lists active roster players as starters, but a hand-made file
    can name a player who is not on the roster (or is on the reserve or taxi
    list), or the same player twice. Such an entry is treated as an empty slot,
    so nobody off the roster is kept in the lineup and nobody fills two slots.
    Every player on the roster also counts as rostered, so none is offered as
    a free agent.
    """
    active = set(snap.roster.active)
    count = len(snap.slots)
    given = [None if pid is None else str(pid).strip() for pid in snap.roster.starters][:count]
    given += [None] * (count - len(given))
    cleaned: List[Optional[str]] = []
    notes: List[str] = []
    for slot, pid, raw in zip(snap.slots, normalize_starters(snap.roster.starters, count), given):
        who = snap.players[raw].label if raw in snap.players else clean_text(raw or "")
        if pid is None and raw and raw in cleaned:
            notes.append(f"the starters list names {who} twice; his second slot ({slot}) is treated as empty")
        elif pid is not None and pid not in active:
            notes.append(f"the starters list puts {who} at {slot}, but he is not an active player on this "
                         "roster; that slot is treated as empty")
            pid = None
        cleaned.append(pid)
    if not notes and snap.rostered >= set(snap.roster.players):
        return snap
    return replace(snap, roster=replace(snap.roster, starters=tuple(cleaned)),
                   rostered=snap.rostered | set(snap.roster.players), warnings=snap.warnings + tuple(notes))


def build_report(snap: Snapshot, now: datetime, rules: Rules) -> Report:
    """Every decision for this snapshot at `now`. Pure: no clock, network or files."""
    snap = checked_snapshot(snap)

    def estimate(pid: str) -> Estimate:
        return expected_points(snap.players[pid], snap.projections.get(pid), snap.usage.get(pid, ()),
                               snap.implied, snap.opponents)

    roster = [pid for pid in snap.roster.active if pid in snap.players]
    estimates: Dict[str, Estimate] = {pid: estimate(pid) for pid in roster}
    values = {pid: est.value for pid, est in estimates.items()}
    locked, kick = locked_teams(snap.games, now), kickoffs(snap.games)
    run_at = next_waiver_run(now, rules.waiver_days, rules.waiver_time, rules.timezone)
    counts = dict(snap.trending)
    keep = best_lineup(snap.slots, snap.roster.active, snap.players, values, snap.bye_teams, locked,
                       snap.roster.starters, keep_current=True)
    after: List[Optional[str]] = list(keep)  # keep, plus each recommended claim in the slot it fills
    decisions: List[Decision] = []
    if snap.games_problem:
        # Without the games file there are no bye or lock facts, so the silence would be misleading.
        decisions.append(Decision("data", True, reason="games_unknown", facts={"problem": snap.games_problem}))
    adds: List[str] = []
    open_spots = max(0, snap.roster_size - len(snap.roster.active)) if snap.roster_size else 0
    form = {pid: est.form for pid, est in estimates.items() if est.form is not None}
    drops = iter(drop_candidates(snap, keep, values, kick, run_at, form))

    for change in lineup_changes(snap.slots, snap.roster.starters, keep):
        gone = snap.players.get(change.player_out) if change.player_out else None
        reason = "empty" if change.player_out is None else (gone and unavailable_reason(gone, snap.bye_teams))
        if not reason:
            continue  # a healthy starter is never moved by a certain decision
        # Starters who shift slots to make room are named in the decision, so its text stands alone.
        moved: Dict[str, Any] = {"moves": change.moves} if change.moves else {}
        if change.player_in:
            decisions.append(Decision("start", True, change.slot, change.player_in, change.player_out, reason,
                                      moved))
            continue
        slot = change.open_slot or change.slot
        if slot != change.slot:
            moved["vacated"] = change.slot  # a starter moves into the vacated slot and leaves another open
        pick = pick_emergency_add(slot, snap, kick, run_at, exclude=adds, estimate=estimate)
        if pick is None:
            decisions.append(Decision("unfillable", True, slot, None, change.player_out, reason, moved))
            continue
        adds.append(pick[0])
        estimates[pick[0]] = estimate(pick[0])
        where = next((i for i, pid in enumerate(after) if pid is None and snap.slots[i] == slot), None)
        if where is not None:
            after[where] = pick[0]
        facts: Dict[str, Any] = {"adds_24h": pick[1], "bid": suggest_bid(pick[1], snap.budget_remaining),
                                 "budget": snap.budget_remaining, "claim_runs": run_at, **moved}
        if open_spots:
            open_spots -= 1
        else:
            facts["drop"], facts["drop_review"] = next(drops, (None, None))
        decisions.append(Decision("add", True, slot, pick[0], change.player_out, reason, facts))

    in_lineup = {pid for pid in keep if pid}
    for slot, pid in zip(snap.slots, keep):
        player = snap.players.get(pid or "")
        if player is None or player.team in locked or not 0 < play_probability(player.injury_status) < 1:
            continue
        options = [b for b in roster if b not in in_lineup and snap.players[b].fits(slot)
                   and snap.players[b].team not in locked
                   and unavailable_reason(snap.players[b], snap.bye_teams) is None]
        fallback = max(options, key=lambda b: (values[b], b), default=None)
        facts = {"play_probability": play_probability(player.injury_status), "status": player.injury_status}
        own = kick.get(player.team or "")
        other = kick.get(snap.players[fallback].team or "") if fallback else None
        if own and other and other < own:
            facts["decide_by"] = other  # the fallback locks first, so waiting for news is not free
        decisions.append(Decision("game_time", False, slot, fallback, pid, "game_time", facts))

    # Advice is measured against the lineup after the certain moves, claims included.
    worth = dict(values)
    worth.update((pid, estimates[pid].value) for pid in adds)
    pool = snap.roster.active + tuple(adds)
    best = best_lineup(snap.slots, pool, snap.players, worth, snap.bye_teams, locked, after)
    for change in lineup_changes(snap.slots, after, best):
        if change.player_in and change.player_out:
            edge = round(worth[change.player_in] - worth.get(change.player_out, 0.0), 2)
            if edge >= rules.upgrade_edge:
                upgrade: Dict[str, Any] = {"edge": edge}
                if change.moves:  # a reshuffle makes room: he plays where the last moved starter was
                    upgrade.update(plays=snap.slots[best.index(change.player_in)], moves=change.moves)
                decisions.append(Decision("upgrade", False, change.slot, change.player_in, change.player_out,
                                          "expected_points", upgrade))

    for pid, gain, est in rank_free_agents(snap, worth, estimate, locked, kick, run_at, rules.min_gain,
                                           pending=adds):
        estimates[pid] = est
        decisions.append(Decision("waiver", False, None, pid, None, "lineup_gain",
                                  {"gain": gain, "adds_24h": counts.get(pid),
                                   "bid": suggest_bid(counts.get(pid), snap.budget_remaining),
                                   "budget": snap.budget_remaining, "claim_runs": run_at}))
    return Report(snap.season, snap.week, now, run_at, tuple(zip(snap.slots, after)), locked,
                  tuple(decisions), estimates, snap.warnings, f"{snap.league_id or '-'}/{snap.roster.owner_id}",
                  frozenset(adds))


# ---- dedupe ---------------------------------------------------------------------------------------------

def is_state(data: Any) -> bool:
    """True for a dedupe state written by plan_alert, or an empty object."""
    return isinstance(data, dict) and (not data or isinstance(data.get("leagues"), dict))


def plan_alert(report: Report, state: Mapping[str, Any]) -> Tuple[List[Decision], Dict[str, Any]]:
    """(certain decisions not yet sent this week, and the state to store after sending them).

    The state keeps one entry per league and owner, so several configs can share
    one state file. The saved set is the current set, so a resolved action drops
    out and alerts again if it comes back; an unchanged set never re-alerts.
    """
    leagues = state.get("leagues") if isinstance(state.get("leagues"), dict) else {}
    mine = leagues.get(report.league) if isinstance(leagues.get(report.league), dict) else {}
    period = f"{report.season}-{report.week}"
    sent = mine.get("sent") if mine.get("period") == period else None
    sent_keys = {k for k in sent if isinstance(k, str)} if isinstance(sent, list) else set()
    certain = [d for d in report.decisions if d.certain]
    entry = {"period": period, "sent": sorted(d.key for d in certain)}
    return [d for d in certain if d.key not in sent_keys], {"leagues": {**leagues, report.league: entry}}


# ---- rendering: records -> text -------------------------------------------------------------------------

def when(moment: Optional[datetime], tz: tzinfo) -> str:
    if moment is None:
        return "unknown"
    local = moment.astimezone(tz)
    return f"{local:%a %d %b %H:%M} {local.tzname()}"


def explain(est: Estimate) -> str:
    """The parts behind an expected-points figure, in words."""
    parts = [] if est.projection is None else [f"projection {est.projection:.1f}"]
    if est.form is not None:
        parts.append(f"recent form {est.form:.1f}")
    if est.snaps:
        parts.append(f"role {est.trend}: snaps " + "->".join(f"{s:.0f}%" for s in est.snaps)
                     + ", touches " + "->".join(str(t) for t in est.touches))
    if est.play_probability < 1:
        parts.append(f"{est.play_probability:.0%} to play")
    if abs(est.market_factor - 1) >= 0.005:
        parts.append(f"implied-total factor x{est.market_factor:.2f}")
    return "; ".join(parts) or "no data"


def _bid(facts: Mapping[str, Any], tz: tzinfo) -> str:
    adds = facts.get("adds_24h")
    text = f"{adds:,} adds in the last 24 hours. " if adds else "Not on the trending list. "
    if facts.get("bid"):
        low, high = facts["bid"]
        text += f"Suggested bid {low if low == high else f'{low}-{high}'} of {facts['budget']} left. "
    return text + f"The claim runs {when(facts['claim_runs'], tz)}."


def _series(parts: Sequence[str]) -> str:
    """'a', 'a and b', 'a, b and c'."""
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _sentence(parts: Sequence[str]) -> str:
    """The parts as a series, with the first letter in upper case and the rest left alone."""
    text = _series(parts)
    return text[:1].upper() + text[1:]


def describe(d: Decision, players: Mapping[str, Player], est: Mapping[str, Estimate], tz: tzinfo) -> str:
    def name(pid: Optional[str]) -> str:
        return players[pid].label if pid in players else clean_text(pid)  # an id the player list does not know

    def shifts(moves: Sequence[Tuple[str, str, str]]) -> List[str]:
        return [f"move {name(pid)} from {old} to {new}" for pid, old, new in moves]

    def points(pid: Optional[str]) -> str:
        return f"{est[pid].value:.1f}" if pid in est else "unknown"

    def why(pid: Optional[str]) -> str:
        return explain(est[pid]) if pid in est else "no data"

    if d.kind == "data":
        return (f"Inputs: {d.facts['problem']}. Without this week's games, byes and kickoff locks are unknown, "
                "so no bye alert can fire. Supply this week's games file.")
    if d.certain:
        gone = name(d.player_out)
        vacated = d.facts.get("vacated")
        where = vacated or d.slot
        if d.reason == "empty":
            fact = f"{where}: the slot is empty."
        else:
            status = players[d.player_out].injury_status if d.reason == "out" and d.player_out in players else None
            fact = f"{where}: {gone} {REASONS[d.reason]}" + (f" ({status})." if status else ".")
        moves = d.facts.get("moves") or ()
        if d.kind == "start":
            if moves:
                steps = shifts(moves) + [f"start {name(d.player_in)} at {moves[-1][1]}"]
                return f"{fact} {_sentence(steps)}."
            return f"{fact} Start {name(d.player_in)}."
        if moves:
            fact += f" {_sentence(shifts(moves))}, which leaves {d.slot} open."
        if d.kind == "unfillable":
            return (f"{fact} Nobody on the roster can play {d.slot}, and no eligible free agent in the data "
                    "can be claimed before his game starts. The slot will score zero.")
        text = (f"{fact} Nobody on the roster can play {d.slot}. Add {name(d.player_in)}. "
                + _bid(d.facts, tz))
        if "drop" not in d.facts:
            return text + " An open roster spot means no drop is needed."
        if d.facts["drop"] is None:
            return text + " The roster is full and no bench player can be dropped before the claim runs."
        review = d.facts.get("drop_review")
        caution = f" (check first: {DROP_CAUTIONS.get(review, review)})" if review else ""
        return text + f" Drop {name(d.facts['drop'])}{caution}."
    if d.kind == "game_time":
        text = (f"{d.slot}: {name(d.player_out)} is {d.facts['status']}, about "
                f"{d.facts['play_probability']:.0%} to play. ")
        if not d.player_in:
            return text + "Nobody on the bench can replace him."
        text += f"Fallback: {name(d.player_in)}, {points(d.player_in)} expected."
        if "decide_by" in d.facts:
            text += f" The fallback plays first, so decide by {when(d.facts['decide_by'], tz)}."
        return text
    if d.kind == "upgrade":
        moves = d.facts.get("moves") or ()
        room = ""
        if moves:
            moving = [f"{name(pid)} moving from {old} to {new}" for pid, old, new in moves]
            room = f" (he would play {moves[-1][1]}, with {_series(moving)})"
        return (f"{d.slot}: consider {name(d.player_in)} over {name(d.player_out)}{room}, "
                f"{points(d.player_in)} vs {points(d.player_out)} expected. "
                + " ".join(f"{players[p].name if p in players else clean_text(p)}: {why(p)}."
                           for p in (d.player_in, d.player_out)))
    return (f"{name(d.player_in)}: adds {d.facts['gain']:.1f} points to this week's best lineup. "
            f"Why: {why(d.player_in)}. " + _bid(d.facts, tz))


def render_text(report: Report, players: Mapping[str, Player], tz: tzinfo) -> str:
    def section(title: str, kinds: Sequence[str], numbered: bool) -> List[str]:
        chosen = [d for d in report.decisions if d.kind in kinds]
        lines = [title] + ([] if chosen else ["  Nothing."])
        for n, d in enumerate(chosen, 1):
            marker = f"  {n}. " if numbered else "  - "
            lines.append(textwrap.fill(describe(d, players, report.estimates, tz), width=WIDTH,
                                       initial_indent=marker, subsequent_indent=" " * len(marker),
                                       break_on_hyphens=False))
        return lines + [""]

    out = [f"Week {report.week} lineup check, {report.season} season",
           f"Clock: {when(report.now, tz)}. Next waiver run: {when(report.next_run, tz)}.", ""]
    out += section("DO THIS (facts only: byes, official statuses, empty slots, missing inputs)",
                   ("data", "start", "add", "unfillable"), True)
    out += section("WORTH A LOOK (advice, not certainties)", ("game_time", "upgrade"), False)
    out += section("WAIVER TARGETS (ranked by points added to this week's best lineup)", ("waiver",), False)
    out.append("LINEUP AFTER THE DO THIS MOVES")
    for slot, pid in report.lineup:
        if pid is None:
            out.append(f"  {slot:<5} (empty)")
            continue
        value = report.estimates[pid].value if pid in report.estimates else None
        label = players[pid].label if pid in players else clean_text(pid)
        shown = "" if value is None else f"{value:5.1f}"
        flag = "  locked" if pid in players and players[pid].team in report.locked else ""
        if pid in report.pending:
            flag = "  after the claim"
        out.append(f"  {slot:<5} {label:<28} {shown}{flag}")
    if report.warnings:
        out += ["", "DATA NOTES"]
        out += [textwrap.fill(w, width=WIDTH, initial_indent="  - ", subsequent_indent="    ",
                              break_on_hyphens=False) for w in report.warnings]
    return "\n".join(out) + "\n"


def as_dict(report: Report, players: Mapping[str, Player]) -> Dict[str, Any]:
    """The report as plain JSON-ready data."""
    def plain(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, (tuple, list)):
            return [plain(v) for v in value]
        return value

    return {"season": report.season, "week": report.week, "now": plain(report.now),
            "next_waiver_run": plain(report.next_run), "warnings": list(report.warnings),
            "decisions": [{"key": d.key, "kind": d.kind, "certain": d.certain, "slot": d.slot,
                           "player_in": d.player_in, "player_out": d.player_out, "reason": d.reason,
                           "facts": {k: plain(v) for k, v in d.facts.items()}} for d in report.decisions],
            "lineup": [{"slot": s, "player_id": p, "name": players[p].name if p in players else None,
                        "expected": report.estimates[p].value if p in report.estimates else None,
                        "needs_claim": p in report.pending}
                       for s, p in report.lineup]}
