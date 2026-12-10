#!/usr/bin/env python3
"""Decide from recorded runs whether an earlier ticket's scripts missed a later LPP.

Usage:
    missed.py decide [--journeys qa/journeys] [--out FILE.md] ORIGINAL LATER
                     (each a ticket key under --journeys, or a folder path: a validation
                     attempt folder can stand in for ORIGINAL, to judge its scripts)
    missed.py pending [--journeys qa/journeys] [--scenarios qa/scenarios]

decide  The later ticket's own reproduce.* is the judge. For every label (runs/<label>/)
        under which both LATER's reproduce.* and ORIGINAL's scripts ran on the same portal:
          - LATER's reproduce REPRODUCED: the bug was present while ORIGINAL's scripts ran;
          - NOT_REPRODUCED: it was absent there (a contrast label).
        An ORIGINAL script caught it when it failed (REPRODUCED) under a label where the
        bug was present and passed (NOT_REPRODUCED) under a contrast label: it tracks the
        bug. A script that fails under both does not track it.
        Decisions:
          CAUGHT       some ORIGINAL script tracks the bug (named, with whether it was a
                       frozen prediction or only coverage written with hindsight);
          MISSED       the bug was present and no ORIGINAL script tracks it: none failed
                       there, or each one that failed also fails under a contrast label;
          UNDECIDED    the runs cannot tell yet; the reason says what to run: ORIGINAL's
                       scripts under a label where the bug was reproduced, a contrast
                       label, or --repeat for flaky verdicts;
          UNCONFIRMED  LATER's reproduce never reproduced the bug under any label, so
                       there is nothing to have missed yet (or the script is wrong).
        Prints a Markdown table, writes it to --out, and ends with
        @@MISSED_DECISION <decision> <detail>.
pending Lists the rows of <scenarios>/MISSED.tsv whose post-mortem is not done yet
        (no <journeys>/<from>/missed/<missed>/MISS.md):
        PENDING<TAB>missed<TAB>from<TAB>scripts yes|no
Exit codes: 0 done, 2 bad input.
Standard library only.
"""

import argparse
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from compare import GOOD, BAD, load, summary  # noqa: E402
from summarize import frozen_batches  # noqa: E402

RUNNABLE = (".groovy", ".py", ".mjs")


def labels_of(folder):
    base = os.path.join(folder, "runs")
    return sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))) if os.path.isdir(base) else []


def report_mode(folder):
    path = os.path.join(folder, "REPORT.md")
    if not os.path.isfile(path):
        return ""
    m = re.search(r"^mode:\s*(\S+)", open(path, encoding="utf-8").read(), re.M)
    return m.group(1) if m else ""


def kind_of_script(folder, name):
    """Whether a script of the folder counts as a prediction, and why."""
    batches, revealed = frozen_batches(folder)
    if batches is not None:
        if name in batches:
            return f"prediction (frozen batch {batches[name]})"
        return "coverage only (written after the reveal)" if revealed else "coverage only (not frozen)"
    mode = report_mode(folder)
    if mode == "blind":
        return "prediction (blind mode, not frozen)"
    return f"coverage only ({mode or 'unknown'} mode)"


def fix_status(env):
    keys = (env or {}).get("fix_keys") or {}
    return ", ".join(f"{k} {v}" for k, v in keys.items()) or "unknown"


def resolve(journeys, name):
    """A ticket key under journeys, or a folder given by path."""
    if os.sep in name and os.path.isdir(name):
        return os.path.normpath(name), os.path.basename(os.path.normpath(name))
    return os.path.join(journeys, name), name


