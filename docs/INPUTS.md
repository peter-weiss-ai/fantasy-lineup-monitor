# Inputs and configuration

League data comes from Sleeper's documented read-only API (or a folder of JSON files in the same shapes).
Three more things are not in that API and are supplied as JSON files you produce each week: projections,
the week's games, and recent usage. `fixtures/league/` has a complete working example of every file.

Team codes must match the ones Sleeper uses for players. If your source spells a team differently, map it
with `team_aliases` in the config. Player ids are Sleeper player ids (for team defenses, the team code).

## projections.json

```json
{"week": 12, "points": {"p01": 18.0, "p02": 15.2, "RDW": 7.0}}
```

- `points`: expected fantasy points for this week, in your league's scoring.
- `week`: if present and not the current week, the file is ignored with a warning.
- Players without a projection fall back to recent form.
- A player on bye can be left out or given 0. When a claim needs a drop, players on bye are ranked by recent
  form rather than this week's zero, so a starter on bye is not offered as the drop because of it.

## games.json

```json
{
 "week": 12,
 "byes": ["GRN", "IRN"],
 "games": [
  {"home": "WIL", "away": "FRN", "kickoff": "2030-11-17T18:00:00+00:00", "total": 47.5, "line": "WIL -3"},
  {"home": "CST", "away": "SUM", "kickoff": "2030-11-17T21:25:00+00:00", "total": 50.5, "line": "EVEN"}
 ]
}
```

- `byes`: the teams on bye. This list is the only source of bye facts: a team that is not listed is never
  treated as being on bye. Without this week's games file there are no bye or lock facts, so the report
  puts a notice first under DO THIS, `check` sends that notice once a week, and `--lock-window-only` runs
  the check instead of staying quiet.
- `kickoff`: ISO-8601 with a UTC offset. Kickoffs decide which players are locked, whether a claim can still
  help, and the pre-kickoff window used by `check --lock-window-only`.
- `total` and `line` (optional): the game total and point spread, used to derive implied team totals.
  `"WIL -3"` means WIL is favored by 3, so WIL is implied at (47.5 + 3) / 2 = 25.25 and FRN at 22.25.
  `"EVEN"`, `"PK"`, a missing line or one that cannot be read splits the total evenly. A game without a usable
  total gives its two teams no adjustment.

## usage.json

```json
{"p10": [{"week": 8, "points": 4.1, "snap_share": 34, "touches": 3},
         {"week": 9, "points": 9.8, "snap_share": 58, "touches": 6},
         {"week": 10, "points": 0, "played": false}]}
```

- One list per player of completed weeks. `points` and `week` are required.
- `snap_share` is the percentage of team offensive snaps (0 to 100); `touches` is carries plus targets.
- `played: false` marks a game he missed; it is left out of both form and role trend.

Missing or stale files are reported under DATA NOTES (and by `check` on standard error) and the report
still runs. A file that exists but is malformed, is not UTF-8, or holds `NaN` or `Infinity`, stops the run
with a one-line error naming the file and the problem.

## config.json

Copy `config.example.json` to `config.json` and edit it. `.gitignore` keeps `config.json`,
`config-<anything>.json` and `<anything>.local.json` out of the repository, so use one of those names for a
personal config: the league id and display name in it are enough to look up the league and every manager in
it through Sleeper's public API.

| Key | Default | Meaning |
| --- | --- | --- |
| `league_id` | none | The number in your league's Sleeper URL. Needed unless you pass `--fixture`. |
| `owner` | none | Your Sleeper user id or display name (matched without regard to case). |
| `timezone` | `UTC` | IANA zone for waiver times and for times shown in reports. |
| `waiver_days` | `["Tue"]` | Days a waiver run processes claims. |
| `waiver_time` | `12:00` | Wall-clock time of a waiver run, in `timezone`. |
| `lock_lead_minutes` | `90` | Size of the pre-kickoff window for `check --lock-window-only`. |
| `min_gain` | `2.5` | Points a free agent must add to the best lineup to be listed as a waiver target. |
| `upgrade_edge` | `3.0` | Expected-points edge before a lineup change is suggested as advice. |
| `team_aliases` | `{}` | Map from a feed's team code to Sleeper's, applied to the games file. |
| `projections`, `games`, `usage` | none | Input file paths. |
| `cache_dir` | `~/.cache/lineup-monitor` | Where to keep the full player list for up to a day (Sleeper asks clients not to fetch it more often). |
| `state_file` | `~/.lineup-monitor/state.json` | Dedupe state for `check`. Several leagues can share one file. |
| `notify` | `stdout` | `stdout`, or `smtp` to send email (see below). |
| `clock` | none | A fixed "now" for replays and demos. Leave it out to use the system clock. |

Relative paths in the config (inputs, `cache_dir`, `state_file`) resolve against the config file's folder,
so a scheduled run does not depend on the current directory. `--state` on the command line is relative to the
current directory, like any other command-line path.

The defaults for waiver days and time are placeholders. Set them to your league's schedule, because the
next waiver run decides whether an emergency add can still help this week.

## Email

With `"notify": "smtp"`, `check` sends a plain-text email over STARTTLS using these environment variables:
`LINEUP_SMTP_HOST`, `LINEUP_SMTP_PORT` (default 587), `LINEUP_SMTP_USER`, `LINEUP_SMTP_PASSWORD`,
`LINEUP_SMTP_TO` and optionally `LINEUP_SMTP_FROM`. The password is read from the environment at send time
and never written anywhere. A missing variable stops every `check` run with a one-line error, not only the
runs that have something to send. If a send fails, the state is not updated, so the next run tries again.

Use a separate mail account that exists only to send these alerts, not your main mailbox. A provider's app
password usually grants full access to the whole account (reading mail as well as sending it), so on a
dedicated account a leaked password exposes nothing else. Keeping the password in an environment variable
keeps it out of the config file and the repository, and away from other users on the machine. It does not
protect it from software running under your own account, which can usually read the environment of your
other processes, and a scheduler such as cron needs the value in a file it loads. Keep that file outside the
repository and readable only by you (`chmod 600`).
