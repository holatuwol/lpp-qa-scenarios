#!/usr/bin/env python3
"""Summarize the scenarios the scripts test, from their header comments.

Usage:
    summarize.py [--root qa/journeys] [KEY ...]
    summarize.py --existing qa/journeys/<KEY>     what a --more run builds on; writes nothing

run.py (after every run) and hindsight.py (after freeze and reveal) call refresh(),
so the summaries follow every run without anyone remembering to rerun this.

For each ticket folder under --root (or only the given keys), reads the header
block of every reproduce.*, related-* and regression-* script (the fields the
templates in assets/ define), and the latest result of each script: the newest
labelled run (runs/<label>/<script>.json) or unlabelled run (<script>.out.txt).

Writes:
  <root>/<KEY>/SCENARIOS.md  what each script tests, in plain words: scenario,
                             hypothesis, setup, steps, expected and broken
                             behavior, how it is decided, channels, parts, result
                             (only the KEYs given, or every ticket without KEYs)
  <root>/SCENARIOS.md        one table across all tickets, always rebuilt from every
                             ticket folder, with the run each result comes from

Prints a HEADER line for each script whose header is incomplete (a missing
field, or a {{placeholder}} left in) and exits 1 when there is one, so they can
be fixed. With a PREDICTIONS.json (scored mode), SCENARIOS.md shows each script's
frozen batch, or "hindsight" for one written after the reveal.

--existing prints, for one ticket folder:
  NEXT<TAB>related|regression<TAB>NN          the next free number per kind
  FROZEN<TAB>no | batches N<TAB>revealed yes|no
  SCRIPT<TAB>name<TAB>kind<TAB>batch<TAB>hypothesis (or scenario)
Standard library only.
"""

import argparse
import glob
import json
import os
import re
import sys

RUNNABLE = (".groovy", ".py", ".mjs")
PREFIXES = ("reproduce.", "related-", "regression-")
FIELDS = ["Ticket", "Scenario", "Kind", "Hypothesis", "Channels", "Setup", "Source", "Version",
          "Expected (fixed)", "Actual (bug)", "Decided by"]
REQUIRED = ["Scenario", "Setup", "Expected (fixed)", "Actual (bug)", "Decided by"]
FIELD_RE = re.compile(r"^(" + "|".join(re.escape(f) for f in FIELDS) + r"):\s*(.*)$")


def header_lines(text):
    text = text.lstrip("\ufeff")
    m = re.match(r'\s*(?:"""(.*?)"""|/\*\*?(.*?)\*/)', text, re.S)
    if not m:
        return []
    block = m.group(1) if m.group(1) is not None else m.group(2)
    lines = []
    for line in block.split("\n"):
        line = re.sub(r"^\s*\* ?", "", line) if m.group(2) is not None else line
        lines.append(line.rstrip())
    return lines


def parse_header(text):
    fields, steps = {}, []
    current, in_steps = None, False
    for line in header_lines(text):
        m = FIELD_RE.match(line)
        if m:
            current, in_steps = m.group(1), False
            fields[current] = m.group(2).strip()
            continue
        if re.match(r"^(Ticket )?[Ss]teps\b", line):
            current, in_steps = None, True
            continue
        if not line.strip():
            current = None
            if in_steps and steps:
                in_steps = False
            continue
        if in_steps:
            if line.strip() != "...":
                steps.append(line.strip())
        elif current and line.startswith((" ", "\t")):
            fields[current] += " " + line.strip()
    return fields, steps


