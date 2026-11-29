# Demo

A one-minute tour on the synthetic league in `fixtures/league/`: every player, team and manager is invented, and the
clock is pinned to a Saturday. The cards are drawn from the monitor's real output by
[make_demo_images.py](make_demo_images.py), and a test checks they are current.

## 1. The report

![Report excerpt: DO THIS lists four moves forced by a bye, an Out, an empty slot and a kicker on bye; WORTH A LOOK holds a game-time decision; then the lineup after the moves](images/report.svg)

DO THIS lists only the moves a fact forces: a bye, an official Out, an empty slot. Projections pick the replacement.
Everything else is advice under WORTH A LOOK. The card is an excerpt: a line ending in "…" goes on, and the waiver
targets are left out. The full report is in the [README](../README.md#quick-start).

## 2. Check sends the alert once

![check: "Lineup: 4 new actions for week 12" and the four DO THIS actions](images/check-first.svg)

`check` is meant for a scheduler. It sends the DO THIS actions not yet sent this week (here to standard output, or by
email) and records them in a state file.

## 3. Check again: nothing new, nothing sent

![check run twice more: the first prints nothing, the second with -v prints "No new actions since the last check."](images/check-again.svg)

The next run prints nothing. With `-v` it says why. A new fact, or a different recommended player, would send a new
alert.

## Run it yourself

```text
python3 -m lineup_monitor report --fixture fixtures/league
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json -v
```

Python 3.9 or later, nothing to install, no network. Delete `.lineup-monitor/demo-state.json` to see the alert again.
