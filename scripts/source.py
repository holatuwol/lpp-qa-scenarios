#!/usr/bin/env python3
"""Put the Liferay source the skill reads in qa/source/<label>: exactly the code the
probed portal runs, as a worktree of a repository the user has, or else as a shallow
clone.

Usage:
    source.py locate [--journeys qa/journeys]
    source.py checkout [--repo DIR] [--tag TAG | --revision REF] [--remote URL] [--journeys qa/journeys]
    source.py exclude [--journeys qa/journeys]
    source.py remove LABEL [--journeys qa/journeys]
    source.py fetch-fix --repo DIR --key LPD-12345 [...] [--commit SHA ...]
    source.py history --repo DIR --since ISO [--until ISO] [--key KEY ...] (--fix-json FIX.json | --path P ...)

The build is the commit the portal was built from, as probe_portal.py recorded it in
<journeys>/ENV.json ("revision"): the shown hotfix's git-revision from its hotfix.json,
else the fix-pack-fix-<build id> tag, else the release tag. Its label is the probe's
(such as 2025.q1.14-hotfix-922), and its folder <root>/<label>, where <root> is the
folder next to <journeys> named source (qa/source), which checkout adds to the
.gitignore beside it (qa/.gitignore: source/).

locate     prints JSON: the source to read, the first of: the current directory when
           it is a liferay-portal checkout (the code the user works on), then
           <root>/<label> for the probed build, then the source recorded in
           <journeys>/SOURCE.json when it is under <root>; one at the build is
           preferred over an earlier one that is not. "found": false when none;
           then "stores" lists the repositories a worktree could come from (--repo):
           the store recorded earlier, $LIFERAY_PORTAL_SRC,
           ~/dev/projects/liferay-portal-ee, ~/dev/projects/liferay-portal, and the
           clones under <root>; for each, whether it is shallow and whether it already
           holds the build (has_build). Also hints: the probed build (portal_revision,
           portal_revision_kind, portal_hotfix, portal_build_id, portal_label,
           portal_tag) and a Liferay workspace's product. revision_matches says
           whether the found source is at the probed build.
           A store is itself the source ("how": "store at build") only when its HEAD
           is exactly the build commit; a checkout at any other commit is never the
           source. "build" says whether the probe recorded the build (known) and, per
           store, has_build is true, false, or null when the build is unknown (no
           probe yet, or the probe failed: probe again before reading any source).
           "next" says what to do: use the found source when it is at the build, check
           out a worktree from a store (--repo, ask the user first), make a shallow
           clone, or probe first. A current directory that is not at the build is never
           the source to read: "next" then says to check out.
checkout   makes <root>/<label> at the build, or reuses it when it is already there:
           with --repo, a worktree of that repository (git worktree add --detach),
           fetching the build from --remote into refs/lpp/portal/<label> when the
           repository lacks it; this writes into the repository's .git, never into its
           working tree, so ask the user first. Without --repo, a worktree of a clone
           under <root> (or a legacy ~/.cache/lpp-qa-scenarios clone) that already
           holds the build, else a shallow clone (depth 1, no history; about 2 GB, a
           minute) of --remote. Records the result in SOURCE.json, and runs exclude.
exclude    adds qa/** (the folder that holds <journeys>) to source.formatter.excludes
           in a source-formatter.properties in the current directory, when nothing
           there covers it, dropping entries it covers (@@EDITED): Liferay's source
           formatter must not touch the Liferay source, the Jira exports or the
           (hashed, frozen) scripts. Does nothing without that file.
           In a Liferay Workspace (settings.gradle applies com.liferay.workspace), also
           adds <root>/** (qa/source/**) to liferay.workspace.dir.excludes.globs in
           gradle.properties (@@EDITED): the workspace plugin would otherwise include
           the Liferay source's build.gradle files as subprojects and break ./gradlew.
remove     deletes <root>/LABEL: a worktree with git worktree remove (and its
           refs/lpp/portal ref), a clone by deleting it, unless worktrees still use it.
fetch-fix  a shallow clone has no history, so the fix commits are not in it. Finds
           them by key with GitHub commit search (gh) in the public
           liferay/liferay-portal, where master commits keep their ids, and fetches
           each with its parent (depth 2) into refs/lpp/fix/*, from origin and then
           from the public repository. --commit adds commits the search cannot find
           (EE-only fixes). Prints only how many were fetched: in blind mode, run
           analyze_fix.py --print-cutoff next, which names the fix commits only. In a
           worktree the refs go into the repository it belongs to.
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hotfix  # noqa: E402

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
    if os.path.isfile(os.path.join(path, ".git")):
        common = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        info["worktree_of"] = os.path.dirname(common) if common.endswith("/.git") else common
    if os.path.isdir(os.path.join(path, ".git")) or git(path, "rev-parse", "--git-dir").returncode == 0:
        info["shallow"] = git(path, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
        info["head"] = git(path, "rev-parse", "--short", "HEAD").stdout.strip()
        info["head_date"] = git(path, "log", "-1", "--format=%cs").stdout.strip()
        info["branch"] = git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        info["tag"] = git(path, "describe", "--tags", "--exact-match").stdout.strip() or None
        info["revision"] = git(path, "rev-parse", "HEAD").stdout.strip()
    return info


def journeys_file(journeys, name):
    return os.path.join(journeys, name)


def record(journeys, info):
    os.makedirs(journeys, exist_ok=True)
    info = dict(info, recorded=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
    with open(journeys_file(journeys, "SOURCE.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    return info


def env_revision(data):
    """The probed build: ENV.json's "revision", or, for a probe from before it was
    recorded, the same computed from its hotfix metadata."""
    if data.get("revision"):
        return data["revision"]
    admin = data.get("system_admin") or {}
    return hotfix.revision(data.get("hotfixes") or {}, admin.get("releaseInfo"), admin.get("patches") or [])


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
        if label:
            hints["portal_label"] = label
        rev = env_revision(data)
        if rev.get("commitish"):
            hints.update(portal_revision=rev["commitish"], portal_revision_kind=rev.get("kind"),
                         portal_hotfix=rev.get("hotfix"), portal_build_id=rev.get("build_id"))
        if rev.get("warning"):
            hints["portal_revision_warning"] = rev["warning"]
    return hints


def source_root(journeys):
    return os.path.join(os.path.dirname(os.path.normpath(journeys)) or ".", "source")


def safe(label):
    return re.sub(r"[^\w.-]+", "-", label)


def resolve(repo, ref):
    return git(repo, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}").stdout.strip()


def build_candidates(args):
    """[(kind, ref)] to try: --revision or --tag, else what probe_portal.py recorded."""
    if getattr(args, "revision", None):
        return [("given", args.revision)]
    if getattr(args, "tag", None):
        return [("release-tag", f"refs/tags/{args.tag}")]
    env = journeys_file(args.journeys, "ENV.json")
    if not os.path.isfile(env):
        return []
    rev = env_revision(json.load(open(env, encoding="utf-8")))
    return [(c["kind"], c["ref"]) for c in rev.get("candidates", [])]


def build_label(args, hints, candidates):
    if getattr(args, "revision", None):
        if not re.fullmatch(r"[0-9a-f]{7,40}", args.revision):
            return args.revision.rsplit("/", 1)[-1]
        return args.revision[:12]
    return getattr(args, "tag", None) or hints.get("portal_label") or candidates[0][1].rsplit("/", 1)[-1][:12]


def has_build(repo, candidates):
    """The first candidate the repository holds: (kind, sha), or (None, None). The first
    candidate is the exact build (the hotfix's git-revision); later ones are fallbacks
    (its fix-pack-fix tag, then the release tag, which lacks the hotfix's changes)."""
    for kind, ref in candidates:
        sha = resolve(repo, ref)
        if sha:
            return kind, sha
    return None, None


def exact_build(repo, candidates):
    """The sha of the exact build (the first candidate) in the repository, or None."""
    return (resolve(repo, candidates[0][1]) or None) if candidates else None


def own_clones(root):
    """Standalone clones the skill made: under <root>, then legacy ones in ~/.cache."""
    found = []
    for parent in (root, CACHE):
        if os.path.isdir(parent):
            for name in sorted(os.listdir(parent)):
                path = os.path.join(parent, name)
                if os.path.isdir(os.path.join(path, ".git")) and is_source(path):
                    found.append(os.path.realpath(path))
    return found


def store_candidates(args, root):
    stores = []
    saved = journeys_file(args.journeys, "SOURCE.json")
    if os.path.isfile(saved):
        data = json.load(open(saved, encoding="utf-8"))
        for key in ("store", "path"):
            if data.get(key):
                stores.append(("recorded", data[key]))
    if os.environ.get("LIFERAY_PORTAL_SRC"):
        stores.append(("LIFERAY_PORTAL_SRC", os.environ["LIFERAY_PORTAL_SRC"]))
    stores += [(how, os.path.expanduser(path)) for path, how in DEFAULT_CHECKOUTS]
    stores += [("own clone", path) for path in own_clones(root)]
    seen, result = set(), []
    root_real = os.path.realpath(root)
    for how, path in stores:
        if not path or not is_source(path):
            continue
        info = describe(path)
        repo = info.get("worktree_of") or info["path"]
        if repo in seen or (how == "recorded" and info["path"].startswith(root_real + os.sep)
                            and "worktree_of" in info):
            continue  # a worktree under <root> is a source, not a store: its repository is listed
        seen.add(repo)
        result.append({"how": how, "path": repo, "shallow": info.get("shallow")})
    return result


def locate(args):
    root = source_root(args.journeys)
    hints = tag_hints(args.journeys)
    candidates = build_candidates(args)
    found = []
    # The checkout the skill runs inside wins: it is the code the user is working on.
    found.append(("current directory", os.getcwd()))
    if hints.get("portal_label"):
        found.append(("build checkout", os.path.join(root, safe(hints["portal_label"]))))
    saved = journeys_file(args.journeys, "SOURCE.json")
    if os.path.isfile(saved):
        path = json.load(open(saved, encoding="utf-8")).get("path") or ""
        if os.path.realpath(path).startswith(os.path.realpath(root) + os.sep):
            found.append(("recorded", path))
    result = {
        "found": False,
        "root": os.path.abspath(root),
        "hints": hints,
        "build": {"known": bool(candidates), "candidates": [ref for _, ref in candidates]},
    }
    # The first source at the build wins; the current directory comes first, so the code the user
    # works on is used when it is the build. When none is at the build, the first source is
    # reported (revision_matches false) and "next" says to check out the build.
    first = None
    for how, path in found:
        if not is_source(path):
            continue
        entry = dict(describe(path), found=True, how=how)
        if candidates:
            sha = exact_build(path, candidates)
            entry["revision_matches"] = bool(sha) and sha == entry.get("revision")
            if not entry["revision_matches"]:
                kind, fallback = has_build(path, candidates)
                if fallback and fallback == entry.get("revision"):
                    entry["matches_fallback"] = kind  # e.g. the release tag, without the hotfix
        if first is None:
            first = entry
        if entry.get("revision_matches", True):
            first = entry
            break
    if first:
        result.update(first)
    stores = []
    if not result["found"] or not result.get("revision_matches", True):
        for store in store_candidates(args, root):
            if candidates:
                # Exact hash check: only the first candidate (the hotfix's git-revision) is the build.
                sha = exact_build(store["path"], candidates)
                store["has_build"] = sha is not None
                store["head"] = git(store["path"], "rev-parse", "HEAD").stdout.strip()
                if sha:
                    store["build_sha"] = sha
                    store["head_is_build"] = store["head"] == sha
                else:
                    kind, fallback = has_build(store["path"], candidates)
                    if fallback:
                        store["has_fallback"] = kind  # not the build: checkout fetches the exact one first
            else:
                store["has_build"] = None  # unknown: there is no build hash to look for
            stores.append(store)
        result["stores"] = stores
        if not result["found"]:
            at_build = [st for st in stores if st.get("head_is_build")]
            if at_build:
                result.update(describe(at_build[0]["path"]), found=True, how="store at build",
                              revision_matches=True)
    result["next"] = next_step(result, candidates, stores)
    print(json.dumps(result, indent=2))
    return 0 if result["found"] else 2


def next_step(result, candidates, stores):
    """One instruction for the agent, so that no checkout at another commit is read."""
    if not candidates:
        return ("probe: the build is unknown (no ENV.json revision; the probe failed or did not run). "
                "Fix the probe and run locate again before reading any Liferay source. Do not read a "
                "checkout instead: its commit cannot be checked against the portal.")
    if result["found"] and result.get("revision_matches", True):
        return f"use {result['path']}: it is at the build"
    # A found source not at the build (the user's own checkout at another commit) is not the source:
    # make a worktree at the build. Never read another revision with git show <tag>:<path> instead.
    note = ""
    if result["found"] and result.get("how") == "current directory":
        note = (f"{result['path']} (the code the user works on) is not at the build, so do not read it, "
                "nor another revision of it with git show: ")
    with_build = [st for st in stores if st.get("has_build")]
    if with_build:
        return (f"{note}checkout --repo {with_build[0]['path']}: it holds the build; ask the user first "
                "(adds a worktree entry and a refs/lpp/portal ref to its .git)")
    full = [st for st in stores if not st.get("shallow")]
    if full:
        has = f" (it has only the {full[0]['has_fallback']}, without the hotfix's changes)" if full[0].get("has_fallback") else ""
        return (f"{note}checkout --repo {full[0]['path']}: it lacks the exact build{has}, which checkout fetches "
                f"({candidates[0][1]}) from the EE remote; ask the user first. Otherwise checkout without "
                "--repo (a shallow clone; ask first)")
    return f"{note}checkout (a shallow clone into qa/source; ask the user first)"


def ignore_root(root):
    """List <root> in the .gitignore of the folder that holds it (qa/.gitignore: source/)."""
    os.makedirs(root, exist_ok=True)
    parent = os.path.dirname(os.path.abspath(root))
    entry = os.path.basename(os.path.abspath(root)) + "/"
    marker = os.path.join(parent, ".gitignore")
    lines = open(marker, encoding="utf-8").read().splitlines() if os.path.isfile(marker) else []
    if any(line.strip() in (entry, "/" + entry, entry[:-1], "/" + entry[:-1]) for line in lines):
        return
    with open(marker, "a", encoding="utf-8") as f:
        if lines and lines[-1].strip():
            f.write("\n")
        f.write("# Liferay source checked out by the lpp-qa-scenarios skill (source.py)\n" + entry + "\n")


FORMATTER_KEY = "source.formatter.excludes"


def exclude_from_formatter(journeys, props="source-formatter.properties"):
    """Add the folder that holds <journeys> (qa/**) to the project's
    source.formatter.excludes, so that Liferay's source formatter (./gradlew
    formatSource) leaves alone everything the skill keeps there: the Liferay source in
    qa/source, the Jira exports (their hash tells a changed export), and the scripts
    (frozen predictions are hashed, so a reformat would unfreeze them). Keeps the list's
    order and layout, one entry per line continued with a backslash, and drops entries
    the new one covers (such as qa/source/**)."""
    if not os.path.isfile(props):
        return
    folder = os.path.dirname(os.path.relpath(os.path.normpath(journeys))).replace(os.sep, "/")
    if not folder or folder.startswith(".."):
        return  # <journeys> is not inside a folder of the project: nothing safe to exclude
    entry = folder + "/**"
    with open(props, encoding="utf-8") as f:
        text = f.read()
    lines = text.split("\n")
    key = re.compile(r"^(\s*)" + re.escape(FORMATTER_KEY) + r"\s*[=:]\s*(.*)$")
    at = next((i for i, line in enumerate(lines) if key.match(line)), None)
    if at is None:
        # No such property yet: add it at the end, after a blank line.
        tail = [""] if text.endswith("\n") else []
        body = lines[:-1] if tail else lines
        lines = body + ([""] if any(line.strip() for line in body) else []) \
            + [f"{FORMATTER_KEY}=\\", f"    {entry}"] + tail
    else:
        indent, first = key.match(lines[at]).groups()
        values, end = [first], at
        while values[-1].endswith("\\") and end + 1 < len(lines):
            values[-1] = values[-1][:-1]
            end += 1
            values.append(lines[end].strip())
        if values[-1].endswith("\\"):
            values[-1] = values[-1][:-1]
        items = [v.strip() for v in ",".join(values).split(",") if v.strip()]
        parts = entry.split("/")
        covered = {"/".join(parts[:n]) + "/**" for n in range(1, len(parts))} | {entry}
        if covered & set(items):
            return
        items = [item for item in items if not item.startswith(folder + "/")]  # now covered
        position = next((n for n, item in enumerate(items) if item > entry), len(items))
        items.insert(position, entry)
        pad = (lines[at + 1][: len(lines[at + 1]) - len(lines[at + 1].lstrip())]
               if end > at else indent + "    ")
        block = [f"{indent}{FORMATTER_KEY}=\\"] + [pad + item + (",\\" if n < len(items) - 1 else "")
                                                   for n, item in enumerate(items)]
        lines[at:end + 1] = block
    with open(props, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"@@EDITED {props}: added {entry} to {FORMATTER_KEY}", file=sys.stderr)


WORKSPACE_EXCLUDES_KEY = "liferay.workspace.dir.excludes.globs"


def is_liferay_workspace(settings=("settings.gradle", "settings.gradle.kts")):
    for name in settings:
        if os.path.isfile(name):
            with open(name, encoding="utf-8") as f:
                if "com.liferay.workspace" in f.read():
                    return True
    return False


def exclude_from_gradle(journeys, props="gradle.properties"):
    """Add <root>/** (qa/source/**) to liferay.workspace.dir.excludes.globs in the
    project's gradle.properties, when the current directory is a Liferay Workspace.
    The workspace plugin otherwise includes every build.gradle it finds under its
    project roots as a Gradle subproject, and the Liferay source's own build files fail
    to evaluate, so every ./gradlew command in the project breaks. The value is a
    comma-separated list of globs matched against paths relative to the workspace."""
    if not os.path.isfile(props) or not is_liferay_workspace():
        return
    root = os.path.relpath(os.path.normpath(source_root(journeys))).replace(os.sep, "/")
    if root.startswith(".."):
        return  # the source is not inside the project: nothing to exclude
    entry = root + "/**"
    with open(props, encoding="utf-8") as f:
        text = f.read()
    lines = text.split("\n")
    key = re.compile(r"^(\s*)" + re.escape(WORKSPACE_EXCLUDES_KEY) + r"\s*[=:]\s*(.*)$")
    at = next((i for i, line in enumerate(lines) if key.match(line)), None)
    if at is not None:
        indent, value = key.match(lines[at]).groups()
        items = [v.strip() for v in value.split(",") if v.strip()]
        parts = entry.split("/")
        covered = {"**"} | {"/".join(parts[:n]) + "/**" for n in range(1, len(parts))} | {entry}
        if covered & set(items):
            return
        items = [item for item in items if not item.startswith(root + "/")]  # now covered
        lines[at] = f"{indent}{WORKSPACE_EXCLUDES_KEY}={','.join(items + [entry])}"
    else:
        # Keep the liferay.workspace.* block sorted when there is one, else append.
        new = f"{WORKSPACE_EXCLUDES_KEY}={entry}"
        block = [i for i, line in enumerate(lines) if line.startswith("liferay.workspace.")]
        position = next((i for i in block if lines[i] > new), block[-1] + 1 if block else None)
        if position is None:
            tail = [""] if text.endswith("\n") else []
            body = lines[:-1] if tail else lines
            lines = body + ([""] if any(line.strip() for line in body) else []) + [new] + tail
        else:
            lines.insert(position, new)
    with open(props, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"@@EDITED {props}: added {entry} to {WORKSPACE_EXCLUDES_KEY}", file=sys.stderr)


def fetch_build(repo, candidates, label, remote, depth):
    """Fetch the first candidate the remote has into refs/lpp/portal/<label>."""
    tried = []
    for kind, ref in candidates:
        spec = ref if re.fullmatch(r"[0-9a-f]{40}", ref) or ref.startswith("refs/") else f"refs/tags/{ref}"
        flags = ["-q", "--no-tags"] + ([f"--depth={depth}"] if depth else [])
        proc = git(repo, "fetch", *flags, remote, f"+{spec}:refs/lpp/portal/{label}", timeout=7200)
        if proc.returncode == 0:
            return kind, resolve(repo, f"refs/lpp/portal/{label}"), tried
        last = (proc.stderr or "").strip().splitlines()
        tried.append(f"{kind} {ref}: {last[-1] if last else 'failed'}")
    return None, None, tried


def checkout(args):
    candidates = build_candidates(args)
    if not candidates:
        print(f"no build to check out: probe the portal first (probe_portal.py > {args.journeys}/ENV.json), "
              "or pass --tag or --revision", file=sys.stderr)
        return 1
    root = source_root(args.journeys)
    hints = tag_hints(args.journeys)
    label = safe(build_label(args, hints, candidates))
    dest = os.path.abspath(os.path.join(root, label))
    extra = {"label": label, "remote": args.remote}
    if not (args.revision or args.tag):
        extra.update(hotfix=hints.get("portal_hotfix"), build_id=hints.get("portal_build_id"))
    ignore_root(root)

    def done(how, kind, store=None):
        info = dict(describe(dest), how=how, revision_kind=kind, store=store, **extra)
        exclude_from_formatter(args.journeys)
        exclude_from_gradle(args.journeys)
        print(json.dumps(record(args.journeys, info), indent=2))
        return 0

    if is_source(dest):
        head = git(dest, "rev-parse", "HEAD").stdout.strip()
        sha = exact_build(dest, candidates)
        if sha and sha == head:
            return done("reused", candidates[0][0], describe(dest).get("worktree_of"))
        kind, fallback = has_build(dest, candidates)
        if not sha and fallback and fallback == head:
            print(f"warning: {dest} is at the {kind} ({fallback[:12]}), not the exact build {candidates[0][1]}: "
                  f"to get the exact build, remove it (source.py remove {label}) and check out again",
                  file=sys.stderr)
            return done("reused", kind, describe(dest).get("worktree_of"))
        print(f"{dest} is not at {candidates[0][1]}: remove it first (source.py remove {label})", file=sys.stderr)
        return 1
    if os.path.exists(dest) and os.listdir(dest):
        print(f"{dest} exists and is not a Liferay checkout: remove it first", file=sys.stderr)
        return 1

    # A repository to add a worktree from: the one the user named, else a clone the
    # skill made that already holds the build. Never a user's repository unasked.
    store, kind, sha, tried = None, None, None, []
    if args.repo:
        if not is_source(args.repo):
            print(f"{args.repo} is not a liferay-portal checkout", file=sys.stderr)
            return 1
        info = describe(args.repo)
        store = info.get("worktree_of") or info["path"]
        # The exact build first: a fallback the repository happens to hold locally (often the
        # release tag) must not win over fetching the exact one.
        kind, sha = candidates[0][0], exact_build(store, candidates)
        if not sha:
            kind, sha, tried = fetch_build(store, candidates, label, args.remote, 1 if info.get("shallow") else 0)
        if not sha:
            kind, sha = has_build(store, candidates)
            if not sha:
                print(f"{store} lacks the build and could not fetch it from {args.remote}:\n  "
                      + "\n  ".join(tried), file=sys.stderr)
                return 1
            print(f"warning: could not fetch the exact build {candidates[0][1]}; using the local {kind} "
                  f"({sha[:12]}), which may lack the hotfix's changes", file=sys.stderr)
    else:
        for path in own_clones(root):
            sha = exact_build(path, candidates)
            if sha:
                store, kind = path, candidates[0][0]
                break
    if store:
        git(store, "update-ref", f"refs/lpp/portal/{label}", sha)  # keeps the build from gc
        proc = git(store, "worktree", "add", "-q", "--detach", dest, sha, timeout=7200)
        if proc.returncode:
            print(f"git worktree add failed: {proc.stderr.strip()[-600:]}", file=sys.stderr)
            return 1
        for note in tried:
            print(f"note: fell back past {note}", file=sys.stderr)
        return done("worktree", kind, store)

    # No repository: a shallow clone of the build, in its own folder under <root>.
    os.makedirs(dest, exist_ok=True)
    git(dest, "init", "-q", check=True)
    git(dest, "remote", "add", "origin", args.remote, check=True)
    kind, sha, tried = fetch_build(dest, candidates, label, "origin", 1)
    if not sha:
        shutil.rmtree(dest, ignore_errors=True)
        print(f"could not fetch from {args.remote}:\n  " + "\n  ".join(tried), file=sys.stderr)
        return 1
    proc = git(dest, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", sha, timeout=7200)
    if proc.returncode:
        shutil.rmtree(dest, ignore_errors=True)
        print(f"checkout failed: {proc.stderr.strip()[-600:]}", file=sys.stderr)
        return 1
    git(dest, "tag", "-f", label, sha)
    for note in tried:
        print(f"note: fell back past {note}", file=sys.stderr)
    return done("clone", kind)


def exclude(args):
    exclude_from_formatter(args.journeys)
    exclude_from_gradle(args.journeys)
    return 0


def remove(args):
    root = source_root(args.journeys)
    dest = os.path.abspath(os.path.join(root, safe(args.label)))
    if not os.path.isdir(dest):
        print(f"no {dest}", file=sys.stderr)
        return 1
    info = describe(dest)
    store = info.get("worktree_of")
    if store:
        proc = git(store, "worktree", "remove", "--force", dest)
        if proc.returncode:
            print(f"git worktree remove failed: {proc.stderr.strip()[-400:]}", file=sys.stderr)
            return 1
        git(store, "update-ref", "-d", f"refs/lpp/portal/{safe(args.label)}")
        print(f"@@REMOVED worktree {dest} of {store}")
    else:
        users = [line[9:] for line in git(dest, "worktree", "list", "--porcelain").stdout.splitlines()
                 if line.startswith("worktree ") and os.path.realpath(line[9:]) != os.path.realpath(dest)]
        if users:
            print(f"{dest} is the repository of other worktrees; remove them first: {' '.join(users)}",
                  file=sys.stderr)
            return 1
        shutil.rmtree(dest)
        print(f"@@REMOVED clone {dest}")
    saved = journeys_file(args.journeys, "SOURCE.json")
    if os.path.isfile(saved) and os.path.realpath(json.load(open(saved, encoding="utf-8")).get("path") or "") \
            == os.path.realpath(dest):
        os.remove(saved)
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
    p = sub.add_parser("checkout")
    p.add_argument("--repo", help="a liferay-portal(-ee) repository of the user's to add the worktree from")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--tag", help="a release tag, such as 2025.q1.14 (default: the probed portal's build)")
    group.add_argument("--revision", help="a commit or ref (default: the probed portal's build)")
    p.add_argument("--remote", default=EE_REMOTE)
    p.add_argument("--journeys", default="qa/journeys")
    p = sub.add_parser("exclude")
    p.add_argument("--journeys", default="qa/journeys")
    p = sub.add_parser("remove")
    p.add_argument("label")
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
    return {"locate": locate, "checkout": checkout, "exclude": exclude, "remove": remove, "fetch-fix": fetch_fix, "history": history}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