def natural(name):
    """related-9 before related-10 before related-100."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def frozen_batches(folder):
    """{script: batch number} from PREDICTIONS.json, and whether it was revealed; None without a freeze."""
    path = os.path.join(folder, "PREDICTIONS.json")
    if not os.path.isfile(path):
        return None, False
    with open(path, encoding="utf-8") as f:
        record = json.load(f)
    return {n: p.get("batch", 1) for n, p in record.get("scripts", {}).items()}, bool(record.get("revealed_at"))


def existing(folder):
    """Print what a --more run builds on: the next free number per kind, and every script's hypothesis."""
    names = sorted((n for n in os.listdir(folder)
                    if n.endswith(RUNNABLE) and n.startswith(PREFIXES) and ".part." not in n), key=natural)
    batches, revealed = frozen_batches(folder)
    highest = {"related": 0, "regression": 0}
    for n in names:
        m = re.match(r"(related|regression)-(\d+)-", n)
        if m:
            highest[m.group(1)] = max(highest[m.group(1)], int(m.group(2)))
    for kind, n in highest.items():
        print(f"NEXT\t{kind}\t{n + 1:02d}")
    if batches is None:
        print("FROZEN\tno")
    else:
        print(f"FROZEN\tbatches {max(batches.values(), default=0)}\trevealed {'yes' if revealed else 'no'}")
    for n in names:
        fields, _ = parse_header(open(os.path.join(folder, n), encoding="utf-8", errors="replace").read())
        batch = "-" if batches is None else (f"batch {batches[n]}" if n in batches else "not frozen")
        text = fields.get("Hypothesis") or fields.get("Scenario") or ""
        print(f"SCRIPT\t{n}\t{kind_of(n, fields)}\t{batch}\t{text}")


def kind_of(name, fields):
    kind = fields.get("Kind", "").split()[0].strip("|") if fields.get("Kind") else ""
    if kind in ("reproduce", "related", "regression"):
        return kind
    return name.split(".")[0].split("-")[0]


