#!/usr/bin/env python3
"""Analyze a fix's commits: what changed, who reaches it (blast radius), and where
the same faulty pattern still lives (sibling sweep).

Usage:
    analyze_fix.py [--repo DIR] [--key LPD-12345 ...] [--commit SHA ...]
                   [--anchor REGEX ...] [--remedy REGEX ...] [--max-hits N]
                   [--until DATE] [--at REV] [--out FILE.md] [--json FILE.json]
    analyze_fix.py --print-cutoff [--repo DIR] --key LPD-12345 [...]

Commits come from --commit, or from `git log --all --grep=<key>` for each --key.
Cherry-picks of the same change (same `git patch-id`) are analyzed once.
Callers and siblings are searched in the working tree of --repo (default: the
current directory), which should be the source of the portal under test.

Blind mode (predicting regressions without hindsight):
  --print-cutoff  print, as JSON, the moment the fix landed: the first landing of the
                  earliest patch and of every patch that landed within 48 hours of it
                  (one pull request), the commit to read the source at, and those
                  commits. Commits that landed later are not mentioned at all.
  --until DATE    ignore commits committed after DATE, and do not list the branches
                  a commit was later carried to.
  --at REV        search callers and siblings in the tree at REV (the fix commit), not
                  in the working tree, which may hold later fixes for regressions.

Sections of the report:
  Commits            the analyzed commits, and the other branches carrying them
  Changed files      grouped by layer (web, service, persistence, api, test, other)
  Changed methods    the Java methods each change falls in, and for private ones
                     the non-private methods of the same class that reach them
  Entry points       how a request reaches the changed code: servlet URL patterns,
                     OSGi component properties (MVC command names, portlet names,
                     servlet patterns, REST paths), JSPs that include a changed JSP
  Callers            other main-source files that call the changed non-private
                     methods (the blast radius)
  Sibling candidates files that make the same calls the fix touched (anchors) but
                     contain none of the fix's new identifiers (remedies): places
                     where the same bug may still live. Refine with --anchor and
                     --remedy after reading the diff, and rerun.

The JSON output lists changed classes and JSPs; run.py reads it (FIX.json next to
the scenarios) to fingerprint the running code. Standard library only.
"""

import argparse
import collections
import datetime
import json
import os
import re
import subprocess
import sys

TEST_EXCLUDES = [
    ":(exclude,glob)**/src/test/**",
    ":(exclude,glob)**/src/testIntegration/**",
    ":(exclude,glob)**/src/testFunctional/**",
    ":(exclude,glob)**/test-util/**",
    ":(exclude,glob)**/*-test/**",
    ":(exclude,glob)**/*-test-util/**",
    ":(exclude,glob)portal-impl/test/**",
    ":(exclude,glob)portal-kernel/test/**",
    ":(exclude,glob)modules/test/**",
    ":(exclude,glob)**/*.md",
]

STOP_CALLS = set(
    """
    get set put add remove contains equals hashCode toString valueOf size isEmpty
    append length format of asList builder build close open read write print println
    getCompanyId getGroupId getUserId getUser getName getId getValue getKey getClass
    getString getLong getInteger getBoolean getParameter getAttribute setAttribute
    if for while switch catch return new super this synchronized assert throw
    isNull isNotNull isDebugEnabled isWarnEnabled debug warn error info trace
    String Long Integer Boolean Map List Set HashMap ArrayList StringBundler
    """.split()
)

COMPONENT_KEYS = re.compile(
    r'"((?:mvc\.command\.name|javax\.portlet\.name|osgi\.http\.whiteboard\.servlet\.pattern|'
    r'osgi\.http\.whiteboard\.filter\.pattern|osgi\.jaxrs\.(?:application\.base|name)|'
    r'servlet-context-name|url-pattern|dispatcher|path|model\.class\.name|'
    r'javax\.portlet\.display-name|json\.web\.service\.context\.(?:name|path))=[^"]*)"'
)

METHOD_DECL = re.compile(
    r"^(\t{1,2})(?:(?:public|protected|private|static|final|synchronized|abstract|default|native)\s+)*"
    r"(?:<[^>]+>\s+)?(?:[\w.$]+(?:<.*?>)?(?:\[\])*\s+)?(\w+)\s*\("
)

NOT_METHOD = {"if", "for", "while", "switch", "catch", "return", "new", "throw", "else", "try", "synchronized"}


AT = None  # --at: a revision whose tree replaces the working tree for every search and read


