# Demo

One week of a fantasy football league: the report on who should start, then the alert that goes out once and stays
quiet on the next runs. It all runs on the synthetic league in `fixtures/league/`, where every player, team and
manager is invented and the clock is pinned to a Saturday. Each card is the monitor's real output, drawn by
[make_demo_images.py](make_demo_images.py), and a test fails if one falls out of date.

## 1. The report

![Lineup card for week 12: each slot after the moves, with the four forced swaps showing who goes out (bye, Out) or the empty slot, and who comes in, the kicker added through a waiver claim, and the advice in a quieter WORTH A LOOK box](images/lineup.svg)

Each row is a starting slot with the points the monitor expects from that player this week. DO THIS lists only the
moves a fact forces: two starters on bye (their teams have no game this week), one officially ruled Out, and an empty
FLEX slot (it takes a running back, receiver or tight end). Nobody on the roster can play kicker, so the new kicker
is a free agent added through a waiver claim, a request the league processes at a set time. Projections pick each
replacement. "locked" means that player's game has already started, so he can't be moved. Everything else is advice
under WORTH A LOOK: a starter listed as Questionable (an official injury tag for a player who may not play) and a
bench player expected to score more than a starter.

The same report as text:

![Report excerpt: DO THIS lists four moves forced by a bye, an Out, an empty slot and a kicker on bye; WORTH A LOOK shows its first item, a Questionable receiver; then the lineup after the moves](images/report.svg)

The text is an excerpt: a line ending in "…" goes on, and the opening lines, the second piece of advice and the
waiver targets are left out. The full report is in the [README](../README.md#quick-start).

## 2. Check sends the alert once

![check: "Lineup: 4 new actions for week 12" and the four DO THIS actions](images/check-first.svg)

`check` is the command to run on a schedule. It sends the DO THIS actions not yet sent this week (here printed to the
terminal, or by email) and records them in a state file. In the kicker line, the add count covers all of Sleeper in
the last 24 hours, and the bid is out of the budget this team has left for claims this season.

## 3. Check again: nothing new, nothing sent

![check run twice more: the first prints nothing, the second with -v prints "No new actions since the last check."](images/check-again.svg)

The next run prints nothing. With `-v` (verbose) it says why. A new fact, or a different recommended player, would
send a new alert.

## Run it yourself

```text
python3 -m lineup_monitor report --fixture fixtures/league
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json -v
```

Works on Python 3.9 or later with nothing to install and no network access. Delete `.lineup-monitor/demo-state.json`
to see the alert again.
