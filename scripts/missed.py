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
        Tracking alone can be a coincidence: the two portals differ in more than LATER's fix.
        So the traces run.py records (traces.py) decide which requests show the bug: the
        same request in the same state (who, Publications on, which publication the user
        works in, the previewed publication's status) with another outcome under the bug.
        A tracking script counts only when it made that request in that state, got the
        bug's outcome, and a check of it failed on it. When the bug serves the wrong version
        of a file (same status and type, other content), the request is told apart by the
        fingerprint traces.py records for image bodies: one stable fingerprint where the bug
        shows, another where it does not. Since every script serves its own files, a script
        observes such a request when its own content for it changed the same stable way
        between the labels (and a check failed on it where the bug showed). When the fix
        works by changing the URL the portal builds (a parameter added), the request that
        shows the bug never occurs where it is gone: a request in a failing check under the
        bug counts when a request to the same endpoint in the same situation (who, Publications
        on, where the user works; not the preview, which the URL itself sets), with another query,
        takes its place there with another outcome or content. A script observes it only
        when its own request in that state changed between the labels too.
        Decisions:
          CAUGHT       some ORIGINAL script tracks the bug and observed the request that
                       shows it (named, with whether it was a frozen prediction or only
                       coverage written with hindsight);
          MISSED       the bug was present and no ORIGINAL script tracks it: none failed
                       there, each one that failed also fails under a contrast label, or
                       the ones that track it never observed the request (coincidence);
          UNDECIDED    the runs cannot tell yet; the reason says what to run: ORIGINAL's
                       scripts under a label where the bug was reproduced, a contrast
                       label, or --repeat for flaky verdicts;
          UNCONFIRMED  LATER's reproduce never reproduced the bug under any label, so
                       there is nothing to have missed yet (or the script is wrong).
        The report also ranks every ORIGINAL script by how close it came to that request
        (same request and state; same request, other state; same endpoint; same URL
        family), with the state differences: the near misses.
        Prints Markdown, writes it to --out, and ends with
        @@MISSED_DECISION <decision> <detail>.
pending Lists the rows of <scenarios>/MISSED.tsv whose post-mortem is not done yet
        (no <journeys>/<from>/missed/<missed>/MISS.md):
        PENDING<TAB>missed<TAB>from<TAB>scripts yes|no
Exit codes: 0 done, 2 bad input.
Standard library only.
"""

import argparse
import csv
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from compare import GOOD, BAD, load, summary  # noqa: E402
from summarize import frozen_batches  # noqa: E402
import traces  # noqa: E402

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


LEVELS = ["family", "endpoint", "request", "same"]
LEVEL_TEXT = {"same": "same request, same state", "request": "same request, other state",
              "endpoint": "same endpoint, other query", "family": "same URL family"}


def script_requests(folder, label, script):
    """Requests of every recorded run of a script under a label (empty without traces)."""
    base = os.path.join(folder, "runs", label)
    path = os.path.join(base, script + ".json")
    names = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            names = [r.get("trace") for r in json.load(f).get("runs", []) if r.get("trace")]
    runs = [traces.requests(traces.load(os.path.join(base, n))) for n in names]
    return [r for r in runs if r]


def state_key(r):
    return tuple(sorted(r["state"].items()))


def endpoint(shape_text):
    """A request shape without its query: the same endpoint under another URL form."""
    return shape_text.split("?")[0]


def situation(state):
    """The part of a request's state that does not come from its own URL: who made it,
    whether Publications is on, and whether the user works in production or a publication.
    The previewed publication comes from previewCTCollectionId in the URL, so a fix that adds
    that parameter changes it; a replaced request is compared by situation alone."""
    s = dict(state)
    working = s.get("working")
    return (s.get("who"), s.get("publications"),
            "a publication" if working in ("another publication", "previewed publication") else working)


def request_changes(folder, script, present, absent):
    """How a script's requests changed between the labels, as {(shape, state): (key under
    the absent labels, "outcome" | "content")}. The absent counterpart is the same request
    in the same state, or, when that request never occurs there, a request to the same
    endpoint in the same situation (situation(): the state apart from what the URL itself
    says) with another query: the portal now builds another URL for it (a fix that adds a
    parameter). It changed when the outcomes differ, or when every
    run under the present labels served one body (one fingerprint) and every run under the
    absent labels served another. Content that differs from run to run (a run id in the
    file) is not stable, so it never counts."""
    def seen(labels):
        outcomes, fps = {}, {}
        for label in labels:
            for run in script_requests(folder, label, script):
                for r in run:
                    key = (r["shape"], state_key(r))
                    outcomes.setdefault(key, set()).add(r["outcome"])
                    if r.get("fp") and r["outcome"].startswith("2"):
                        fps.setdefault(key, set()).add(r["fp"])
        return outcomes, fps
    (p_out, p_fp), (a_out, a_fp) = seen(present), seen(absent)
    result = {}
    for key, outcomes in p_out.items():
        shape_, state = key
        if key in a_out:
            counterparts = [key]
        else:
            counterparts = [k for k in a_out if endpoint(k[0]) == endpoint(shape_) and k[0] != shape_
                            and situation(k[1]) == situation(state)]
        for other in counterparts:
            if outcomes.isdisjoint(a_out[other]):
                result[key] = (other, "outcome")
                break
            if len(p_fp.get(key, ())) == 1 and len(a_fp.get(other, ())) == 1 and p_fp[key] != a_fp[other]:
                result[key] = (other, "content")
                break
    return result


def discriminators(l_dir, repro, present, absent):
    """The requests of LATER's reproduction that tell the bug from no bug:
      - contrast: the same request in the same state with another outcome under a label
        where it did not reproduce;
      - content: the same request and state, the same status and type, but stably other
        content (the wrong version of a file);
      - replaced: a request in a failing check under the bug that never occurs where the bug
        is gone, where a request to the same endpoint in the same situation (who, Publications,
        where the user works) with another query takes its place with another outcome or
        content (the fix changed the URL the portal builds).
    Without a traced contrast, the requests in its failing check windows that did not
    succeed."""
    seen_present, seen_absent, failing, in_window = {}, {}, {}, set()
    for label in present:
        for run in script_requests(l_dir, label, repro):
            for r in run:
                key = (r["shape"], state_key(r))
                seen_present.setdefault(key, (r, set()))[1].add(r["outcome"])
                if r["in_failing_window"]:
                    in_window.add(key)
                    if r["outcome"][0] in "45":
                        failing.setdefault(key, (r, set()))[1].add(r["outcome"])
    for label in absent:
        for run in script_requests(l_dir, label, repro):
            for r in run:
                seen_absent.setdefault((r["shape"], state_key(r)), set()).add(r["outcome"])
    found = []
    changed = request_changes(l_dir, repro, present, absent)
    for key, (r, outcomes) in seen_present.items():
        base = {"shape": r["shape"], "state": r["state"], "family": r["family"], "bug": sorted(outcomes)}
        if key in seen_absent and outcomes.isdisjoint(seen_absent[key]):
            found.append(dict(base, no_bug=sorted(seen_absent[key]), how="contrast"))
        elif key not in changed:
            continue
        elif changed[key][0] == key:
            # Same status and type with and without the bug, but other content: the wrong
            # version of a file. A script matches it only by its own stable content change.
            found.append(dict(base, no_bug=sorted(seen_absent[key]), how="content", content=True))
        elif key in in_window:
            other, kind = changed[key]
            found.append(dict(base, no_bug=sorted(seen_absent[other]), how="replaced", replaced_by=other[0],
                              content=kind == "content", needs_change=True))
    if not found:
        for key, (r, outcomes) in failing.items():
            found.append({"shape": r["shape"], "state": r["state"], "family": r["family"],
                          "bug": sorted(outcomes), "no_bug": [], "how": "failing check, no contrast yet"})
    return found, bool(seen_present)


def closeness(requests_, discs, changed=None):
    """The closest match of a script's requests to any discriminator, as a dict or None.
    changed: request_changes() of the script, which a content or replaced discriminator
    needs: the script observed it only when its own request changed between the labels."""
    changed = changed or {}
    best = None
    for r in requests_:
        for d in discs:
            if r["shape"] == d["shape"]:
                level = "same" if r["state"] == d["state"] else "request"
            elif r["shape"].split("?")[0] == d["shape"].split("?")[0]:
                level = "endpoint"
            elif r["family"] == d["family"]:
                level = "family"
            else:
                continue
            observed = level == "same" and r["outcome"] in d["bug"] and r["in_failing_window"]
            if observed and (d.get("content") or d.get("needs_change")):
                observed = (r["shape"], state_key(r)) in changed
            rank = (observed, LEVELS.index(level), r["outcome"] in d["bug"], r["in_failing_window"])
            if best is None or rank > best["rank"]:
                diff = [f"{k}: {r['state'].get(k)} (bug: {v})" for k, v in d["state"].items()
                        if r["state"].get(k) != v]
                best = {"rank": rank, "level": level, "observed": observed, "shape": r["shape"],
                        "outcome": r["outcome"], "failing": r["in_failing_window"], "diff": diff,
                        "disc": d["shape"]}
    return best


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

    present_labels = [l for l, _, _ in present] or later_only_present
    absent_labels = absent + [l for l in per_label if per_label[l][0] == GOOD and l not in absent]
    repro_name = next((s for lbl in per_label for s in load(l_dir, lbl)[1] if s.startswith("reproduce.")), None)
    discs, later_traced = discriminators(l_dir, repro_name, present_labels, absent_labels) if repro_name else ([], False)
    closest, per_disc = {}, {d["shape"]: [] for d in discs}
    for script in sorted({s for _, (_, v) in per_label.items() for s in v}):
        best, best_per = None, {}
        changed = request_changes(o_dir, script, present_labels, absent_labels) \
            if any(d.get("content") or d.get("needs_change") for d in discs) else {}
        for label in present_labels:
            for run in script_requests(o_dir, label, script):
                for d in discs:
                    c = closeness(run, [d], changed)
                    if c and (d["shape"] not in best_per or c["rank"] > best_per[d["shape"]]["rank"]):
                        best_per[d["shape"]] = dict(c, label=label)
        for shape_, c in best_per.items():
            per_disc[shape_].append((script, c))
            if best is None or c["rank"] > best["rank"]:
                best = c
        traced = any(script_requests(o_dir, label, script) for label in present_labels)
        closest[script] = (best, traced)

    attributable, coincidental, unverified = [], [], []
    for s_name, l, c in caught:
        best, traced = closest.get(s_name, (None, False))
        if not discs or not traced:
            unverified.append((s_name, l, c))
        elif best and best["observed"]:
            attributable.append((s_name, l, c))
        else:
            coincidental.append((s_name, l, c))

    flaky_at_present = sorted({s for _, _, fl in present for s in fl})
    decision = None
    if caught and not attributable and unverified:
        what = ("LATER's reproduce has no trace that tells the bug from no bug (traces recorded before "
                "content fingerprints cannot show a wrong version of a file): rerun it under "
                + ", ".join(present_labels + absent_labels) if not discs else
                "these ORIGINAL scripts track the bug but have no trace under " + ", ".join(present_labels)
                + ": " + ", ".join(sorted({x for x, _, _ in unverified})) + "; rerun them there")
        decision = ("UNDECIDED", what + " (run.py records traces), so that a catch can be told from a coincidence")
    elif caught and not attributable:
        def how(name):
            b_ = closest.get(name, (None, False))[0]
            if not b_:
                return f"{name} (no request near it: coincidence)"
            near = b_["level"] in ("request", "endpoint") and b_["outcome"] in [o for d in discs for o in d["bug"]]
            return f"{name} ({LEVEL_TEXT[b_['level']]}{', same outcome: near miss' if near else ': coincidence'})"
        decision = ("MISSED", "the ORIGINAL scripts that fail where the bug shows and pass where it does not never "
                    "failed on the exact request that shows the bug, in its state: "
                    + "; ".join(how(x) for x in sorted({x for x, _, _ in coincidental})))
        caught = []
    elif caught:
        caught = attributable
    if decision is not None:
        pass
    elif caught:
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
    md += ["## The Request That Shows the Bug", ""]
    if discs:
        hows = ", ".join(sorted({d["how"] for d in discs}))
        md += [f"From `{later}`'s reproduction traces ({hows}): the outcome under the bug, and without it.", "",
               "| Request | State | With the bug | Without |", "|---|---|---|---|"]
        md += [f"| `{d['shape']}` | {', '.join(f'{k} {v}' for k, v in d['state'].items())} | "
               f"{', '.join(d['bug'])}{' (one version)' if d.get('content') else ''} | "
               f"{'`' + d['replaced_by'] + '`: ' if d.get('replaced_by') else ''}"
               f"{', '.join(d['no_bug']) or '—'}{' (another version: other content)' if d.get('content') else ''} |"
               for d in discs]
        if any(d.get("replaced_by") for d in discs):
            md += ["", "A replaced request never occurs where the bug is gone: the portal sends another URL to the "
                   "same endpoint in the same situation instead (who, Publications on, where the user works; the fix "
                   "changed the URL it builds, which can also change what the URL previews). A script observes "
                   "it only when its own request in that state also changed between the labels, in outcome or "
                   "content, whether it kept its URL or the portal rewrote it."]
        if any(d.get("content") for d in discs):
            md += ["", "A request marked as a version difference answers with the same status and type either way; "
                   "its content (the body's fingerprint) differs, the same in every run of a label. A script "
                   "observes it only when its own request's content changed the same stable way between the labels."]
    else:
        md += [f"None yet: `{later}`'s reproduction has {'no failing request in its traces' if later_traced else 'no traces'}. "
               "Rerun it with run.py under the labels above."]
    md += ["", f"## Closest {original} Scripts", "",
           f"For each request that shows the bug, the `{original}` scripts whose requests came closest to it, "
           "under the labels where the bug showed, ranked: observed it, then how close, then whether they got "
           "the bug's outcome, then whether a failing check covered it."]
    for d in discs:
        ranked = sorted(per_disc[d["shape"]], key=lambda x: x[1]["rank"], reverse=True)
        md += ["", f"### `{d['shape']}`", "",
               "| Script | Closest | Its request | Its outcome | In a failing check | State differences |",
               "|---|---|---|---|---|---|"]
        for s_name, b in ranked[:10]:
            md.append(f"| {s_name} | {LEVEL_TEXT[b['level']]}{' (observed it)' if b['observed'] else ''} | `{b['shape']}` | "
                      f"{b['outcome']} | {'yes' if b['failing'] else 'no'} | {'; '.join(b['diff']) or '—'} |")
        if not ranked:
            md.append("| — | no request close to it | | | | |")
    untraced = sorted(s_name for s_name, (_, t) in closest.items() if not t)
    if untraced:
        md += ["", f"No trace under {', '.join(present_labels) or 'any label'} for: {', '.join(untraced)}."]
    md.append("")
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