def git(repo, *args, check=False):
    proc = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if check and proc.returncode:
        sys.exit(proc.stderr.strip())
    return proc.stdout


def git_grep(repo, pattern, fixed=False, files_only=False, words=False, paths=None):
    args = ["grep", "-I", "--no-color"]
    args += ["-l"] if files_only else ["-n"]
    args += ["-F"] if fixed else ["-E"]
    if words:
        args.append("-w")
    args += ["-e", pattern]
    if AT:
        args.append(AT)
    args.append("--")
    args += paths if paths else ["."]
    args += TEST_EXCLUDES
    out = git(repo, *args)
    lines = [line for line in out.splitlines() if line]
    if AT:
        prefix = AT + ":"
        lines = [line[len(prefix):] if line.startswith(prefix) else line for line in lines]
    return lines


def read_file(repo, path):
    """A file of the source under analysis: at --at when given, else from the working tree."""
    if AT:
        proc = subprocess.run(["git", "-C", repo, "show", f"{AT}:{path}"], capture_output=True)
        if proc.returncode:
            raise OSError(proc.stderr.decode("utf-8", "replace").strip())
        return proc.stdout.decode("utf-8", "replace")
    with open(os.path.join(repo, path), encoding="utf-8", errors="replace") as f:
        return f.read()


def file_exists(repo, path):
    if AT:
        return subprocess.run(["git", "-C", repo, "cat-file", "-e", f"{AT}:{path}"],
                              capture_output=True).returncode == 0
    return os.path.isfile(os.path.join(repo, path))


# ---- commits ------------------------------------------------------------------------


def parse_date(value):
    """Epoch seconds of an ISO date or date-time; a bare date means the end of that day (UTC)."""
    value = value.strip().replace("Z", "+00:00")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        value += "T23:59:59+00:00"
    moment = datetime.datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return int(moment.timestamp())


def fix_cutoff(repo, keys, commits, window=48 * 3600):
    """When the fix landed: see --print-cutoff. Returns None when no commit is found."""
    found = list(commits)
    for key in keys:
        found += git(repo, "log", "--all", "--format=%H", f"--grep={key}\\b", "-E").split()
    landed = {}
    for sha in dict.fromkeys(s for s in found if has_parent(repo, s)):
        diff = git(repo, "show", "--format=", sha)
        pid = subprocess.run(["git", "-C", repo, "patch-id", "--stable"], input=diff, encoding="utf-8", errors="replace",
                             capture_output=True, text=True).stdout.split()
        pid = pid[0] if pid else sha
        when = committed(repo, sha)
        if pid not in landed or when < landed[pid][0]:
            landed[pid] = (when, sha)
    if not landed:
        return None
    first = min(when for when, _ in landed.values())
    fix = sorted(v for v in landed.values() if v[0] - first <= window)

    def contains_all(candidate):
        return all(subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", sha, candidate],
                                  capture_output=True).returncode == 0 for _, sha in fix)

    # Read the source at the commit that holds every fix commit (the tip of the pull
    # request); commits with equal dates are otherwise in no useful order.
    at = next((sha for _, sha in reversed(fix) if contains_all(sha)), fix[-1][1])
    return {
        "cutoff": git(repo, "show", "-s", "--format=%cI", at).strip(),
        "at": at,
        "commits": [git(repo, "show", "-s", "--format=%h %cs %s", sha).strip() for _, sha in fix],
        "rule": "first landing of the earliest patch with the key, and of every patch that "
                "landed within 48 hours of it; read the source at 'at'",
    }


def has_parent(repo, sha):
    """False for a root, and for the boundary of a shallow clone (source.py fetches with
    depth 2), whose diff would be the whole tree."""
    return len(git(repo, "rev-list", "--parents", "-n", "1", sha).split()) > 1


def committed(repo, sha):
    return int(git(repo, "show", "-s", "--format=%ct", sha).strip() or 0)


