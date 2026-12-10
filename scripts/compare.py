#!/usr/bin/env python3
"""Compare two labelled runs (run.py --label) of the same scenarios: without the fix
("before") and with it ("after").

Usage:
    compare.py --before LABEL --after LABEL [--versions] [--out FILE.md] DIR [DIR ...]

--versions compares two portals that should both have the fix: an older and a newer
version or hotfix. Then reproduce.* is STILL_FIXED, REGRESSION (fixed before, broken
again), FIXED or NOT_FIXED; the other kinds read as below.

DIR is a ticket folder holding runs/<label>/. For every script recorded under
both labels, prints a row with the verdicts and an outcome:

  reproduce.*    FIXED (REPRODUCED -> NOT_REPRODUCED), NOT_FIXED, or
                 NO_BASELINE (did not reproduce before: the comparison proves nothing)
  related-*      ALSO_FIXED, STILL_OPEN (the fix does not cover this variant),
                 REGRESSION (worked before, broken after), UNCHANGED
  regression-*   OK (correct before and after), REGRESSION, PRE_EXISTING
  any            FLAKY (repeats disagree within a label), MANUAL_CHECK (a person must
                 decide one side), ERROR (no usable verdict)

then the checks that flipped, and the side signals (portal log, browser console,
failed requests) that are new after the fix or gone after it. The header shows
both portals and whether the fingerprints of the changed code differ: when they
do not, the fix is probably not deployed in the "after" portal.

Exit codes: 0 no regression found, 1 a REGRESSION or a new side signal, 2 bad input.
Standard library only.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from summarize import emoji, natural  # noqa: E402  same verdict emojis and order as SCENARIOS.md

KIND_ORDER = ("reproduce", "related", "regression")


def script_order(name):
    kind = next((i for i, k in enumerate(KIND_ORDER) if name.startswith(k)), len(KIND_ORDER))
    return kind, natural(name)

GOOD, BAD = "NOT_REPRODUCED", "REPRODUCED"

ALERT = ("REGRESSION", "NOT_FIXED", "STILL_OPEN", "NO_BASELINE", "FLAKY", "MANUAL_CHECK")


def cell_of(result):
    """Outcome names stay words (the vocabulary of SKILL.md and the reports); the ones
    to look at are bold."""
    return f"**{result}**" if result in ALERT else result


def runs_legend(verdicts):
    marks = {emoji(v) for v in verdicts}
    runs = [f"{e} {t}" for e, t in (("✅", "passed"), ("❌", "bug observed"), ("🎲", "flaky"),
                                     ("👀", "manual check"), ("⚠️", "error")) if e in marks]
    return "Runs: " + " · ".join(runs) if runs else ""


def load(dir_, label):
    base = os.path.join(dir_, "runs", label)
    if not os.path.isdir(base):
        return None, {}
    env = {}
    if os.path.isfile(os.path.join(base, "ENV.json")):
        env = json.load(open(os.path.join(base, "ENV.json"), encoding="utf-8"))
    scripts, shas = {}, {}
    for name in sorted(os.listdir(base)):
        if name.endswith(".json") and name != "ENV.json":
            data = json.load(open(os.path.join(base, name), encoding="utf-8"))
            scripts[data["script"]] = data["runs"]
            shas[data["script"]] = (data.get("sha"), data.get("files"))
    env["_shas"] = shas
    return env, scripts


def summary(runs):
    verdicts = {r["verdict"] for r in runs}
    if len(verdicts) > 1:
        return "FLAKY"
    return verdicts.pop() if verdicts else "MISSING"


def outcome(script, before, after, versions=False):
    if "FLAKY" in (before, after):
        return "FLAKY"
    if not {before, after} <= {GOOD, BAD, "MANUAL_CHECK"}:
        return "ERROR"
    if "MANUAL_CHECK" in (before, after):
        return "MANUAL_CHECK"
    if script.startswith("reproduce.") and versions:
        if before == GOOD:
            return "STILL_FIXED" if after == GOOD else "REGRESSION"
        return "FIXED" if after == GOOD else "NOT_FIXED"
    if script.startswith("reproduce."):
        if before == GOOD:
            return "NO_BASELINE"
        return "FIXED" if after == GOOD else "NOT_FIXED"
    if script.startswith(("regression-", "baseline-")):
        if before == GOOD:
            return "OK" if after == GOOD else "REGRESSION"
        return "PRE_EXISTING" if after == BAD else "CHANGED"
    if before == BAD:
        return "ALSO_FIXED" if after == GOOD else "STILL_OPEN"
    return "REGRESSION" if after == BAD else "UNCHANGED"


def union(runs, key):
    result = set()
    for r in runs:
        result.update(r.get(key, []))
    return result


def check_flips(b_runs, a_runs):
    flips = []
    def worst(runs):
        merged = {}
        for r in runs:
            for k, v in r.get("checks", {}).items():
                if merged.get(k) != "FAIL":
                    merged[k] = v
        return merged
    b, a = worst(b_runs), worst(a_runs)
    for k in sorted(set(b) | set(a)):
        if b.get(k) != a.get(k):
            mark = {"PASS": "✅", "FAIL": "❌"}
            flips.append(f"`{k}` {mark.get(b.get(k), '➖')}→{mark.get(a.get(k), '➖')}")
    return flips


def env_line(env):
    """The portal as System Administration shows it, falling back to the console's view."""
    p = env.get("portal", {})
    sa = env.get("system_admin") or {}
    release = sa.get("releaseInfo") or p.get("releaseInfo") or env.get("portal_error", "?")
    patches = sa.get("patches") if "releaseInfo" in sa else p.get("patches")
    line = f"{env.get('url', '?')} · {release} · 🔧 {', '.join(patches or []) or 'no hotfix'}"
    # Whether the installed hotfix lists the fix (hotfix.json "fixed-issues", via hotfix.py).
    marks = {"listed": "✅ listed", "not listed": "❌ not listed", "unknown": "❔ unknown"}
    keys = env.get("fix_keys") or {}
    if keys:
        line += " · " + ", ".join(f"{k} {marks.get(v, v)}" for k, v in keys.items())
    return line


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", required=True)
    parser.add_argument("--after", required=True)
    parser.add_argument("--versions", action="store_true",
                        help="both portals should have the fix: an older and a newer version or hotfix")
    parser.add_argument("--out")
    parser.add_argument("dirs", nargs="+")
    args = parser.parse_args()

    title = "Version Comparison" if args.versions else "Fix Comparison"
    md = [f"# {title}: `{args.before}` → `{args.after}`", ""]
    alarm = False
    for dir_ in args.dirs:
        b_env, b_scripts = load(dir_, args.before)
        a_env, a_scripts = load(dir_, args.after)
        if b_env is None or a_env is None:
            print(f"{dir_}: missing runs/{args.before} or runs/{args.after}", file=sys.stderr)
            return 2
        md += [f"## {os.path.basename(os.path.abspath(dir_))}", "",
               f"- ⬅️ `{args.before}`: {env_line(b_env)}", f"- ➡️ `{args.after}`: {env_line(a_env)}"]
        bf, af = b_env.get("fingerprints") or {}, a_env.get("fingerprints") or {}
        if bf or af:
            changed = [k for k in sorted(set(bf) | set(af)) if (bf.get(k) or {}).get("sha") != (af.get(k) or {}).get("sha")]
            names = ", ".join(f"`{c.rsplit(chr(46), 1)[-1]}`" for c in changed)
            if args.versions:
                # Both portals should carry the fix: identical code is expected, and a
                # difference means the fixed code itself changed between the versions.
                md.append(f"- 🧬 the fix's code changed between the versions: {names}" if changed
                          else "- 🧬 the fix's code is identical in both portals")
            elif changed:
                md.append(f"- 🧬 code differs: {names}")
            else:
                md.append("- ⚠️ **changed code identical in both portals: fix probably not deployed in ➡️**")
                alarm = True
        else:
            md.append("- ❔ code not fingerprinted (no FIX.json)")
        md += ["", "| Script | Before | After | Outcome |", "|---|:-:|:-:|---|"]
        details, verdicts = [], set()
        for script in sorted(set(b_scripts) | set(a_scripts), key=script_order):
            if script not in b_scripts or script not in a_scripts:
                b = summary(b_scripts[script]) if script in b_scripts else None
                a = summary(a_scripts[script]) if script in a_scripts else None
                verdicts |= {v for v in (b, a) if v}
                md.append(f"| {script} | {emoji(b) if b else '—'} | {emoji(a) if a else '—'} | NOT_COMPARED |")
                continue
            b_runs, a_runs = b_scripts[script], a_scripts[script]
            b, a = summary(b_runs), summary(a_runs)
            result = outcome(script, b, a, args.versions)
            verdicts |= {b, a}
            if result == "REGRESSION":
                alarm = True
            md.append(f"| {script} | {emoji(b)} | {emoji(a)} | {cell_of(result)} |")
            lines = []
            (b_sha, b_files), (a_sha, a_files) = (b_env["_shas"].get(script) or (None, None),
                                                  a_env["_shas"].get(script) or (None, None))
            if b_files is not None and a_files is not None:
                edited = sorted(n for n in set(b_files) | set(a_files) if b_files.get(n) != a_files.get(n))
                if edited:
                    alarm = True
                    lines.append("- ✏️ **changed between the runs: " + ", ".join(f"`{n}`" for n in edited)
                                 + "; rerun both labels**")
            elif b_sha and a_sha and b_sha != a_sha:
                # Runs recorded before per-file hashes hashed every helper in the folder, so
                # a helper added for another script also changes this hash.
                lines.append("- ✏️ fingerprint differs (older run format, which also changes when any "
                             "helper is added to the folder): compare the files by hand, or rerun both labels")
            flips = check_flips(b_runs, a_runs)
            if flips:
                lines.append("- 🔁 checks: " + "; ".join(flips))
            for key, title in (("log", "log"), ("console", "console"), ("net", "requests")):
                new = sorted(union(a_runs, key) - union(b_runs, key))
                gone = sorted(union(b_runs, key) - union(a_runs, key))
                if new:
                    alarm = True
                    lines.append(f"- 🆕 **{title}:**")
                    lines += [f"  - `{s}`" for s in new[:15]]
                if gone:
                    lines.append(f"- 🗑️ {title}: " + "; ".join(f"`{s}`" for s in gone[:8]))
            if lines:
                details += [f"### {script}: {result}", ""] + lines + [""]
        key_line = runs_legend(verdicts)
        if key_line:
            md += ["", key_line]
        if details:
            md += ["", "🔁 checks that flipped · 🆕 side signals only after · 🗑️ side signals gone after"]
        md += [""] + details
    text = "\n".join(md).rstrip() + "\n"
    if args.out:
        open(args.out, "w", encoding="utf-8").write(text)
        print(f"wrote {args.out}")
    print(text)
    return 1 if alarm else 0


if __name__ == "__main__":
    sys.exit(main())
