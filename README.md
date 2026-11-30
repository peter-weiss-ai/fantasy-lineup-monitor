# Fantasy lineup monitor

A certainty-first lineup advisor for Sleeper fantasy football leagues: it says "do this" only when a fact forces a change to who starts this week, and explains everything else.

[![tests](https://github.com/peter-weiss-ai/fantasy-lineup-monitor/actions/workflows/tests.yml/badge.svg)](https://github.com/peter-weiss-ai/fantasy-lineup-monitor/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![Python 3.9 to 3.13](https://img.shields.io/badge/python-3.9%20to%203.13-blue.svg)

![Week 12 lineup card from the report on the synthetic league: four swaps forced by facts (a running back on bye, a tight end ruled Out, an empty FLEX slot, and a kicker on bye replaced by a free agent added through a waiver claim), each showing who goes out, or the empty slot, and who comes in, plus a quieter WORTH A LOOK box with the advice](docs/images/lineup.svg)

**[See a lineup report and its alerts →](docs/DEMO.md)**

**Design principle.** A "do this" line can only come from a fact: a starter on bye (his team has no game this
week), officially ruled out or not on a team, an empty slot, or a missing games file. Projections (point
forecasts for each player) choose the replacement but never decide whether a move is needed. Everything else (a
starter who might not play, a bench player expected to outscore a starter, free agents worth adding) is labeled
advice and shown with the numbers behind it.

It reads only Sleeper's documented read-only endpoints and JSON files you supply. Not affiliated with or
endorsed by Sleeper.

## What it does

- Reads a league from Sleeper's documented read-only API (league, rosters, users, players, the current NFL week,
  the players most added across Sleeper), or from a folder of JSON files in the same shapes.
- Takes this week's projections, games (kickoffs, byes, and the betting totals and spreads) and recent usage
  (snap share and touches) as JSON input files, so no data source is scraped. The formats are in
  [docs/INPUTS.md](docs/INPUTS.md).
- Picks the lineup with an exact assignment of players to the slots each can fill (FLEX takes a running back,
  receiver or tight end), never starting a player who is on bye, ruled out, without a team or on the reserve or
  taxi list, and never moving a player whose game has kicked off (Sleeper locks him for the week).
- When nobody on the roster can fill a slot, picks the most-added free agent whose game starts after the next
  waiver run, when the league processes claims (requests to add a free agent). If none of the most-added players
  qualifies, it takes the eligible free agent with the most expected points. It suggests a rough bid range out of
  the team's season budget for claims, and a player to drop if the roster is full.
- Gives advice separately: a fallback and a decide-by time for a starter who might not play, a bench player
  expected to outscore a starter by at least a set margin, and free agents ranked by the points they would add
  to the lineup after the claims above.
- `check` sends only the "do this" actions it has not already sent this week (to standard output, or email over
  SMTP), prints nothing when nothing is new, and writes data warnings to standard error. It never changes a
  lineup or places a claim.

## Quick start

No install step and no dependencies beyond Python 3.9 or later. From the repository root, run the report on the
bundled synthetic league (every player, team and manager in it is invented):

```
python3 -m lineup_monitor report --fixture fixtures/league
```

```
Week 12 lineup check, 2030 season
Clock: Sat 16 Nov 15:00 UTC. Next waiver run: Sun 17 Nov 12:00 UTC.

DO THIS (facts only: byes, official statuses, empty slots, missing inputs)
  1. RB: Marlo Quint (RB-GRN) is on bye. Start Nils Hargrove (RB-FRN).
  2. TE: Rafe Dunmore (TE-SUM) is ruled out (Out). Start Hollis Grey (TE-CST).
  3. FLEX: the slot is empty. Start Kip Larkin (WR-WIL).
  4. K: Remy Falk (K-IRN) is on bye. Nobody on the roster can play K. Add Arlo Finch (K-WIL).
     18,900 adds in the last 24 hours. Suggested bid 1-3 of 63 left. The claim runs Sun 17 Nov
     12:00 UTC. An open roster spot means no drop is needed.

WORTH A LOOK (advice, not certainties)
  - WR: Jory Penhall (WR-CST) is Questionable, about 75% to play. Fallback: Ty Bramwell
    (WR-FRN), 12.7 expected. The fallback plays first, so decide by Sun 17 Nov 18:00 UTC.
  - WR: consider Ty Bramwell (WR-FRN) over Ellis Brandt (WR-BAY), 12.7 vs 9.3 expected. Ty
    Bramwell: projection 7.5; recent form 14.7; role rising: snaps 20%->28%->55%->70%, touches
    2->3->7->8; implied-total factor x0.98. Ellis Brandt: projection 10.5; recent form 7.0; role
    falling: snaps 82%->80%->61%->48%, touches 9->8->5->3; implied-total factor x0.96.

WAIVER TARGETS (ranked by points added to this week's best lineup)
  - Gideon Rusk (RB-RDW): adds 3.2 points to this week's best lineup. Why: projection 12.5;
    recent form 12.3; role steady: snaps 45%->47%->44%->46%, touches 10->11->10->12. Not on the
    trending list. Suggested bid 1 of 63 left. The claim runs Sun 17 Nov 12:00 UTC.
  - Emmett Sorrel (TE-WIL): adds 2.8 points to this week's best lineup. Why: projection 9.9;
    recent form 9.2; role steady: snaps 55%->63%->66%->70%, touches 4->5->6->7; implied-total
    factor x1.05. 6,100 adds in the last 24 hours. Suggested bid 1-3 of 63 left. The claim runs
    Sun 17 Nov 12:00 UTC.

LINEUP AFTER THE DO THIS MOVES
  QB    Corin Ashby (QB-LAK)          16.9  locked
  RB    Tobin Vale (RB-WIL)           16.5
  RB    Nils Hargrove (RB-FRN)         9.2
  WR    Jory Penhall (WR-CST)         11.3
  WR    Ellis Brandt (WR-BAY)          9.3
  TE    Hollis Grey (TE-CST)           7.3
  FLEX  Kip Larkin (WR-WIL)           14.7
  K     Arlo Finch (K-WIL)             9.0  after the claim
  DEF   Redwood Rangers (DEF-RDW)      7.2
```

The fixture pins the clock to a Saturday so the output is the same on every run. Add `--json` for the same
decisions as structured records.

`check` sends only actions it has not sent this week. The second run below prints nothing; `-v` on the third
says why:

```
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json
python3 -m lineup_monitor check --fixture fixtures/league --state .lineup-monitor/demo-state.json -v
```

```
Lineup: 4 new actions for week 12

1. RB: Marlo Quint (RB-GRN) is on bye. Start Nils Hargrove (RB-FRN).
2. TE: Rafe Dunmore (TE-SUM) is ruled out (Out). Start Hollis Grey (TE-CST).
3. FLEX: the slot is empty. Start Kip Larkin (WR-WIL).
4. K: Remy Falk (K-IRN) is on bye. Nobody on the roster can play K. Add Arlo Finch (K-WIL).
   18,900 adds in the last 24 hours. Suggested bid 1-3 of 63 left. The claim runs Sun 17 Nov
   12:00 UTC. An open roster spot means no drop is needed.
No new actions since the last check.
```

To use your own league, copy `config.example.json` to `config.json` (git-ignored), set `league_id`, `owner`,
your league's waiver schedule and the three input files, then run
`python3 -m lineup_monitor report --config config.json`. Until `league_id` is set it stops with
`error: league_id must be the number in your league's URL`. For scheduled use,
`python3 -m lineup_monitor check --config config.json --lock-window-only` exits after reading the data unless
one of your players' games kicks off within the next 90 minutes, which is when official inactive lists are
usually out, or this week's games file is missing.

## How it works

The command line reads the clock once and builds a `Snapshot`: typed records for the roster, players, games,
projections, usage and implied team totals. Everything after that is pure functions of the snapshot and an
injected time, so the decision layer never touches the network, the system clock or module state.

```mermaid
flowchart LR
    API["Sleeper v1 API<br/>or fixture folder"] --> SRC["sources.py<br/>parse to typed records"]
    IN["Input files<br/>projections, games, usage"] --> SRC
    SRC --> SNAP["Snapshot"]
    SNAP --> VAL["value.py<br/>expected points"]
    VAL --> LINE["lineup.py<br/>exact assignment with<br/>bye, out and lock rules"]
    LINE --> DEC["alerts.py<br/>decisions as records"]
    DEC --> REP["report<br/>text or JSON"]
    DEC --> CHK["check<br/>dedupe by stable key"]
    CHK --> OUT["notify.py<br/>stdout or SMTP"]
```

- **Expected points** are the monitor's estimate of a player's score this week. They blend recent form with the
  projection, weighted by the role trend from snap share (how often he is on the field) and touches (carries plus
  passes thrown his way): 75% on the last two games when the role is rising, 75% on the projection when it is
  falling, 50/50 otherwise. The blend is then multiplied by a play probability for injury tags (Questionable 0.75,
  Doubtful 0.25) and by a matchup factor from implied team totals (the points the betting total and spread imply
  each team will score), damped with a square root so it only nudges the estimate.
- **Certain moves** come from the lineup that keeps every healthy starter and fills only the slots facts have
  opened, with an emergency claim for a slot nobody on the roster can play. When a starter has to change slots
  to make room, the decision names each move. **Advice** compares that lineup, claims included, with the
  unconstrained best one.
- **Waiver value** is marginal: the best lineup with the player minus the best lineup without him, both
  measured after the recommended claims.

## Design decisions

- **Facts trigger, projections choose.** Alerts stay trustworthy because nothing projection-based can produce a
  "do this" line. The trade-off is that a real projection edge, however large, only ever appears as advice.
- **Exact assignment instead of a greedy pass.** Multi-position players and flex slots make greedy slot filling
  strand slots that another arrangement would fill. The optimizer is a Hungarian-method assignment over integer
  objective tiers (fill a slot, keep a healthy starter, then expected points). The cost is about 40 lines of
  algorithm that a greedy loop would not need.
- **Swaps are a set difference, then a trace.** Moving a player from RB to FLEX is not a substitution, so only
  players who enter or leave the lineup are reported. Each gap is traced back through the recommended lineup
  to the newcomer who fills it (or the slot left open), and every move on the way is named, as in "Move A from
  FLEX to RB and start B at FLEX". Every alert can then be followed without the lineup listing. The trade-off
  is that the sentence follows the optimizer's arrangement exactly, so a chain of moves makes a long sentence.
- **Inputs are files, not scrapers.** Only Sleeper's documented endpoints are called, with a timeout, one retry
  and a once-a-day cache for the large player list. Projections, the schedule and totals come from files you
  supply, which means producing three JSON files each week.
- **Dedupe on identity, deliver at least once.** Keys are built from action type, slot and player ids, so numbers
  in a message never cause a re-alert; a different recommended player does. State is saved only after a
  successful send, so a crash between sending and saving can repeat one alert.
- **Hand-set weights, named as such.** The blend weights, play probabilities, 15-percentage-point snap-share
  threshold and damping are heuristics that have not been fitted or backtested. They only rank options; they
  cannot trigger an alert.

## How I know it works

- 154 `unittest` tests: `python3 -m unittest discover -s tests -v`. They pass on Python 3.9 and 3.13
  locally, and the CI workflow runs them on 3.10 and 3.13. No test touches the network. The workflow itself
  runs with a read-only token and keeps no credentials after checkout; `tests/test_workflows.py` checks both.
- One test per invariant: exactly one lineup entry per slot with `None` for an unfillable slot; a bye or ruled-out
  player with a 99-point projection never beats a healthy option; case-insensitive status matching; multi-position
  eligibility; ties fill the narrow slot and do not move a player for no gain; locked starters pinned and locked
  bench players never chosen; reserve and taxi players never active; reshuffles not reported as swaps, and every
  starter who changes slots named once, in a chain from a gap to its newcomer or to the slot left open (including
  a seeded 500-roster property test); the `"0"` empty-slot marker; emergency-add skip rules, order and the
  fallback when no trending player qualifies; a drop never decided by a starter's bye-week zero; waiver gains
  measured after the claims; play-probability discounts; role trend steady, rising and not rising when touches
  collapse; implied-total parsing, untrustworthy spreads and the defense factor; bid tiers; the next waiver run
  from every weekday with an injected clock; lock-window boundaries; stable dedupe keys that change only with the
  recommended player; a stale games file alerting once instead of going quiet.
- The Sleeper parsers are tested against hand-written files in the documented response shapes, and the HTTP layer
  against a fake opener (retry once, no retry on a client error, cache never stores an empty answer). Bad input
  files (not UTF-8, `NaN`, `Infinity`, numbers too large to use, a number where a list of player ids belongs) and
  bad state paths end in a one-line error instead of a traceback. A starters list that names someone off the
  roster or one player twice becomes a data note, checked by a seeded 150-run property test.
- Measured: on 1,000 seeded random rosters (7 slots including FLEX and SUPER_FLEX, 2 to 9 players, some ruled
  out), the optimizer's slots filled and total points match brute-force enumeration (trying every possible
  lineup) in every case. Reproduce with `python3 -m unittest discover -s tests -p test_lineup.py -v` (the test
  is `test_matches_brute_force_on_random_rosters`).