def find_commits(repo, keys, commits, until=None):
    found = list(commits)
    for key in keys:
        bound = [f"--until={until}"] if until else []
        out = git(repo, "log", "--all", *bound, "--format=%H", f"--grep={key}\\b", "-E")
        found += out.split()
    if until:
        limit = parse_date(until)
        found = [sha for sha in found if committed(repo, sha) <= limit]
    by_patch = collections.OrderedDict()
    for sha in found:
        if not sha or not has_parent(repo, sha):
            continue
        diff = git(repo, "show", "--format=", sha)
        pid = subprocess.run(
            ["git", "-C", repo, "patch-id", "--stable"], input=diff, capture_output=True, text=True, encoding="utf-8", errors="replace"
        ).stdout.split()
        pid = pid[0] if pid else sha
        by_patch.setdefault(pid, []).append(sha)
    result = []
    for shas in by_patch.values():
        shas.sort(key=lambda s: git(repo, "show", "-s", "--format=%ct", s).strip())
        sha = shas[0]
        subject = git(repo, "show", "-s", "--format=%h %cs %an: %s", sha).strip()
        # Any copy counts: a hotfix build carries the fix as a cherry-pick with its own id.
        in_head = any(subprocess.run(
            ["git", "-C", repo, "merge-base", "--is-ancestor", copy, AT or "HEAD"], capture_output=True
        ).returncode == 0 for copy in shas)
        if not in_head and git(repo, "rev-parse", "--is-shallow-repository").strip() == "true":
            in_head = None  # a shallow source has no history to tell: the hotfix's fixed-issues decide
        branches = set()
        for s in ([] if until else shas):
            branches.update(
                b.strip().lstrip("* ")
                for b in git(repo, "branch", "-a", "--contains", s).splitlines()
                if b.strip()
            )
        result.append(
            {"sha": sha, "subject": subject, "copies": shas, "in_head": in_head, "branches": sorted(branches)[:12]}
        )
    return result


# ---- diff parsing -------------------------------------------------------------------


def parse_diff(text):
    files = []
    current = None
    new_line = 0
    for line in text.splitlines():
        if line.startswith("diff --git "):
            current = {"path": None, "old": None, "added": [], "removed": [], "lines": []}
            files.append(current)
        elif current is None:
            continue
        elif line.startswith("--- "):
            current["old"] = None if line[4:] == "/dev/null" else line[6:]
        elif line.startswith("+++ "):
            current["path"] = current["old"] if line[4:] == "/dev/null" else line[6:]
            current["deleted"] = line[4:] == "/dev/null"
        elif line.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", line)
            new_line = int(m.group(1)) if m else 0
        elif line.startswith("+"):
            current["added"].append(line[1:])
            current["lines"].append(new_line)
            new_line += 1
        elif line.startswith("-"):
            current["removed"].append(line[1:])
            current["lines"].append(new_line)
        else:
            new_line += 1
    return [f for f in files if f["path"]]


def layer(path):
    p = path.lower()
    if re.search(r"/(test|testintegration|testfunctional)/|-test/|-test-util/|test-util/", p):
        return "test"
    if p.endswith((".jsp", ".jspf", ".js", ".jsx", ".ts", ".tsx", ".scss", ".css", ".ftl", ".vm", ".soy")) or re.search(
        r"-web/|-taglib/|/taglib/|portal-web/|mvcactioncommand|mvcrendercommand|mvcresourcecommand|displaycontext|servlet|filter|portlet\.java",
        p,
    ):
        return "web"
    if re.search(r"persistence|finderimpl|modelimpl|/upgrade/|\.sql$|service\.xml$", p):
        return "persistence"
    if re.search(r"-api/|portal-kernel/|/kernel/", p):
        return "api"
    if re.search(r"-service/|-impl/|portal-impl/", p):
        return "service"
    return "other"


def java_class(path):
    m = re.search(r"/(?:src(?:/main/java)?|java)/((?:[\w$]+/)+[\w$]+)\.java$", path)
    return m.group(1).replace("/", ".") if m else None


def jsp_resource(path):
    m = re.search(r"(?:META-INF/resources|docroot)(/.+\.jspf?)$", path)
    return m.group(1) if m else None


def bundle_name(repo, path):
    """Bundle-SymbolicName of the module holding path (from its bnd.bnd), or None."""
    d = os.path.dirname(path)
    while d:
        bnd = d + "/bnd.bnd"
        if file_exists(repo, bnd):
            m = re.search(r"^Bundle-SymbolicName:\s*(\S+)", read_file(repo, bnd), re.M)
            return m.group(1) if m else None
        d = os.path.dirname(d)
    return None


def method_spans(text):
    lines = text.split("\n")
    decls = []
    for i, line in enumerate(lines, 1):
        m = METHOD_DECL.match(line)
        if not m or m.group(2) in NOT_METHOD:
            continue
        if len(m.group(1)) == 2 and not re.match(r"\t\t(public|protected|private|static)", line):
            continue
        if line.rstrip().endswith(";"):
            continue
        visibility = re.match(r"\t+(public|protected|private)?", line).group(1) or "package"
        decls.append([i, m.group(2), visibility, "static" in line.split("(")[0]])
    spans = []
    for n, (start, name, vis, static) in enumerate(decls):
        end = decls[n + 1][0] - 1 if n + 1 < len(decls) else len(lines)
        spans.append({"name": name, "start": start, "end": end, "visibility": vis, "static": static,
                      "body": "\n".join(lines[start:end])})
    return spans


