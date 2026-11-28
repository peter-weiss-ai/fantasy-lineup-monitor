"""Configuration and file helpers. League rules live here, with neutral defaults, never in the code paths."""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from typing import Any, Dict, Mapping, Optional, Tuple

from .model import finite_number, parse_time

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
NOTIFIERS = ("stdout", "smtp")


class ConfigError(ValueError):
    """A mistake in a config or input file, reported as a one-line message instead of a traceback."""


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a number JSON allows")


def _finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"{text} is too large to be a number here")
    return number


def read_json(path: str, what: str) -> Any:
    """Parse a UTF-8 JSON file. NaN, Infinity and overflowing numbers are refused, not passed on."""
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as handle:
            return json.load(handle, parse_constant=_reject_constant, parse_float=_finite_float)
    except FileNotFoundError:
        raise ConfigError(f"{what} not found: {path}") from None
    except IsADirectoryError:
        raise ConfigError(f"{what} is a folder, not a file: {path}") from None
    except json.JSONDecodeError as err:
        raise ConfigError(f"{what} is not valid JSON ({path}, line {err.lineno}): {err.msg}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{what} is not UTF-8 text ({path})") from None
    except ValueError as err:
        raise ConfigError(f"{what} is not valid JSON ({path}): {err}") from None
    except OSError as err:
        raise ConfigError(f"cannot read {what} ({path}): {err.strerror}") from None


def write_json_atomic(path: str, data: Any) -> None:
    """Write to a temp file in the same folder, then rename over the target: never a half-written file.

    An OSError names the target path, not the temp file.
    """
    target = os.path.expanduser(path)
    folder = os.path.dirname(os.path.abspath(target))
    temp = None
    try:
        os.makedirs(folder, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=1, sort_keys=True, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, target)
    except BaseException as err:
        if temp and os.path.exists(temp):
            os.unlink(temp)
        if isinstance(err, OSError):
            raise OSError(err.errno, err.strerror or str(err), path) from None
        raise


def check_writable(path: str, what: str) -> None:
    """Fail now, with a clear message, if `path` could not be replaced by write_json_atomic later."""
    target = os.path.expanduser(path)
    if os.path.isdir(target):
        raise ConfigError(f"{what} is a folder, not a file: {path}")
    try:
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        handle, probe = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(target)), prefix=".tmp-")
        os.close(handle)
        os.unlink(probe)
    except OSError as err:
        raise ConfigError(f"cannot write {what} ({path}): {err.strerror or err}") from None


def load_timezone(name: str) -> tzinfo:
    if name.upper() == "UTC":
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # unknown name, or no time zone database on this machine
        raise ConfigError(f"unknown time zone {name!r}; use an IANA name such as Europe/London, or UTC") from None


@dataclass(frozen=True)
class Rules:
    """League rules and thresholds the decision layer reads. Defaults are placeholders: set your league's."""
    timezone_name: str = "UTC"
    timezone: tzinfo = timezone.utc
    waiver_days: Tuple[int, ...] = (1,)        # Monday = 0
    waiver_time: Tuple[int, int] = (12, 0)     # wall-clock time in `timezone`
    lock_lead_minutes: int = 90                # how long before kickoff inactives are usually known
    min_gain: float = 2.5                      # lineup points a waiver target must add to be listed
    upgrade_edge: float = 3.0                  # expected-points edge before a swap is even suggested
    team_aliases: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    rules: Rules = field(default_factory=Rules)
    league_id: Optional[str] = None
    owner: Optional[str] = None                # Sleeper user id or display name
    inputs: Mapping[str, Optional[str]] = field(default_factory=dict)  # projections, games, usage
    cache_dir: Optional[str] = "~/.cache/lineup-monitor"   # once-a-day copy of the large player list
    state_file: str = "~/.lineup-monitor/state.json"
    notify: str = "stdout"
    clock: Optional[datetime] = None           # fixed "now" for replays and demos


def _weekday(text: object) -> int:
    key = str(text).strip().lower()[:3]
    if key not in WEEKDAYS:
        raise ConfigError(f"waiver_days: {text!r} is not a weekday (use Mon, Tue, ... Sun)")
    return WEEKDAYS.index(key)


def _clock_time(text: object) -> Tuple[int, int]:
    try:
        hour, minute = (int(part) for part in str(text).split(":"))
    except ValueError:
        raise ConfigError(f"waiver_time: {text!r} is not HH:MM") from None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ConfigError(f"waiver_time: {text!r} is not a valid time of day")
    return hour, minute


def _number(raw: Mapping[str, Any], key: str, default: float, most: float = 1e6) -> float:
    value = raw.get(key, default)
    number = finite_number(value)
    if number is None or not 0 <= number <= most:
        raise ConfigError(f"{key} must be a number from 0 to {most:g}, got {value!r}")
    return number


def parse_config(raw: Any, base_dir: str = ".") -> Config:
    """Validate a parsed config file. Relative paths in it resolve against `base_dir`, its folder."""
    if not isinstance(raw, dict):
        raise ConfigError("config must be a JSON object")
    days = raw.get("waiver_days", ["Tue"])
    if not isinstance(days, list) or not days:
        raise ConfigError("waiver_days must be a non-empty list such as [\"Tue\"]")
    aliases = raw.get("team_aliases", {})
    if not isinstance(aliases, dict):
        raise ConfigError("team_aliases must map a feed's team code to the league's, e.g. {\"JAC\": \"JAX\"}")
    zone = str(raw.get("timezone", "UTC"))
    rules = Rules(zone, load_timezone(zone), tuple(sorted({_weekday(d) for d in days})),
                  _clock_time(raw.get("waiver_time", "12:00")),
                  int(_number(raw, "lock_lead_minutes", 90, most=7 * 24 * 60)), _number(raw, "min_gain", 2.5),
                  _number(raw, "upgrade_edge", 3.0),
                  {str(k).upper(): str(v).upper() for k, v in aliases.items()})
    for name in ("projections", "games", "usage", "cache_dir", "state_file"):
        if raw.get(name) is not None and not isinstance(raw[name], str):
            raise ConfigError(f"{name} must be a path written as a string")

    def resolve(path: str) -> str:
        return os.path.join(base_dir, os.path.expanduser(path))  # an absolute or ~ path is kept as is

    inputs: Dict[str, Optional[str]] = {}
    for name in ("projections", "games", "usage"):
        path = raw.get(name)
        inputs[name] = None if not path else resolve(path)
    notify = str(raw.get("notify", "stdout"))
    if notify not in NOTIFIERS:
        raise ConfigError(f"notify must be one of {', '.join(NOTIFIERS)}, got {notify!r}")
    try:
        clock = parse_time(raw["clock"]) if raw.get("clock") else None
    except ValueError as err:
        raise ConfigError(f"clock: {err}") from None
    league_id = raw.get("league_id")
    owner = raw.get("owner")
    cache_dir = resolve(raw["cache_dir"]) if raw.get("cache_dir") else Config.cache_dir
    state_file = resolve(raw["state_file"]) if raw.get("state_file") else Config.state_file
    return Config(rules, str(league_id) if league_id else None, str(owner) if owner else None,
                  inputs, cache_dir, state_file, notify, clock)


def load_config(path: str) -> Config:
    return parse_config(read_json(path, "config file"), os.path.dirname(os.path.abspath(path)))