def latest_result(folder, name):
    candidates = []
    for path in glob.glob(os.path.join(folder, "runs", "*", name + ".json")):
        try:
            data = json.load(open(path, encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        verdicts = sorted({r["verdict"] for r in data.get("runs", [])})
        verdict = verdicts[0] if len(verdicts) == 1 else "FLAKY (" + "/".join(verdicts) + ")"
        reason = (data.get("runs") or [{}])[-1].get("reason", "")
        outs = sorted(glob.glob(os.path.join(os.path.dirname(path), name + "*.out.txt")), key=os.path.getmtime)
        candidates.append((os.path.getmtime(path), verdict, reason, f"label `{data.get('label')}`",
                           outs[-1] if outs else None))
    out = os.path.join(folder, name + ".out.txt")
    if os.path.isfile(out):
        text = open(out, encoding="utf-8", errors="replace").read()
        m = re.findall(r"^@@RESULT\s+(\S+)\s*(.*)$", text, re.M)
        if m:
            candidates.append((os.path.getmtime(out), m[-1][0], m[-1][1], "unlabelled run", out))
    if not candidates:
        return "NOT_RUN", "", "", []
    _, verdict, reason, where, out_file = max(candidates, key=lambda c: c[0])
    looks = []
    if out_file and os.path.isfile(out_file):
        text = open(out_file, encoding="utf-8", errors="replace").read()
        for line in re.findall(r"^@@LOOK\s+(.*)$", text, re.M):
            looks.append([part.strip() for part in line.split(" :: ")])
    return verdict, reason, where, looks


def parts_of(folder, text):
    names = set(re.findall(r'["\']([\w.-]+\.part\.(?:groovy|mjs))["\']', text))
    return sorted(n for n in names if os.path.isfile(os.path.join(folder, n)))


EMOJI = {
    "NOT_REPRODUCED": "✅",
    "REPRODUCED": "❌",
    "MANUAL_CHECK": "👀",
    "ERROR": "⚠️",
    "MISSING": "⚠️",
    "NOT_RUN": "⏳",
}

LEGEND = ("✅ works as expected · ❌ bug observed (for regression scripts: the behavior broke) · "
          "🎲 flaky · 👀 needs a manual check · ⚠️ script error or unknown result · ⏳ not run")


def emoji(verdict):
    if verdict.startswith("FLAKY"):
        return "🎲"
    return EMOJI.get(verdict, "⚠️")


def cell(text):
    return (text or "").replace("|", "\\|").replace("\n", " ")


def run_name(where):
    """`label `x`` -> x; the root table names the run each result comes from."""
    m = re.match(r"label `(.*)`$", where or "")
    return m.group(1) if m else (where or "not run")


def summarize_ticket(folder, write=True):
    key = os.path.basename(folder.rstrip("/"))
    title = key
    ticket_md = os.path.join(folder, "ticket.md")
    if os.path.isfile(ticket_md):
        first = open(ticket_md, encoding="utf-8").readline().strip()
        title = first.lstrip("# ") or key
    scripts = sorted(
        n for n in os.listdir(folder)
        if n.endswith(RUNNABLE) and n.startswith(PREFIXES) and ".part." not in n
    )
    order = {"reproduce": 0, "related": 1, "regression": 2}
    batches, revealed = frozen_batches(folder)
    rows, problems = [], []
    for name in scripts:
        text = open(os.path.join(folder, name), encoding="utf-8", errors="replace").read()
        fields, steps = parse_header(text)
        kind = kind_of(name, fields)
        missing = [f for f in REQUIRED if not fields.get(f)]
        if kind != "reproduce" and not fields.get("Hypothesis"):
            missing.append("Hypothesis")
        if not steps:
            missing.append("Steps")
        if missing:
            problems.append(f"HEADER\t{folder}/{name}\tmissing: {', '.join(missing)}")
        if "{{" in "\n".join(header_lines(text)):
            problems.append(f"HEADER\t{folder}/{name}\ttemplate placeholders left in the header")
        verdict, reason, where, looks = latest_result(folder, name)
        batch = "" if batches is None else (f"batch {batches[name]}" if name in batches
                                            else "hindsight" if revealed else "not frozen")
        rows.append({"name": name, "kind": kind, "batch": batch, "fields": fields, "steps": steps,
                     "parts": parts_of(folder, text), "verdict": verdict, "reason": reason, "where": where,
                     "looks": looks})
    rows.sort(key=lambda r: (order.get(r["kind"], 3), natural(r["name"])))

    md = [f"# Scenarios: {title}", "",
          "Generated by summarize.py from the script headers; edit the headers, not this file.", "", LEGEND, ""]
    if batches is not None:
        md += ["Batch: the frozen prediction batch a script belongs to (PREDICTIONS.json). "
               "**hindsight** scripts were written after the reveal and are not predictions.", ""]
    md += ["| Script | Kind | Scenario | Channels | Result |" + (" Batch |" if batches is not None else ""),
           "|---|---|---|---|---|" + ("---|" if batches is not None else "")]
    for r in rows:
        md.append(f"| [{r['name']}]({r['name']}) | {r['kind']} | {cell(r['fields'].get('Scenario'))} | "
                  f"{cell(r['fields'].get('Channels'))} | {emoji(r['verdict'])} |"
                  + (f" {r['batch']} |" if batches is not None else ""))
    for r in rows:
        f = r["fields"]
        md += ["", f"## {r['name']}", ""]
        md.append(f"**Scenario.** {f.get('Scenario', '(missing)')}")
        if r["kind"] != "reproduce" or (f.get("Hypothesis") and f["Hypothesis"].lower() != "reported scenario"):
            md += ["", f"**Hypothesis.** {f.get('Hypothesis', '(missing)')}"]
        md += ["", f"**Setup.** {f.get('Setup', '(missing)')}", "", "**Steps.**", ""]
        md += [f"- {s}" for s in r["steps"]] or ["- (missing)"]
        md += ["",
               f"- **Expected:** {f.get('Expected (fixed)', '(missing)')}",
               f"- **Broken:** {f.get('Actual (bug)', '(missing)')}",
               f"- **Decided by:** {f.get('Decided by', '(missing)')}",
               f"- **Channels:** {f.get('Channels', '(not stated)')}"
               + (f"; parts: {', '.join(r['parts'])}" if r["parts"] else "")]
        result = emoji(r["verdict"]) + (f" ({r['where']})" if r["where"] else "") + (f": {r['reason']}" if r["reason"] else "")
        md.append(f"- **Latest result:** {result}")
        if r["verdict"] == "MANUAL_CHECK":
            md += ["", "**Check by eye** (the script already did every step; only look):", ""]
            for look in r["looks"] or [["(the script printed no @@LOOK line)"]]:
                look = look + [""] * (4 - len(look))
                where_to = f"[screenshot]({os.path.relpath(look[3], folder)}) or {look[0]}" if look[3] else look[0]
                md.append(f"- {where_to}: correct if {look[1] or '?'}; broken if {look[2] or '?'}")
    if write:
        with open(os.path.join(folder, "SCENARIOS.md"), "w", encoding="utf-8") as out:
            out.write("\n".join(md).rstrip() + "\n")
    return key, title, rows, problems


def ticket_folders(root):
    return sorted(
        os.path.join(root, d) for d in os.listdir(root)
        if os.path.isdir(os.path.join(root, d))
        and any(n.startswith(PREFIXES) and n.endswith(RUNNABLE) for n in os.listdir(os.path.join(root, d)))
    )


def refresh(root, keys=None, quiet=False):
    """Rewrite the SCENARIOS.md of the given tickets (every ticket when keys is empty),
    then the root SCENARIOS.md from every ticket. Returns the HEADER problems."""
    wanted = {k.upper() for k in keys or []}
    index = ["# Scenarios Under Test", "",
             "Generated by summarize.py; one row per script. Details in each ticket's SCENARIOS.md. "
             "Run: the labelled run (portal version and hotfix) the result comes from.", "", LEGEND, "",
             "| Ticket | Script | Kind | Scenario | Result | Run |", "|---|---|---|---|---|---|"]
    problems, count, runs = [], 0, set()
    for folder in ticket_folders(root):
        key = os.path.basename(folder)
        write = not wanted or key.upper() in wanted
        key, title, rows, found = summarize_ticket(folder, write=write)
        if write:
            problems += found
            if not quiet:
                print(f"WROTE\t{folder}/SCENARIOS.md\t{len(rows)} scripts")
        for r in rows:
            count += 1
            runs.add(run_name(r["where"]))
            index.append(f"| [{key}]({key}/SCENARIOS.md) | {r['name']} | {r['kind']} | "
                         f"{cell(r['fields'].get('Scenario'))} | {emoji(r['verdict'])} | {cell(run_name(r['where']))} |")
    if len(runs) > 1:
        index[2] += f" The results come from {len(runs)} different runs: compare like with like."
    with open(os.path.join(root, "SCENARIOS.md"), "w", encoding="utf-8") as out:
        out.write("\n".join(index).rstrip() + "\n")
    if not quiet:
        print(f"WROTE\t{root}/SCENARIOS.md\t{count} scripts")
    return problems


def refresh_after(folders):
    """For run.py and hindsight.py: refresh the summaries of the ticket folders just
    touched, when they are journeys (their parent holds ENV.json or README.md, so
    validation attempts and other evidence folders are left alone). Never raises."""
    by_root = {}
    for folder in folders:
        folder = os.path.abspath(folder)
        root = os.path.dirname(folder)
        if any(os.path.isfile(os.path.join(root, n)) for n in ("ENV.json", "README.md")):
            by_root.setdefault(root, set()).add(os.path.basename(folder))
    for root, keys in by_root.items():
        try:
            problems = refresh(root, sorted(keys), quiet=True)
            print(f"@@SUMMARIZED {os.path.join(root, 'SCENARIOS.md')}"
                  + (f" ({len(problems)} header problem(s): run summarize.py to list them)" if problems else ""))
        except Exception as e:  # noqa: BLE001  a summary must never fail a run
            print(f"@@SUMMARIZE_FAILED {root}: {e}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="qa/journeys")
    parser.add_argument("--existing", metavar="DIR", help="list a ticket folder's scripts for --more, and exit")
    parser.add_argument("keys", nargs="*")
    args = parser.parse_args()
    if args.existing:
        if not os.path.isdir(args.existing):
            sys.exit(f"No {args.existing} folder")
        existing(args.existing)
        return 0
    if not os.path.isdir(args.root):
        sys.exit(f"No {args.root} folder")

    problems = refresh(args.root, args.keys)
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
