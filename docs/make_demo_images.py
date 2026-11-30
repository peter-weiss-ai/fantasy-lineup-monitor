"""Draw the demo images in docs/images/ from the monitor's own output on the synthetic league. Standard library only.

    python3 docs/make_demo_images.py           # rewrite the images
    python3 docs/make_demo_images.py --check   # exit 1 if any image is out of date

- lineup.svg:      the same report as a lineup card: one row per slot after the DO THIS moves, each forced swap
                   shown as the starter going out (with the fact behind it) and the player coming in, then the
                   WORTH A LOOK advice in a quieter box. It is drawn from the report's own records, built by the
                   package's functions, and the script stops if their text differs from the real command's output.
- report.svg:      an excerpt of `report --fixture fixtures/league`: the DO THIS section, the first piece of advice
                   and the lineup after the moves. A line ending in "…" continues in the full report, and the
                   waiver targets are left out.
- check-first.svg: the first `check` from the README, with a fresh state file: the alert, sent once.
- check-again.svg: the same `check` twice more, the second with -v: nothing new, so nothing is sent.

The checks run with a state file in a temporary folder; the cards show the README's --state path.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
SANS = "-apple-system, Segoe UI, Helvetica, Arial, sans-serif"
MONO = "SFMono-Regular, Menlo, Consolas, Liberation Mono, monospace"
TERM_BG, TERM_INK, TERM_DIM, RED, BLUE, AMBER, GREEN = ("#0d1117", "#e6edf3", "#8b949e", "#ff7b72", "#79c0ff",
                                                         "#d29922", "#3fb950")
COLS, CHAR, LH, GAP = 104, 7.83, 19, 10
REPORT = ["report", "--fixture", "fixtures/league"]
CHECK = ["check", "--fixture", "fixtures/league", "--state", ".lineup-monitor/demo-state.json"]


def run(args, state=None):
    """Run one command from the repository root and return its standard output as lines."""
    if state is not None:
        args = [state if a == CHECK[-1] else a for a in args]
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, "-m", "lineup_monitor", *args], cwd=str(ROOT), capture_output=True,
                       text=True, env=env, timeout=120)
    if p.returncode != 0 or p.stderr:
        raise SystemExit("{} failed ({}): {}".format(" ".join(args), p.returncode, p.stderr))
    return p.stdout.rstrip("\n").splitlines() if p.stdout.strip() else []


def prompt(args):
    return ("$ python3 -m lineup_monitor " + " ".join(args), GREEN)


def sections(lines):
    """The report split at blank lines, as {heading: [lines]}."""
    out, current = {}, None
    for line in lines:
        if not line:
            current = None
        elif current is None:
            current = line
            out[current] = []
        else:
            out[current].append(line)
    return out


def first_lines(items, limit=None):
    """The first line of each item, with " …" when the item goes on; at most `limit` items, the last ending in …"""
    starts = [i for i, line in enumerate(items) if not line.startswith("    ")]
    chosen = starts[:limit] if limit else starts
    out = []
    for k, i in enumerate(chosen):
        more = i + 1 < len(items) and items[i + 1].startswith("    ")
        last_cut = limit and k == len(chosen) - 1 and len(starts) > limit
        out.append(items[i] + (" …" if more or last_cut else ""))
    return out


def report_blocks():
    found = sections(run(REPORT))
    heads = {key.split(" (")[0]: key for key in found}
    do, look, lineup = heads["DO THIS"], heads["WORTH A LOOK"], heads["LINEUP AFTER THE DO THIS MOVES"]
    return [[prompt(REPORT)],
            [(do, RED)] + [(line, TERM_INK) for line in first_lines(found[do])],
            [(look, BLUE)] + [(line, TERM_INK) for line in first_lines(found[look], limit=1)],
            [(lineup, TERM_INK)] + [(line, TERM_INK) for line in found[lineup]]]


def check_blocks(first):
    with tempfile.TemporaryDirectory() as tmp:
        state = str(Path(tmp) / "state.json")
        sent = run(CHECK, state)
        quiet = run(CHECK, state)
        verbose = run(CHECK + ["-v"], state)
    if first:
        return [[prompt(CHECK)] + [(line, AMBER if i == 0 else TERM_INK) for i, line in enumerate(sent)]]
    if quiet:
        raise SystemExit("the second check printed something: " + " / ".join(quiet))
    return [[prompt(CHECK), prompt(CHECK + ["-v"])] + [(line, TERM_DIM) for line in verbose]]


def terminal_svg(blocks, label, title=""):
    """A dark terminal card. Blocks are separated by a small gap; a block whose first line is red or blue (a report
    section heading) gets a bar of that colour down its left edge."""
    for block in blocks:
        for text, _ in block:
            if len(text) > COLS:
                raise SystemExit("line too long for the card: " + text)
    top = 50
    width = int(22 + COLS * CHAR + 22)
    body, y = [], top
    for b, block in enumerate(blocks):
        if b:
            y += GAP
        if block[0][1] in (RED, BLUE):
            body.append('<rect x="10" y="{}" width="3" height="{}" rx="1.5" fill="{}"/>'.format(
                y - 14, LH * (len(block) - 1) + 19, block[0][1]))
        for k, (text, fill) in enumerate(block):
            weight = ' font-weight="700"' if k == 0 and b and fill in (RED, BLUE, TERM_INK) else ""
            body.append('<text x="22" y="{}" fill="{}"{} xml:space="preserve">{}</text>'.format(
                y, fill, weight, escape(text)))
            y += LH
    height = y - LH + 22
    head = ['<rect width="100%" height="100%" rx="10" fill="{}"/>'.format(TERM_BG)]
    for k, c in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        head.append('<circle cx="{}" cy="20" r="6" fill="{}"/>'.format(22 + 20 * k, c))
    if title:
        head.append('<text x="{}" y="24" fill="{}" font-family="{}" font-size="12" text-anchor="end">{}</text>'
                    .format(width - 22, TERM_DIM, SANS, escape(title)))
    return svg(width, height, head + body, label)


def svg(width, height, body, label, family=MONO):
    return "\n".join(['<svg xmlns="http://www.w3.org/2000/svg" width="{0}" height="{1}" viewBox="0 0 {0} {1}" '
                      'font-family="{2}" font-size="13" role="img" aria-label="{3}">'.format(
                          width, height, family, escape(label, {'"': "&quot;"}))]
                     + body + ["</svg>"]) + "\n"


# ---- the lineup card ------------------------------------------------------------------------------------

APP_SANS = "system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif"
FAINT, SOFT, RULE, MOVE_BG, BOX_EDGE = "#6e7681", "#adbac7", "#21262d", "#161b22", "#30363d"
SLOT_COLOURS = {"QB": RED, "RB": "#56d364", "WR": BLUE, "TE": "#ffa657", "K": "#d2a8ff", "DEF": "#e3b341"}
TAGS = {"bye": "BYE", "out": "OUT", "no_team": "NO TEAM", "empty": "EMPTY"}
CARD_W, EDGE, PILL_X, PILL_W, NAME_X, IN_INDENT = 920, 24, 40, 52, 112, 54
POINTS_X = CARD_W - 44
ROW_H, MOVE_H, ROWS_TOP = 44, 68, 112


def report_records():
    """The report's own records for the fixture league, built in-process by the package's functions.

    Their text rendering must equal the real `report --fixture fixtures/league` output line for line, so the
    card cannot drift from what the command prints.
    """
    sys.dont_write_bytecode = True
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from lineup_monitor.__main__ import build_parser, setup
    from lineup_monitor.alerts import build_report, render_text, when

    config, snap, now = setup(build_parser().parse_args(["report", "--fixture", str(ROOT / "fixtures" / "league")]))
    report, tz = build_report(snap, now, config.rules), config.rules.timezone
    if render_text(report, snap.players, tz).rstrip("\n").splitlines() != run(REPORT):
        raise SystemExit("the records behind lineup.svg differ from `{}`".format(" ".join(REPORT)))
    return report, snap.players, lambda moment: when(moment, tz)


def text_width(text, size, bold=False):
    """A generous width for system sans-serif text, so whatever is placed after it never overlaps it."""
    return len(text) * size * (0.62 if bold else 0.56)


def chip(x, cy, text, colour, width=None, size=12):
    """A rounded tag: tinted fill, text in the same colour."""
    w = width or round(text_width(text, size, bold=True) + 14)
    h = 22 if width else 20
    return ['<rect x="{}" y="{}" width="{}" height="{}" rx="{}" fill="{}" fill-opacity="0.16"/>'.format(
                x, cy - h // 2, w, h, h // 2, colour),
            '<text x="{}" y="{}" fill="{}" font-size="{}" font-weight="700" text-anchor="middle">{}</text>'.format(
                x + w / 2, cy + 4, colour, size, escape(text))]


def player_text(x, y, player, ink, meta_ink, struck=False):
    """The player's name, then his position and team in small type."""
    name = escape(player.name)
    if struck:
        name = '<tspan text-decoration="line-through">{}</tspan>'.format(name)
    return ('<text x="{}" y="{}" fill="{}" font-size="15" font-weight="600">{}<tspan dx="8" fill="{}" '
            'font-size="12" font-weight="400">{} · {}</tspan></text>'.format(
                x, y, ink, name, meta_ink, escape(player.position), escape(player.team or "FA")))


