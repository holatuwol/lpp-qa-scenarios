#!/usr/bin/env python3
"""Freeze a ticket's blind predictions, then reveal what actually happened after the
cutoff, so the predictions can be scored against it.

Usage:
    hindsight.py freeze DIR --cutoff ISO --at SHA [--append]
    hindsight.py reveal DIR [--repo .] [--scenarios qa/scenarios] [--days 365] [--out DIR/HINDSIGHT.md]

freeze  writes DIR/PREDICTIONS.json: the cutoff, the revision the source was read at,
        a sha256 of every scenario script and part, and each script's Kind, Scenario and
        Hypothesis, as batch 1. From then on the scripts are the predictions. Refuses to
        overwrite an existing freeze (delete it by hand to start again, and say so in
        the report).
        When a rule in SKILL.md was learned from this ticket or its fix (a `- from:` line
        in references/lessons.md names the folder's key, or a key in its CUTOFF.json),
        it prints @@CONTAMINATED <entry> <keys> and records the entries as
        contaminated_by: such predictions were made with knowledge of later history.
        --append freezes the scripts written since (a --more run) as the next batch. It
        refuses once anything was revealed, when the cutoff or revision differ, and when
        a frozen script changed: those would not be blind predictions.
reveal  needs the freeze, and records in PREDICTIONS.json that the reveal happened, so no
        later batch can be frozen. It prints and writes:
        - scripts added, edited or removed since the freeze (these are not predictions);
        - what the blind extract left out of the ticket: links, later comments, later
          pull requests;
        - follow-up commits: commits after the cutoff that mention the fix keys but carry
          a new change (cherry-picks of the fix itself are left out), and commits within
          --days after the cutoff that touch the files the fix changed, grouped by the
          ticket keys in their subjects. Revert and regression wording is flagged.
        These are leads, not verdicts: read each one to decide whether it was a
        regression of the fix, then score it against the frozen predictions.
Exit codes: 0 done, 1 no freeze or bad input.
Standard library only.
"""

import argparse
import collections
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import extract_tickets  # noqa: E402
import summarize  # noqa: E402

FROZEN = "PREDICTIONS.json"
KEY_RE = re.compile(r"\b(?:LPD|LPS|LPP|LRQA|LRCI|LPSA|COMMERCE|LRAC)-\d+\b")
LESSONS = Path(__file__).resolve().parent.parent / "references" / "lessons.md"
ENTRY_RE = re.compile(r"^## (L-\d+):", re.M)
FROM_RE = re.compile(r"^- from:(.*)$", re.M)
FLAG_RE = re.compile(r"\b(revert|regression|broke|breaks|broken|follow[- ]?up|NPE|again)\b", re.I)


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def has_parent(repo, sha):
    """False for a root, and for the boundary of a shallow clone (source.py fetches with
    depth 2), whose diff would be the whole tree."""
    return len(git(repo, "rev-list", "--parents", "-n", "1", sha).split()) > 1