def decide(journeys, original, later):
    (o_dir, original), (l_dir, later) = resolve(journeys, original), resolve(journeys, later)
    if not os.path.isdir(o_dir) or not os.path.isdir(l_dir):
        raise SystemExit(f"missing {o_dir} or {l_dir}")
    rows, present, absent, noisy, later_only_present = [], [], [], [], []
    per_label = {}
    for label in sorted(set(labels_of(o_dir)) | set(labels_of(l_dir))):
        o_env, o_scripts = load(o_dir, label)
        l_env, l_scripts = load(l_dir, label)
        repro = next((s for s in l_scripts if s.startswith("reproduce.")), None)
        r = summary(l_scripts[repro]) if repro else "NOT_RUN"
        o_verdicts = {s: summary(runs) for s, runs in o_scripts.items()}
        failing = sorted(s for s, v in o_verdicts.items() if v == BAD)
        flaky = sorted(s for s, v in o_verdicts.items() if v not in (GOOD, BAD))
        together = bool(o_scripts) and r != "NOT_RUN"
        per_label[label] = (r, o_verdicts)
        rows.append(f"| `{label}` | {r} | {len(o_scripts) or '—'} | {', '.join(failing) or '—'} | "
                    f"{fix_status(o_env)} | {fix_status(l_env)} |")
        if r == BAD and not o_scripts:
            later_only_present.append(label)
        if not together:
            continue
        if r == BAD:
            present.append((label, failing, flaky))
        elif r == GOOD:
            absent.append(label)
        else:
            noisy.append((label, r))

    caught = []
    for label, failing, _ in present:
        for s in failing:
            for c in absent:
                if per_label[c][1].get(s) == GOOD:
                    caught.append((s, label, c))
                    break

    flaky_at_present = sorted({s for _, _, fl in present for s in fl})
    if caught:
        names = sorted({s for s, _, _ in caught})
        detail = "; ".join(f"{s} ({kind_of_script(o_dir, s)}): fails under {l}, passes under {c}"
                           for s, l, c in caught)
        decision = ("CAUGHT", detail)
        if not any(kind_of_script(o_dir, s).startswith("prediction") for s in names):
            decision = ("CAUGHT", detail + ". Only coverage scripts caught it: as a prediction it was still missed")
    elif present:
        any_failing = any(f for _, f, _ in present)
        if flaky_at_present:
            decision = ("UNDECIDED", "flaky ORIGINAL scripts where the bug was present: "
                        + ", ".join(flaky_at_present) + "; rerun them with --repeat 3")
        elif not any_failing:
            decision = ("MISSED", "the bug was present under " + ", ".join(l for l, _, _ in present)
                        + " and every ORIGINAL script passed there")
        elif not absent:
            cands = sorted({s for _, f, _ in present for s in f})
            decision = ("UNDECIDED", "the bug was present and these ORIGINAL scripts failed with it: "
                        + ", ".join(cands) + ". To tell whether they track it, run both tickets on a portal "
                        "where LATER's reproduce does not reproduce (LATER's fix listed, or, for a "
                        "regression, ORIGINAL's fix not listed)")
        else:
            decision = ("MISSED", "the ORIGINAL scripts that failed where the bug was present also fail under "
                        + ", ".join(absent) + ", where it was absent: none tracks it")
    elif later_only_present:
        decision = ("UNDECIDED", "LATER's reproduce reproduced the bug under " + ", ".join(later_only_present)
                    + ", where ORIGINAL's scripts have not run: run them there with the same label")
    elif noisy:
        decision = ("UNDECIDED", "LATER's reproduce was not decisive under "
                    + ", ".join(f"{l} ({v})" for l, v in noisy) + ": rerun it with --repeat 3")
    else:
        decision = ("UNCONFIRMED", "LATER's reproduce has not reproduced the bug under any label: run it on a "
                    "portal whose hotfix lists ORIGINAL's fix but not LATER's, or fix the script")

    md = [f"# Was {later} missed by {original}'s scripts?", "",
          f"Judged by `{later}`'s own `reproduce.*`: under each label, did it reproduce the bug, and did any of "
          f"`{original}`'s scripts fail with it there and pass where it did not?", "",
          f"| Label | {later} reproduce | {original} scripts run | {original} scripts failing | "
          f"{original} fix in hotfix | {later} fix in hotfix |", "|---|---|---|---|---|---|"]
    md += rows or ["| — | — | — | — | — | — |"]
    md += ["", f"**{decision[0]}**: {decision[1]}.", ""]
    return decision, "\n".join(md)


def pending(journeys, scenarios):
    path = os.path.join(scenarios, "MISSED.tsv")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            later, original = (row.get("missed") or "").strip(), (row.get("from") or "").strip()
            if not later or not original:
                continue
            if os.path.isfile(os.path.join(journeys, original, "missed", later, "MISS.md")):
                continue
            folder = os.path.join(journeys, later)
            has = os.path.isdir(folder) and any(
                n.startswith(("reproduce.", "related-", "regression-")) and n.endswith(RUNNABLE)
                and ".part." not in n for n in os.listdir(folder))
            print(f"PENDING\t{later}\t{original}\tscripts {'yes' if has else 'no'}")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("decide")
    d.add_argument("--journeys", default="qa/journeys")
    d.add_argument("--out")
    d.add_argument("original")
    d.add_argument("later")
    p = sub.add_parser("pending")
    p.add_argument("--journeys", default="qa/journeys")
    p.add_argument("--scenarios", default="qa/scenarios")
    args = parser.parse_args()
    if args.command == "pending":
        pending(args.journeys, args.scenarios)
        return 0
    (decision, detail), md = decide(args.journeys, args.original, args.later)
    print(md)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(md)
    print(f"@@MISSED_DECISION {decision} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