def player_width(player):
    return text_width(player.name, 15, bold=True) + 8 + text_width("{} · {}".format(player.position,
                                                                                 player.team or "FA"), 12)


def advice_text(d, players, estimates, when):
    """One short line per WORTH A LOOK item, from the decision's own fields."""
    def points(pid):
        return "{:.1f}".format(estimates[pid].value)

    if d.kind == "upgrade":
        return "Consider {} over {}: {} vs {} expected.".format(
            players[d.player_in].name, players[d.player_out].name, points(d.player_in), points(d.player_out))
    text = "{} is {}, about {:.0%} to play.".format(players[d.player_out].name, d.facts["status"],
                                                    d.facts["play_probability"])
    if not d.player_in:
        return text + " Nobody on the bench can replace him."
    text += " Fallback: {} ({}).".format(players[d.player_in].name, points(d.player_in))
    if "decide_by" in d.facts:
        text += " Decide by {}.".format(when(d.facts["decide_by"]))
    return text


def lineup_svg():
    """An app-style card of the lineup after the DO THIS moves, with the advice kept apart below it."""
    report, players, when = report_records()
    certain = [d for d in report.decisions if d.certain]
    for d in certain:
        if d.kind not in ("start", "add") or d.facts.get("moves") or d.facts.get("vacated"):
            raise SystemExit("lineup.svg cannot draw a '{}' decision or a reshuffle: {}".format(d.kind, d.key))
    moves = {d.player_in: d for d in certain}
    advice = [d for d in report.decisions if d.kind in ("game_time", "upgrade")]
    estimates = report.estimates

    # The tag column starts after the widest name in any row, so a longer name moves it instead of overlapping.
    widths = []
    for _, pid in report.lineup:
        if pid in moves:
            widths.append(IN_INDENT + player_width(players[pid]))
            if moves[pid].player_out:
                widths.append(player_width(players[moves[pid].player_out]))
        elif pid:
            widths.append(player_width(players[pid]))
    tag_x = round(NAME_X + max(widths) + 20)
    if tag_x + text_width("after the claim", 12, bold=True) + 14 > POINTS_X - 60:
        raise SystemExit("a name is too long for the lineup card")

    count = len(certain)
    body = ['<rect width="100%" height="100%" rx="16" fill="{}"/>'.format(TERM_BG),
            '<text x="{}" y="48" fill="{}" font-size="20" font-weight="700">Week {} lineup</text>'.format(
                PILL_X, TERM_INK, report.week),
            '<text x="{}" y="72" fill="{}" font-size="14">{} the facts force; advice kept separate</text>'.format(
                PILL_X, TERM_DIM, "No moves" if not count else "{} move{}".format(count, "s" if count > 1 else "")),
            '<text x="{}" y="46" fill="{}" font-size="13" text-anchor="end">lineup-monitor report, synthetic '
            'league</text>'.format(CARD_W - 40, TERM_DIM),
            '<text x="{}" y="70" fill="{}" font-size="13" text-anchor="end">{}</text>'.format(
                CARD_W - 40, FAINT, escape(when(report.now))),
            '<text x="{}" y="102" fill="{}" font-size="12" text-anchor="end">expected</text>'.format(
                POINTS_X, FAINT)]

    y, previous_moved = ROWS_TOP, True
    for slot, pid in report.lineup:
        player, d = players.get(pid or ""), moves.get(pid)
        height = MOVE_H if d else ROW_H
        if d:
            body.append('<rect x="{}" y="{}" width="{}" height="{}" rx="10" fill="{}"/>'.format(
                EDGE, y + 3, CARD_W - 2 * EDGE, height - 6, MOVE_BG))
        elif not previous_moved:
            body.append('<line x1="{0}" y1="{1}" x2="{2}" y2="{1}" stroke="{3}"/>'.format(
                EDGE + 8, y, CARD_W - EDGE - 8, RULE))
        body += chip(PILL_X, y + height // 2, slot, SLOT_COLOURS.get(slot, TERM_DIM), width=PILL_W)
        if d:
            top, low = y + 28, y + 52
            gone = players.get(d.player_out or "")
            if gone:
                body.append(player_text(NAME_X, top, gone, FAINT, FAINT, struck=True))
            else:
                body.append('<text x="{}" y="{}" fill="{}" font-size="15" font-style="italic">empty slot</text>'
                            .format(NAME_X, top, FAINT))
            body += chip(tag_x, top - 5, TAGS[d.reason], TERM_DIM if d.reason == "empty" else RED)
            body.append('<path d="M{0} {1}V{2}H{3}" fill="none" stroke="{4}" stroke-width="1.6" '
                        'stroke-linecap="round"/><path d="M{3} {5}L{6} {2}L{3} {7}Z" fill="{4}"/>'.format(
                            NAME_X + 4, top + 6, low - 5, NAME_X + 13, GREEN, low - 9, NAME_X + 18, low - 1))
            body.append('<text x="{}" y="{}" fill="{}" font-size="12" font-weight="700">{}</text>'.format(
                NAME_X + 22, low, GREEN, "add" if d.kind == "add" else "in"))
            body.append(player_text(NAME_X + IN_INDENT, low, player, TERM_INK, TERM_DIM))
            if pid in report.pending:
                body += chip(tag_x, low - 5, "after the claim", AMBER)
            baseline = low
        else:
            baseline = y + 27
            if player is None:
                body.append('<text x="{}" y="{}" fill="{}" font-size="15" font-style="italic">empty</text>'.format(
                    NAME_X, baseline, FAINT))
            else:
                body.append(player_text(NAME_X, baseline, player, TERM_INK, TERM_DIM))
                status = player.injury_status or ""
                if pid in estimates and 0 < estimates[pid].play_probability < 1:
                    body += chip(tag_x, baseline - 5, status[:1].upper(), AMBER)
                elif player.team in report.locked:
                    body += chip(tag_x, baseline - 5, "locked", TERM_DIM)
        if pid in estimates:
            body.append('<text x="{}" y="{}" fill="{}" font-size="15" font-weight="600" text-anchor="end">'
                        '{:.1f}</text>'.format(POINTS_X, baseline, TERM_INK, estimates[pid].value))
        y += height
        previous_moved = bool(d)

    # WORTH A LOOK: advice, so a quieter dashed box with smaller, dimmer type.
    top = y + 16
    lines = [(d.slot or "", advice_text(d, players, estimates, when)) for d in advice] or [("", "Nothing.")]
    box_h = 50 + 24 * (len(lines) - 1) + 18
    body.append('<rect x="{}" y="{}" width="{}" height="{}" rx="10" fill="none" stroke="{}" '
                'stroke-dasharray="5 4"/>'.format(EDGE + 0.5, top + 0.5, CARD_W - 2 * EDGE - 1, box_h, BOX_EDGE))
    body.append('<text x="{}" y="{}" fill="{}" font-size="12" font-weight="700" letter-spacing="0.06em">WORTH A '
                'LOOK<tspan dx="8" fill="{}" font-weight="400" letter-spacing="0">advice, not certain</tspan>'
                '</text>'.format(PILL_X, top + 26, BLUE, FAINT))
    for k, (slot, text) in enumerate(lines):
        if PILL_X + 40 + text_width(text, 13) > CARD_W - EDGE - 12:
            raise SystemExit("advice line too long for the lineup card: " + text)
        line_y = top + 50 + 24 * k
        body.append('<text x="{}" y="{}" fill="{}" font-size="12" font-weight="700">{}</text>'.format(
            PILL_X, line_y, TERM_DIM, escape(slot)))
        body.append('<text x="{}" y="{}" fill="{}" font-size="13">{}</text>'.format(
            PILL_X + 40, line_y, SOFT, escape(text)))

    swaps = []
    for d in certain:
        gone = players[d.player_out].name if d.player_out else None
        swaps.append("{} {} {}".format(d.slot, players[d.player_in].name,
                                       "into the empty slot" if gone is None else "in for {} ({})".format(
                                           gone, TAGS[d.reason].lower())))
    label = ("Week {} lineup card from the report on the synthetic league. Moves the facts force: {}. Worth a "
             "look, as advice: {}".format(report.week, "; ".join(swaps), " ".join(t for _, t in lines)))
    return svg(CARD_W, top + box_h + 24, body, label, family=APP_SANS)


IMAGES = {
    "lineup.svg": lineup_svg,
    "report.svg": lambda: terminal_svg(
        report_blocks(), "Excerpt of the report on the synthetic league: four DO THIS moves forced by facts, the "
        "first WORTH A LOOK item, and the lineup after the moves", "excerpt of the real output"),
    "check-first.svg": lambda: terminal_svg(
        check_blocks(first=True), "The first check sends the four DO THIS actions once"),
    "check-again.svg": lambda: terminal_svg(
        check_blocks(first=False), "Checking again prints nothing; with -v it says there is nothing new"),
}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if any image is out of date")
    a = ap.parse_args(argv)
    stale = []
    for name, make in IMAGES.items():
        text, path = make(), OUT / name
        if a.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            OUT.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print("wrote", path.relative_to(ROOT))
    if stale:
        print("out of date: " + ", ".join(stale) + " (run python3 docs/make_demo_images.py)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