def patch_id(repo, sha):
    diff = git(repo, "show", "--format=", sha)
    out = subprocess.run(["git", "-C", repo, "patch-id", "--stable"], input=diff,
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.split()
    return out[0] if out else sha


def scripts_of(folder):
    names = []
    for path in sorted(glob.glob(os.path.join(folder, "*"))):
        name = os.path.basename(path)
        if not os.path.isfile(path) or not name.endswith(summarize.RUNNABLE):
            continue
        if name.startswith(summarize.PREFIXES) or ".part." in name:
            names.append(name)
    return names


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def describe(folder, name, batch):
    path = os.path.join(folder, name)
    fields, _ = summarize.parse_header(open(path, encoding="utf-8", errors="replace").read())
    return {
        "sha256": digest(path),
        "batch": batch,
        "kind": fields.get("Kind", ""),
        "scenario": fields.get("Scenario", ""),
        "hypothesis": fields.get("Hypothesis", ""),
    }


def contamination(folder):
    """Catalog entries whose `- from:` line names this ticket or one of its fix keys."""
    keys = {os.path.basename(os.path.abspath(folder))}
    cutoff = os.path.join(folder, "CUTOFF.json")
    if os.path.isfile(cutoff):
        keys |= set(KEY_RE.findall(open(cutoff, encoding="utf-8").read()))
    if not LESSONS.is_file():
        return []
    text = LESSONS.read_text(encoding="utf-8")
    text = text[text.find("<!-- Entries start"):] if "<!-- Entries start" in text else text
    found = []
    heads = list(ENTRY_RE.finditer(text))
    for i, head in enumerate(heads):
        body = text[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        line = FROM_RE.search(body)
        shared = sorted(keys & set(KEY_RE.findall(line.group(1)))) if line else []
        if shared:
            found.append({"entry": head.group(1), "keys": shared})
    return found


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def freeze(args):
    folder = args.dir
    target = os.path.join(folder, FROZEN)
    names = scripts_of(folder)
    if not names:
        print(f"no scenario scripts in {folder}", file=sys.stderr)
        return 1
    if os.path.exists(target) and not args.append:
        print(f"{target} exists: the predictions are already frozen (use --append for a --more batch)",
              file=sys.stderr)
        return 1
    if args.append:
        if not os.path.exists(target):
            print(f"no {target} to append to: freeze without --append first", file=sys.stderr)
            return 1
        record = json.load(open(target, encoding="utf-8"))
        problems = []
        if record.get("revealed_at"):
            problems.append(f"the later history was revealed at {record['revealed_at']}: "
                            "new scripts are hindsight, not predictions")
        if (record.get("cutoff"), record.get("at")) != (args.cutoff, args.at):
            problems.append(f"cutoff and revision differ from the freeze "
                            f"({record.get('cutoff')} at {record.get('at')})")
        for name, p in record["scripts"].items():
            if name not in names:
                problems.append(f"frozen script removed: {name}")
            elif digest(os.path.join(folder, name)) != p["sha256"]:
                problems.append(f"frozen script edited: {name}")
        if problems:
            print("cannot append:\n  " + "\n  ".join(problems), file=sys.stderr)
            return 1
        batch = max((b["batch"] for b in record.get("batches", [])), default=1) + 1
        new = [n for n in names if n not in record["scripts"]]
        if not new:
            print("no new scripts since the last freeze", file=sys.stderr)
            return 1
    else:
        record = {"key": os.path.basename(os.path.abspath(folder)), "frozen_at": now(),
                  "cutoff": args.cutoff, "at": args.at, "scripts": {}, "batches": []}
        batch, new = 1, names
    for name in new:
        record["scripts"][name] = describe(folder, name, batch)
    record.setdefault("batches", []).append({"batch": batch, "frozen_at": now(), "scripts": new})
    tainted = contamination(folder)
    if tainted:
        record["contaminated_by"] = tainted
        for t in tainted:
            print(f"@@CONTAMINATED {t['entry']} {','.join(t['keys'])}")
    with open(target, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
    kinds = collections.Counter(
        record["scripts"][n]["kind"].split()[0] if record["scripts"][n]["kind"] else "part" for n in new)
    print(f"@@FROZEN {target} batch={batch} " + " ".join(f"{k}={n}" for k, n in sorted(kinds.items())))
    return 0


def find_issue(scenarios, key):
    for path in sorted(glob.glob(os.path.join(scenarios, "*.json"))):
        try:
            for issue in extract_tickets.load_issues(Path(path)):
                if issue.get("key", "").upper() == key.upper():
                    return issue
        except (ValueError, UnicodeDecodeError):
            continue
    return None


def withheld_from_ticket(issue, cutoff):
    lines = []
    fields = issue.get("fields") or {}
    links = []
    for link in fields.get("issuelinks") or []:
        relation, other = extract_tickets.link_of(link)
        if relation.lower() not in extract_tickets.BLIND_LINKS:
            summary = (other.get("fields") or {}).get("summary", "")
            links.append(f"- {relation} **{other.get('key', '?')}** {summary}")
    lines += ["### Links", ""] + (links or ["(none)"]) + [""]
    if extract_tickets.after(fields.get("resolutiondate"), cutoff):
        lines += [f"Resolved after the cutoff: {fields.get('resolutiondate')} "
                  f"({(fields.get('resolution') or {}).get('name', '')})", ""]
    comments = []
    for c in (fields.get("comment") or {}).get("comments") or []:
        if not extract_tickets.after(c.get("created"), cutoff):
            continue
        author = (c.get("author") or {}).get("displayName", "")
        if "automation" in author.lower():
            continue
        body = c.get("body")
        text = (extract_tickets.html_to_md(body) if isinstance(body, str)
                else extract_tickets.adf_to_md(body)).strip()
        text = re.sub(r"\s+", " ", text)
        comments.append(f"- {c.get('created', '')} {author}: {text[:400]}{'…' if len(text) > 400 else ''}")
    lines += ["### Later Comments", ""] + (comments or ["(none)"]) + [""]
    return lines


def follow_ups(repo, record, fix, days):
    """Commits after the cutoff: new changes under the fix keys, and changes to the fix's files."""
    cutoff = record["cutoff"]
    until = (datetime.datetime.fromisoformat(cutoff.replace("Z", "+00:00"))
             + datetime.timedelta(days=days)).isoformat()
    fix_shas = [c["sha"] for c in fix.get("commits", [])]
    fix_patches = {patch_id(repo, s) for s in fix_shas}
    keys = sorted({k for c in fix.get("commits", []) for k in KEY_RE.findall(c.get("subject", ""))})
    paths = sorted({p for s in fix_shas for p in git(repo, "show", "--format=", "--name-only", s).split()})

    seen, rows = set(), []

    def add(sha, why):
        if not has_parent(repo, sha):
            return
        pid = patch_id(repo, sha)
        if pid in fix_patches or pid in seen:
            return
        seen.add(pid)
        subject = git(repo, "show", "-s", "--format=%cs\t%h\t%s", sha).strip()
        rows.append((subject, why))

    for key in keys:
        for sha in git(repo, "log", "--all", f"--since={cutoff}", "--format=%H",
                       f"--grep={key}\\b", "-E").split():
            add(sha, f"mentions {key}")
    if paths:
        for sha in git(repo, "log", "--all", f"--since={cutoff}", f"--until={until}", "--format=%H",
                       "--", *paths).split():
            add(sha, "touches a file the fix changed")

    groups = collections.OrderedDict()
    for subject, why in sorted(rows):
        date, short, text = (subject.split("\t", 2) + ["", ""])[:3]
        found = KEY_RE.findall(text) or ["(no key)"]
        groups.setdefault(found[0], []).append((date, short, text, why))
    return keys, paths, groups


def reveal(args):
    folder = args.dir
    frozen_path = os.path.join(folder, FROZEN)
    if not os.path.isfile(frozen_path):
        print(f"no {FROZEN} in {folder}: freeze the predictions before revealing anything", file=sys.stderr)
        return 1
    record = json.load(open(frozen_path, encoding="utf-8"))
    if not record.get("revealed_at"):
        record["revealed_at"] = now()
        with open(frozen_path, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
    cutoff = extract_tickets.parse_when(record["cutoff"])
    batches = record.get("batches") or [{"batch": 1, "frozen_at": record["frozen_at"]}]
    md = [f"# {record['key']}: Hindsight", "",
          f"Predictions frozen in {len(batches)} batch(es) ("
          + ", ".join(f"{b['batch']}: {b['frozen_at']}" for b in batches)
          + f"), revealed {record['revealed_at']}, blind to everything after {record['cutoff']} "
          f"(source read at `{(record.get('at') or '?')[:13]}`).", ""]

    md += ["## Changes Since the Freeze", ""]
    current = {n: digest(os.path.join(folder, n)) for n in scripts_of(folder)}
    changed = [f"- edited: `{n}`" for n, p in record["scripts"].items() if n in current and current[n] != p["sha256"]]
    changed += [f"- removed: `{n}`" for n in record["scripts"] if n not in current]
    changed += [f"- added: `{n}` (written with hindsight: not a prediction)" for n in current if n not in record["scripts"]]
    md += (changed or ["(none: every script is exactly as frozen)"]) + [""]

    md += ["## Withheld From the Ticket", ""]
    issue = find_issue(args.scenarios, record["key"])
    md += withheld_from_ticket(issue, cutoff) if issue else [f"(no {record['key']} in {args.scenarios})", ""]

    md += ["## Follow-up Commits", ""]
    fix_file = os.path.join(folder, "FIX.json")
    if not os.path.isfile(fix_file):
        md += ["(no FIX.json: nothing to follow)", ""]
    else:
        fix = json.load(open(fix_file, encoding="utf-8"))
        keys, paths, groups = follow_ups(args.repo, record, fix, args.days)
        md += [f"Fix keys: {', '.join(keys) or '(none)'}; files the fix changed: {len(paths)}; "
               f"window: {args.days} days after the cutoff for file changes, unlimited for the keys.",
               "Each group is a lead. Decide whether it repairs something the fix broke (a regression), "
               "finishes the fix, or is unrelated, then score it in REPORT.md.", ""]
        for key, commits in groups.items():
            flag = " ⚑" if any(FLAG_RE.search(c[2]) for c in commits) else ""
            md.append(f"### {key}{flag}")
            md += [f"- {d} `{s}` {t} ({why})" for d, s, t, why in commits[:15]]
            if len(commits) > 15:
                md.append(f"- ... {len(commits) - 15} more")
            md.append("")
        if not groups:
            md += ["(no later commits found)", ""]

    md += ["## Frozen Predictions", "", "| Script | Batch | Kind | Hypothesis |", "|---|---|---|---|"]
    for name, p in sorted(record["scripts"].items(), key=lambda i: (i[1].get("batch", 1), summarize.natural(i[0]))):
        if ".part." in name:
            continue
        md.append(f"| {name} | {p.get('batch', 1)} | {p['kind']} | "
                  f"{(p['hypothesis'] or p['scenario']).replace('|', '/')} |")
    text = "\n".join(md).rstrip() + "\n"
    out = args.out or os.path.join(folder, "HINDSIGHT.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    print(f"wrote {out}")
    return 0


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("dir")
    f.add_argument("--cutoff", required=True)
    f.add_argument("--at", required=True)
    f.add_argument("--append", action="store_true", help="freeze scripts added by a --more run as the next batch")
    r = sub.add_parser("reveal")
    r.add_argument("dir")
    r.add_argument("--repo", default=".")
    r.add_argument("--scenarios", default="qa/scenarios")
    r.add_argument("--days", type=int, default=365)
    r.add_argument("--out")
    args = parser.parse_args()
    code = freeze(args) if args.command == "freeze" else reveal(args)
    if code == 0:
        summarize.refresh_after([args.dir])  # batches and hindsight marks changed
    return code


if __name__ == "__main__":
    sys.exit(main())
