#!/usr/bin/env python3
"""Find, or make, the Liferay source the skill reads, when it is not run inside a
liferay-portal checkout.

Usage:
    source.py locate [--journeys qa/journeys]
    source.py clone --tag TAG [--dest DIR] [--remote URL] [--journeys qa/journeys]
    source.py use DIR [--journeys qa/journeys]
    source.py fetch-fix --repo DIR --key LPD-12345 [...] [--commit SHA ...]
    source.py history --repo DIR --since ISO [--until ISO] [--key KEY ...] (--fix-json FIX.json | --path P ...)

locate     prints JSON: the source to use and how it was found, the first of: the
           current directory when it is a liferay-portal checkout, the source recorded
           in <journeys>/SOURCE.json, $LIFERAY_PORTAL_SRC,
           ~/dev/projects/liferay-portal-ee (preferred of the two usual checkouts),
           then ~/dev/projects/liferay-portal. With a probed portal, portal_tag_present
           says whether a full checkout has the portal's release tag. Also whether it is shallow,
           its HEAD and tag, and hints to choose a tag: the product of a Liferay
           workspace in the current directory (gradle.properties) and the version of
           the portal last probed (<journeys>/ENV.json). "found": false when none.
clone      shallow-clones one tag of liferay/liferay-portal-ee (depth 1, that tag
           only; about 2 GB) into --dest (default
           ~/.cache/lpp-qa-scenarios/liferay-portal-ee-<tag>), reusing a clone that
           already holds the tag, and records it in SOURCE.json.
use        records an existing checkout in SOURCE.json.
fetch-fix  a shallow clone has no history, so the fix commits are not in it. Finds
           them by key with GitHub commit search (gh) in the public
           liferay/liferay-portal, where master commits keep their ids, and fetches
           each with its parent (depth 2) into refs/lpp/fix/*, from origin and then
           from the public repository. --commit adds commits the search cannot find
           (EE-only fixes). Prints only how many were fetched: in blind mode, run
           analyze_fix.py --print-cutoff next, which names the fix commits only.
history    for hindsight.py reveal only, never in blind mode before the freeze:
           fetches into refs/lpp/later/* the commits after --since that touch the
           files the fix changed (GitHub API, default branch of the public
           repository) and the commits that mention the keys. Release-branch-only
           commits are not found.
Exit codes: 0 done, 1 failed (the reason is printed), 2 not found (locate).
Needs git, and gh signed in for fetch-fix and history. Standard library only.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

EE_REMOTE = "git@github.com:liferay/liferay-portal-ee.git"
CE_REPO = "liferay/liferay-portal"
CE_REMOTE = f"https://github.com/{CE_REPO}.git"
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "lpp-qa-scenarios")

# The usual checkouts, best first: EE holds every fix, CE only the public ones.
DEFAULT_CHECKOUTS = [
    ("~/dev/projects/liferay-portal-ee", "usual EE checkout"),
    ("~/dev/projects/liferay-portal", "usual CE checkout"),
]


def run(*args, cwd=None, check=False, timeout=3600):
    proc = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode:
        raise RuntimeError(f"{' '.join(args[:3])}...: {(proc.stderr or proc.stdout).strip()[-600:]}")
    return proc


def git(repo, *args, check=False, timeout=3600):
    return run("git", "-C", repo, *args, check=check, timeout=timeout)


def is_source(path):
    return bool(path) and all(os.path.isdir(os.path.join(path, d)) for d in ("portal-kernel", "modules/apps"))


def describe(path):
    path = os.path.realpath(path)
    info = {"path": path, "is_source": is_source(path)}
    if os.path.isdir(os.path.join(path, ".git")) or git(path, "rev-parse", "--git-dir").returncode == 0:
        info["shallow"] = git(path, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
        info["head"] = git(path, "rev-parse", "--short", "HEAD").stdout.strip()
        info["head_date"] = git(path, "log", "-1", "--format=%cs").stdout.strip()
        info["branch"] = git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        info["tag"] = git(path, "describe", "--tags", "--exact-match").stdout.strip() or None
    return info


def journeys_file(journeys, name):
    return os.path.join(journeys, name)


def record(journeys, info):
    os.makedirs(journeys, exist_ok=True)
    info = dict(info, recorded=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
    with open(journeys_file(journeys, "SOURCE.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    return info


def tag_hints(journeys):
    hints = {}
    props = "gradle.properties"
    if os.path.isfile(props):
        m = re.search(r"^\s*liferay\.workspace\.product\s*=\s*(\S+)", open(props, encoding="utf-8").read(), re.M)
        if m:
            hints["workspace_product"] = m.group(1)
            q = re.search(r"(\d{4}\.q\d+\.\d+)", m.group(1), re.I)
            if q:
                hints["workspace_tag"] = q.group(1).lower()
    env = journeys_file(journeys, "ENV.json")
    if os.path.isfile(env):
        try:
            data = json.load(open(env, encoding="utf-8"))
        except ValueError:
            data = {}
        label = data.get("label") or ""
        release = (data.get("system_admin") or {}).get("releaseInfo") or ""
        hints["portal_release"] = release or None
        q = re.match(r"(\d{4}\.q\d+\.\d+)", label)
        if q:
            hints["portal_tag"] = q.group(1)
    return hints


def locate(args):
    # The checkout the skill runs inside wins over everything: it is the code the user
    # is working on. Then the recorded choice, the environment, and the usual checkouts.
    candidates = [("current directory", os.getcwd())]
    saved = journeys_file(args.journeys, "SOURCE.json")
    if os.path.isfile(saved):
        candidates.append(("recorded", json.load(open(saved, encoding="utf-8")).get("path")))
    if os.environ.get("LIFERAY_PORTAL_SRC"):
        candidates.append(("LIFERAY_PORTAL_SRC", os.environ["LIFERAY_PORTAL_SRC"]))
    candidates += [(how, os.path.expanduser(path)) for path, how in DEFAULT_CHECKOUTS]
    hints = tag_hints(args.journeys)
    result = {"found": False, "hints": hints}
    for how, path in candidates:
        if path and is_source(path):
            result.update(describe(path), found=True, how=how)
            # A full checkout on another version can still read the portal's version
            # without switching branches: git show <tag>:<path>, git grep -e X <tag>.
            tag = hints.get("portal_tag")
            if tag and not result.get("shallow"):
                result["portal_tag_present"] = git(path, "rev-parse", "--verify", "-q",
                                                   f"refs/tags/{tag}").returncode == 0
            break
    print(json.dumps(result, indent=2))
    return 0 if result["found"] else 2


def clone(args):
    tag = args.tag
    dest = os.path.abspath(os.path.expanduser(args.dest or os.path.join(CACHE, f"liferay-portal-ee-{tag}")))
    if is_source(dest):
        info = describe(dest)
        if info.get("tag") != tag:
            print(f"{dest} holds {info.get('tag') or info.get('head')}, not {tag}: choose another --dest",
                  file=sys.stderr)
            return 1
        print(json.dumps(record(args.journeys, dict(info, remote=args.remote, how="clone (reused)")), indent=2))
        return 0
    if os.path.exists(dest) and os.listdir(dest):
        print(f"{dest} exists and is not a Liferay checkout: choose another --dest", file=sys.stderr)
        return 1
    found = run("git", "ls-remote", "--tags", args.remote, f"refs/tags/{tag}", timeout=300)
    if found.returncode:
        print(f"cannot reach {args.remote}: {found.stderr.strip()[-400:]}", file=sys.stderr)
        return 1
    if not found.stdout.strip():
        print(f"no tag {tag} in {args.remote} (tags look like 2025.q1.14)", file=sys.stderr)
        return 1
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    proc = run("git", "clone", "--depth", "1", "--branch", tag, "--single-branch", "--no-tags",
               args.remote, dest, timeout=7200)
    if proc.returncode:
        shutil.rmtree(dest, ignore_errors=True)
        print(f"clone failed: {proc.stderr.strip()[-600:]}", file=sys.stderr)
        return 1
    git(dest, "tag", tag, "HEAD")
    print(json.dumps(record(args.journeys, dict(describe(dest), remote=args.remote, how="clone")), indent=2))
    return 0


def use(args):
    if not is_source(args.dir):
        print(f"{args.dir} is not a liferay-portal checkout (no portal-kernel/ and modules/apps/)",
              file=sys.stderr)
        return 1
    print(json.dumps(record(args.journeys, dict(describe(args.dir), how="given")), indent=2))
    return 0


def gh_json(*args):
    if not shutil.which("gh"):
        raise RuntimeError("gh is not installed: pass the fix commits with --commit")
    proc = run("gh", *args, timeout=300)
    if proc.returncode:
        raise RuntimeError(f"gh {args[0]} failed: {proc.stderr.strip()[-400:]} (is `gh auth status` signed in?)")
    out = proc.stdout.strip()
    return json.loads(out) if out else []


def search_key(key):
    rows = gh_json("search", "commits", key, "--repo", CE_REPO, "--limit", "100", "--json", "sha,commit")
    pattern = re.compile(r"\b" + re.escape(key) + r"\b")
    return [r["sha"] for r in rows if pattern.search((r.get("commit") or {}).get("message", ""))]


def fetch(repo, shas, namespace):
    """Fetch commits with their parents into refs/lpp/<namespace>/<sha>; returns those fetched."""
    have = [s for s in shas if git(repo, "cat-file", "-e", f"{s}^{{commit}}").returncode == 0
            and git(repo, "rev-parse", "--verify", "-q", f"{s}^").returncode == 0]
    for s in have:
        git(repo, "update-ref", f"refs/lpp/{namespace}/{s}", s)
    missing = [s for s in shas if s not in have]
    origin = git(repo, "remote", "get-url", "origin").stdout.strip()
    for remote in [r for r in (origin, CE_REMOTE) if r]:
        if not missing:
            break
        # One request for all, then one by one for those the remote does not have.
        specs = [f"{s}:refs/lpp/{namespace}/{s}" for s in missing]
        if git(repo, "fetch", "-q", "--depth=2", "--no-tags", remote, *specs, timeout=7200).returncode:
            for spec in specs:
                git(repo, "fetch", "-q", "--depth=2", "--no-tags", remote, spec, timeout=3600)
        missing = [s for s in missing if git(repo, "cat-file", "-e", f"{s}^{{commit}}").returncode]
    return [s for s in shas if s not in missing], missing


def fetch_fix(args):
    shas = list(args.commit)
    try:
        for key in args.key:
            shas += search_key(key)
    except RuntimeError as e:
        if not shas:
            print(str(e), file=sys.stderr)
            return 1
        print(f"warning: {e}", file=sys.stderr)
    shas = list(dict.fromkeys(shas))
    if not shas:
        print(f"no commit mentions {', '.join(args.key)} in {CE_REPO}: an EE-only fix? "
              "Ask the user for the commit ids and pass them with --commit", file=sys.stderr)
        return 1
    got, missing = fetch(args.repo, shas, "fix")
    print(f"@@FETCHED {len(got)} commit(s) for {', '.join(args.key + args.commit)}"
          + (f"; could not fetch {len(missing)}: {' '.join(m[:13] for m in missing)}" if missing else ""))
    return 0 if got else 1


def utc(value):
    """GitHub wants UTC: 2026-03-20T22:30:11-03:00 -> 2026-03-21T01:30:11Z."""
    moment = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def history(args):
    args.since = utc(args.since)
    args.until = utc(args.until) if args.until else None
    paths = list(args.path)
    if args.fix_json:
        fix = json.load(open(args.fix_json, encoding="utf-8"))
        for c in fix.get("commits", []):
            paths += git(args.repo, "show", "--format=", "--name-only", c["sha"]).stdout.split()
    paths = sorted(set(paths))
    shas = []
    try:
        for path in paths:
            params = ["-X", "GET", f"repos/{CE_REPO}/commits", "-f", f"path={path}", "-f", f"since={args.since}",
                      "-f", "per_page=100", "--jq", "[.[].sha]"]
            if args.until:
                params += ["-f", f"until={args.until}"]
            shas += gh_json("api", *params)[: args.max_per_path]
        for key in args.key:
            shas += search_key(key)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 1
    shas = list(dict.fromkeys(shas))
    got, missing = fetch(args.repo, shas, "later") if shas else ([], [])
    print(f"@@FETCHED {len(got)} later commit(s) touching {len(paths)} file(s) or mentioning "
          f"{', '.join(args.key) or 'no key'}" + (f"; could not fetch {len(missing)}" if missing else ""))
    return 0


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("locate")
    p.add_argument("--journeys", default="qa/journeys")
    p = sub.add_parser("clone")
    p.add_argument("--tag", required=True)
    p.add_argument("--dest")
    p.add_argument("--remote", default=EE_REMOTE)
    p.add_argument("--journeys", default="qa/journeys")
    p = sub.add_parser("use")
    p.add_argument("dir")
    p.add_argument("--journeys", default="qa/journeys")
    p = sub.add_parser("fetch-fix")
    p.add_argument("--repo", required=True)
    p.add_argument("--key", action="append", default=[])
    p.add_argument("--commit", action="append", default=[])
    p = sub.add_parser("history")
    p.add_argument("--repo", required=True)
    p.add_argument("--since", required=True)
    p.add_argument("--until")
    p.add_argument("--key", action="append", default=[])
    p.add_argument("--fix-json")
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--max-per-path", type=int, default=300)
    args = parser.parse_args()
    return {"locate": locate, "clone": clone, "use": use, "fetch-fix": fetch_fix, "history": history}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