def changed_methods(repo, sha, f):
    text = git(repo, "show", f"{sha}:{f['path']}")
    spans = method_spans(text)
    hit = []
    for ln in f["lines"]:
        for s in spans:
            if s["start"] <= ln <= s["end"] and s["name"] not in hit:
                hit.append(s["name"])
    # private methods: walk up to the non-private methods of the class that call them
    reach = {}
    for name in hit:
        seen, frontier, entry = {name}, [name], []
        by_name = {s["name"]: s for s in spans}
        if by_name.get(name, {}).get("visibility") != "private":
            reach[name] = [name]
            continue
        while frontier:
            target = frontier.pop()
            for s in spans:
                if s["name"] in seen or not re.search(r"\b" + re.escape(target) + r"\(", s["body"]):
                    continue
                seen.add(s["name"])
                if s["visibility"] == "private":
                    frontier.append(s["name"])
                else:
                    entry.append(s["name"])
        reach[name] = sorted(set(entry))
    visibility = {s["name"]: s["visibility"] for s in spans}
    static = {s["name"]: s["static"] for s in spans}
    return hit, reach, visibility, static, text


# ---- entry points ---------------------------------------------------------------------


def servlet_mappings(repo, fqcn):
    result = []
    for hit in git_grep(repo, f"<servlet-class>{fqcn}</servlet-class>", fixed=True, files_only=True,
                        paths=["*.xml"]):
        text = read_file(repo, hit)
        for m in re.finditer(r"<servlet>\s*<servlet-name>([^<]+)</servlet-name>\s*<servlet-class>" + re.escape(fqcn), text):
            name = m.group(1)
            patterns = re.findall(
                r"<servlet-mapping>\s*<servlet-name>" + re.escape(name) + r"</servlet-name>\s*<url-pattern>([^<]+)</url-pattern>",
                text,
            )
            result.append(f"servlet `{name}` in {hit}: " + ", ".join(f"`{p}`" for p in patterns))
    return result


def component_properties(text):
    return sorted(set(COMPONENT_KEYS.findall(text)))


def jsp_includers(repo, resource):
    hits = git_grep(repo, resource, fixed=True)
    return [h for h in hits if not h.split(":", 1)[0].endswith(resource)][:40]


# ---- sibling sweep -------------------------------------------------------------------


CALL = re.compile(r"(?:\.|\b)([A-Za-z_]\w*)\s*\(")
IDENT = re.compile(r"\b([A-Za-z_]\w{3,})\b")
STRING = re.compile(r'"([^"\s]{4,})"')


def anchors_and_remedies(java_files):
    removed_calls, added_calls, removed_ids, added_ids = collections.Counter(), collections.Counter(), set(), set()
    for f in java_files:
        rem = "\n".join(l for l in f["removed"] if not l.strip().startswith(("import ", "//", "*")))
        add = "\n".join(l for l in f["added"] if not l.strip().startswith(("//", "*")))
        removed_calls.update(c for c in CALL.findall(rem) if c not in STOP_CALLS)
        added_calls.update(c for c in CALL.findall(add) if c not in STOP_CALLS)
        removed_ids |= set(IDENT.findall(rem)) | set(STRING.findall(rem))
        added_ids |= set(IDENT.findall(add)) | set(STRING.findall(add))
    anchors = [c for c in removed_calls if not c.startswith("_")]
    if not anchors:
        # pure additions: the calls the new code wraps are the anchors
        anchors = [c for c in added_calls if not c.startswith("_") and c in removed_ids | set(added_calls)]
    remedies = sorted(i for i in added_ids - removed_ids if i not in STOP_CALLS and not i.startswith("_")
                      and not re.fullmatch(r"[a-z]+", i))
    return sorted(set(anchors)), remedies


