"""Draw the demo images in docs/images/ from the monitor's own output on the synthetic league. Standard library only.

    python3 docs/make_demo_images.py           # rewrite the images
    python3 docs/make_demo_images.py --check   # exit 1 if any image is out of date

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


def svg(width, height, body, label):
    return "\n".join(['<svg xmlns="http://www.w3.org/2000/svg" width="{0}" height="{1}" viewBox="0 0 {0} {1}" '
                      'font-family="{2}" font-size="13" role="img" aria-label="{3}">'.format(
                          width, height, MONO, escape(label, {'"': "&quot;"}))]
                     + body + ["</svg>"]) + "\n"


IMAGES = {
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
