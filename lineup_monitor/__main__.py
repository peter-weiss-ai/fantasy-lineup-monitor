"""Command line: `python3 -m lineup_monitor report` prints everything; `check` sends new facts once.

`check` is meant for a scheduler such as cron: it prints nothing when there is
nothing new, sends alerts through the configured notifier, and writes warnings
and errors to standard error.
"""
from __future__ import annotations

import argparse
import json
import os
import smtplib
import sys
import textwrap
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .alerts import WIDTH, Decision, Report, as_dict, build_report, describe, is_state, plan_alert, render_text
from .config import Config, ConfigError, check_writable, load_config, read_json, write_json_atomic
from .lineup import within_lock_window
from .model import Snapshot, parse_time
from .notify import make_notifier
from .sources import FixtureSource, SleeperSource, SourceError, load_snapshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m lineup_monitor",
        description="Certainty-first lineup advisor for a Sleeper fantasy football league. "
                    "It reads data and prints advice; it never changes a lineup.")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.required = True
    report = commands.add_parser("report", help="print the full report: actions, advice, waiver targets")
    check = commands.add_parser("check", help="send the 'do this' actions not already sent this week")
    for sub in (report, check):
        sub.add_argument("--config", metavar="FILE", help="config JSON (see config.example.json)")
        sub.add_argument("--fixture", metavar="DIR",
                         help="read league data from a folder of JSON files instead of Sleeper; "
                              "uses DIR/config.json when --config is not given")
        sub.add_argument("--now", metavar="TIME", help="pin the clock, e.g. 2030-11-16T15:00:00+00:00")
    report.add_argument("--json", action="store_true", help="print the decisions as JSON")
    check.add_argument("--state", metavar="FILE", help="dedupe state file (default: state_file in the config)")
    check.add_argument("--lock-window-only", action="store_true",
                       help="exit quietly unless a rostered player's game kicks off within lock_lead_minutes")
    check.add_argument("-v", "--verbose", action="store_true",
                       help="say so when there is nothing new (by default a quiet run prints nothing)")
    return parser


def setup(args: argparse.Namespace) -> Tuple[Config, Snapshot, datetime]:
    if not args.config and not args.fixture:
        raise ConfigError("give --config FILE, --fixture DIR, or both (see --help)")
    fixture_config = os.path.join(args.fixture, "config.json") if args.fixture else ""
    if args.config:
        config = load_config(args.config)
    elif os.path.exists(fixture_config):
        config = load_config(fixture_config)
    else:
        config = Config()
    if args.fixture:
        source = FixtureSource(args.fixture)
    elif config.league_id:
        source = SleeperSource(config.league_id, config.cache_dir)
    else:
        raise ConfigError("the config needs league_id to read from Sleeper")
    if not config.owner:
        raise ConfigError("the config needs owner: your Sleeper user id or display name")
    try:
        now = parse_time(args.now) if args.now else config.clock or datetime.now(timezone.utc)
    except ValueError as err:
        raise ConfigError(f"--now: {err}") from None
    return config, load_snapshot(source, config.owner, config.inputs, config.rules.team_aliases), now


def load_state(path: str) -> Tuple[Dict[str, Any], Optional[str]]:
    """The dedupe state, or an empty one with a warning when the file is unreadable.

    A readable JSON file that is not a state file (a config passed by mistake,
    say) is refused rather than overwritten.
    """
    if not os.path.exists(os.path.expanduser(path)):
        return {}, None
    try:
        data = read_json(path, "state file")
    except ConfigError as err:
        return {}, f"{err}; starting with empty state"
    if not is_state(data):
        raise ConfigError(f"{path} is not a lineup-monitor state file, so it was left unchanged; "
                          "point --state or state_file at a new file")
    return data, None


def alert_body(fresh: List[Decision], report: Report, snap: Snapshot, config: Config) -> str:
    lines: List[str] = []
    for n, decision in enumerate(fresh, 1):
        text = describe(decision, snap.players, report.estimates, config.rules.timezone)
        lines.append(textwrap.fill(text, width=WIDTH, initial_indent=f"{n}. ", subsequent_indent="   ",
                                   break_on_hyphens=False))
    if report.warnings:
        lines += ["", "Data notes:"]
        lines += [textwrap.fill(note, width=WIDTH, initial_indent="- ", subsequent_indent="  ",
                                break_on_hyphens=False) for note in report.warnings]
    return "\n".join(lines) + "\n"


def run_check(args: argparse.Namespace, config: Config, snap: Snapshot, now: datetime) -> int:
    # Built before anything else, so a missing SMTP setting fails on quiet runs too, not only when
    # an alert is due; and the state path is checked before anything is sent.
    notifier = make_notifier(config.notify)
    state_path = args.state or config.state_file
    check_writable(state_path, "state file")
    if args.lock_window_only and snap.games_problem is None:  # without games, every window is unknown
        teams = {snap.players[p].team for p in snap.roster.active if p in snap.players}
        if within_lock_window(snap.games, {t for t in teams if t}, now, config.rules.lock_lead_minutes) is None:
            if args.verbose:
                print("Outside every lock window: nothing to check.")
            return 0
    state, warning = load_state(state_path)
    report = build_report(snap, now, config.rules)
    for note in ([warning] if warning else []) + list(report.warnings):
        print(f"warning: {note}", file=sys.stderr)
    fresh, new_state = plan_alert(report, state)
    if fresh:
        subject = f"Lineup: {len(fresh)} new action{'s' if len(fresh) > 1 else ''} for week {snap.week}"
        try:
            notifier.send(subject, alert_body(fresh, report, snap, config))
        except (smtplib.SMTPException, OSError) as err:
            # State is saved only after a successful send, so the next run retries.
            print(f"error: could not send the alert ({err}); the next run will retry", file=sys.stderr)
            return 1
    elif args.verbose:
        print("No new actions since the last check.")
    write_json_atomic(state_path, new_state)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config, snap, now = setup(args)
        if args.command == "check":
            return run_check(args, config, snap, now)
        report = build_report(snap, now, config.rules)
        if args.json:
            print(json.dumps(as_dict(report, snap.players), indent=1))
        else:
            sys.stdout.write(render_text(report, snap.players, config.rules.timezone))
        return 0
    except (ConfigError, SourceError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    except OSError as err:  # for example a state or cache folder that cannot be written
        print(f"error: {err.strerror or err}: {err.filename or ''}".rstrip(": "), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