def sweep(repo, anchors, remedies, changed_paths, max_hits):
    remedy_re = re.compile("|".join(re.escape(r) for r in remedies)) if remedies else None
    results = []
    for anchor in anchors:
        files = git_grep(repo, r"\b" + anchor + r"\s*\(", files_only=True, paths=["*.java", "*.jsp", "*.jspf"])
        files = [f for f in files if f not in changed_paths]
        if not files:
            continue
        entry = {"anchor": anchor, "files": len(files), "unremedied": [], "remedied": 0, "skipped": False}
        if len(files) > max_hits:
            entry["skipped"] = True
            results.append(entry)
            continue
        for path in files:
            try:
                text = read_file(repo, path)
            except OSError:
                continue
            if remedy_re and remedy_re.search(text):
                entry["remedied"] += 1
                continue
            lines = [i for i, l in enumerate(text.split("\n"), 1) if re.search(r"\b" + anchor + r"\s*\(", l)]
            entry["unremedied"].append(f"{path}:{lines[0] if lines else 1}")
        results.append(entry)
    results.sort(key=lambda e: (e["skipped"], e["files"]))
    return results


# ---- report -------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=".")
    parser.add_argument("--key", action="append", default=[])
    parser.add_argument("--commit", action="append", default=[])
    parser.add_argument("--anchor", action="append", default=[], help="call name the bug pattern uses")
    parser.add_argument("--remedy", action="append", default=[], help="identifier the fix introduces")
    parser.add_argument("--max-hits", type=int, default=150, help="skip anchors used in more files")
    parser.add_argument("--max-remedy-files", type=int, default=400, help="drop remedies used in more files")
    parser.add_argument("--until", help="ignore commits committed after this ISO date (blind mode)")
    parser.add_argument("--at", help="search the tree at this revision, not the working tree (blind mode)")
    parser.add_argument("--print-cutoff", action="store_true", help="print when the fix landed, as JSON, and exit")
    parser.add_argument("--out")
    parser.add_argument("--json")
    args = parser.parse_args()
    repo = os.path.abspath(args.repo)

    if args.print_cutoff:
        cutoff = fix_cutoff(repo, args.key, args.commit)
        if not cutoff:
            sys.exit("No commits found for " + " ".join(args.key + args.commit))
        print(json.dumps(cutoff, indent=2))
        return

    global AT
    if args.at:
        AT = git(repo, "rev-parse", "--verify", args.at + "^{commit}", check=True).strip()

    commits = find_commits(repo, args.key, args.commit, args.until)
    if not commits:
        sys.exit("No commits found for " + " ".join(args.key + args.commit))

    files = []
    for c in commits:
        for f in parse_diff(git(repo, "show", "--format=", c["sha"])):
            f["sha"] = c["sha"]
            f["layer"] = layer(f["path"])
            files.append(f)

    main_files = [f for f in files if f["layer"] != "test"]
    md = ["# Fix Analysis", ""]
    if args.until or AT:
        md += [f"Blind analysis: commits after {args.until or '(no limit)'} ignored; source read at "
               f"`{AT[:13] if AT else 'the working tree'}`.", ""]
    md += ["## Commits", ""]
    where = f"`{AT[:13]}`" if AT else "checked-out HEAD"
    for c in commits:
        on = "" if args.until else f"; on: {', '.join(c['branches']) or '(no branch)'}"
        held = {True: "yes", False: "no"}.get(c["in_head"], "unknown (shallow source: check the hotfix's fixed-issues)")
        md.append(f"- `{c['subject']}`; in {where}: **{held}**{on}")
    md += ["", "## Changed Files", ""]
    for f in sorted(files, key=lambda f: (f["layer"], f["path"])):
        md.append(f"- [{f['layer']}] `{f['path']}` (+{len(f['added'])} -{len(f['removed'])})")

    report = {"until": args.until, "at": AT, "commits": commits, "classes": [], "jsps": [], "methods": {}, "entry_points": [],
              "callers": {}, "siblings": []}

    md += ["", "## Changed Methods and Entry Points", ""]
    callers_md = []
    for f in main_files:
        path = f["path"]
        if path.endswith(".java") and not f.get("deleted"):
            fqcn = java_class(path)
            simple = fqcn.rsplit(".", 1)[-1] if fqcn else os.path.basename(path)[:-5]
            if fqcn:
                report["classes"].append(fqcn)
            hit, reach, visibility, static, text = changed_methods(repo, f["sha"], f)
            md.append(f"### `{fqcn or path}`")
            for name in hit:
                entries = reach.get(name, [])
                via = "" if entries == [name] else f" ← reached from {', '.join(f'`{e}`' for e in entries) or '(no non-private caller found)'}"
                md.append(f"- changed `{name}` ({visibility.get(name)}){via}")
            report["methods"][fqcn or path] = {n: reach.get(n, []) for n in hit}
            eps = servlet_mappings(repo, fqcn) if fqcn else []
            props = component_properties(text)
            if props:
                eps.append("component properties: " + ", ".join(f"`{p}`" for p in props))
            if re.search(r"@Path\(", text):
                eps.append("JAX-RS resource (`@Path`): find the operation in the module's rest-openapi.yaml")
            for e in eps:
                md.append(f"- entry point: {e}")
            report["entry_points"] += eps
            md.append("")

            public = sorted({e for n in hit for e in reach.get(n, []) if visibility.get(e) != "private"})
            users = git_grep(repo, simple, words=True, files_only=True, paths=["*.java", "*.jsp", "*.jspf", "*.ftl"])
            users = [u for u in users if u != path]
            for m in public:
                lines = []
                for u in users:
                    for h in git_grep(repo, r"\b" + m + r"\s*\(", paths=[u]):
                        lines.append(h.split(":", 2)[0] + ":" + h.split(":", 2)[1])
                if m in ("service", "doGet", "doPost", "processAction", "render", "serveResource",
                         "doProcessAction", "doRender", "doServeResource", "doFilter", "processFilter"):
                    lines = lines or ["(container callback: reached through the entry points above)"]
                report["callers"][f"{simple}.{m}"] = lines
                shown = lines[:25] + ([f"... {len(lines) - 25} more"] if len(lines) > 25 else [])
                callers_md.append(f"### `{simple}.{m}` ({len(lines)} call sites in main source)")
                callers_md += [f"- {l}" for l in shown] or ["- none found outside the class"]
                callers_md.append("")
        jsp = jsp_resource(path)
        if jsp:
            bsn = bundle_name(repo, path)
            report["jsps"].append(f"{bsn}:{jsp}" if bsn else jsp)
            inc = jsp_includers(repo, jsp)
            md.append(f"### `{jsp}`")
            md += [f"- included/referenced by {h.split(':', 2)[0]}:{h.split(':', 2)[1]}" for h in inc] or ["- no includer found (rendered directly by its portlet)"]
            md.append("")
    md += ["## Callers (Blast Radius)", ""] + (callers_md or ["(no non-private Java methods changed)", ""])

    anchors, remedies = anchors_and_remedies([f for f in main_files if f["path"].endswith(".java")])
    anchors = args.anchor or anchors
    if not args.remedy:
        # A remedy must be specific: drop local-variable names and identifiers used everywhere
        # (ParamUtil, httpServletRequest), which would mark every file as already fixed.
        kept = []
        for r in remedies:
            if r[0].islower() and not re.search(r"[A-Z]", r[1:]) :
                continue
            if r[0].islower() and r not in "\n".join(l for f in main_files for l in f["added"] if '"' in l):
                continue
            if len(git_grep(repo, r, fixed=True, words=True, files_only=True, paths=["*.java"])) > args.max_remedy_files:
                continue
            kept.append(r)
        remedies = kept
    else:
        remedies = args.remedy
    changed_paths = {f["path"] for f in files}
    siblings = sweep(repo, anchors, remedies, changed_paths, args.max_hits)
    report["siblings"] = siblings
    report["anchors"], report["remedies"] = anchors, remedies
    md += ["## Sibling Candidates", "",
           f"Anchors (calls the fix touched): {', '.join(f'`{a}`' for a in anchors) or '(none)'}",
           f"Remedies (identifiers the fix introduced): {', '.join(f'`{r}`' for r in remedies) or '(none)'}",
           "A candidate calls an anchor and contains no remedy. Read each before scripting it: "
           "the remedy may live in a caller. Rerun with --anchor/--remedy to sharpen.", ""]
    for s in siblings:
        if s["skipped"]:
            md.append(f"- `{s['anchor']}`: {s['files']} files, too common (raise --max-hits or pass a sharper --anchor)")
            continue
        md.append(f"### `{s['anchor']}`: {len(s['unremedied'])} candidates, {s['remedied']} already have a remedy")
        md += [f"- {u}" for u in s["unremedied"][:40]]
        if len(s["unremedied"]) > 40:
            md.append(f"- ... {len(s['unremedied']) - 40} more")
        md.append("")

    text = "\n".join(md).rstrip() + "\n"
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        open(args.out, "w", encoding="utf-8").write(text)
        print(f"wrote {args.out}")
    else:
        print(text)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        json.dump(report, open(args.json, "w", encoding="utf-8"), indent=2)
        print(f"wrote {args.json}")


if __name__ == "__main__":
    main()