- The demo images in `docs/images/` are drawn from the real output on the synthetic league, and a test runs
  `python3 docs/make_demo_images.py --check` so they stay current.
- What is not covered: the tests read files in Sleeper's response shapes, not a live league, and SMTP is tested
  against a mock client, not a server.

## Limits

- Advice only. Sleeper's API is read-only, so every move is still made by hand.
- You supply projections, the schedule (kickoffs, byes, totals and spreads) and usage each week; none are bundled.
- Emergency adds are timed against the next waiver run. Instant free-agent pickups are not modeled, so a slot
  can be reported as unfillable when a free agent could in fact be added directly.
- Bid ranges are rough tiers from platform-wide add counts and the budget left. They know nothing about how a
  given league bids.
- The weights and thresholds are heuristics that have not been validated against results (see above). Scoring
  settings are not read; values come from the input files.
- Each action is sent once a week. If it is not acted on, there is no second reminder before kickoff.
- It does not suggest reserve (IR) or taxi-squad moves; players on either list are simply never started.
  Individual-defensive-player positions are handled only through slot eligibility.
- Two `check` runs at the same time (for one league, or two leagues sharing a state file) are not locked
  against each other, so overlapping schedules can send an alert twice.

## Where to look first

- [lineup_monitor/lineup.py](lineup_monitor/lineup.py): the exact slot assignment, the bye, out and lock
  invariants, and set-based swap detection that names every move.
- [lineup_monitor/alerts.py](lineup_monitor/alerts.py): how facts become "do this" lines and everything else
  becomes advice; dedupe keys and text rendering.
- [lineup_monitor/value.py](lineup_monitor/value.py): the blend, role trend and implied team totals.
- [tests/test_lineup.py](tests/test_lineup.py): the invariants, the brute-force comparison and the pairing
  property test.
- [docs/DECISIONS.md](docs/DECISIONS.md): six lessons in symptom, cause, fix and lesson form, each tied to a
  test.
- [fixtures/league/](fixtures/league/): the synthetic league behind the demo, in Sleeper's response shapes.

## Credits

Designed by me, built with Claude Code. The repository contains only synthetic example data.

More projects: [github.com/peter-weiss-ai](https://github.com/peter-weiss-ai).

## License

MIT. See [LICENSE](LICENSE).
