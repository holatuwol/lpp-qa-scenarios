#!/usr/bin/env python3
"""Run scenario scripts against a Liferay portal, one at a time.

Usage:
    run.py [--url URL] [--user EMAIL] [--password PW] [--virtual-host HOST] [--timeout S] [--no-log]
           SCRIPT_OR_DIR [...]

--url, --user, --password: the default instance, whose script console runs the Groovy.
--virtual-host HOST (default LIFERAY_VIRTUAL_HOST): run the scenarios in that portal instance
(HOST always ends in .localhost; create it with instance.py ensure). REST, JSON-WS, @@FETCH and
the browser then use http://HOST:<port of --url> as its admin (LIFERAY_INSTANCE_USER, else
test@HOST; LIFERAY_INSTANCE_PASSWORD, else test), and every Groovy script gets the bindings
VIRTUAL_HOST and INSTANCE_USER, to switch to that company (assets/template.groovy).

Script types, by extension:
    .groovy  posted to the Server Administration script console
    .py      run with python3 -I; `import liferay` works (scripts/liferay.py)
    .mjs     run with node; the Playwright helper is at process.env.LR_BROWSER_LIB
A directory runs every reproduce.* and related-*.* in it, sorted. Files named
*.part.* are helpers that other scripts load, and are never run directly.

For every script the runner:
  - prints its output, and saves it to <script>.out.txt
  - for each "@@FETCH <path>" line, GETs the page with the admin session and saves
    it to <script>.fetch/<n>.html ("@@FETCHED <status> <bytes> <file> <path>")
  - unless --no-log, prints the ERROR/WARN entries the portal logged while the
    script ran ("@@LOG <n> new entries", saved to <script>.portal-log.txt)
  - prints "@@VERDICT <script> <VERDICT>" (MISSING when no @@RESULT was printed)

With --label NAME, results go to <script dir>/runs/NAME/: per script <name>.json
(verdict, checks, normalized log/console/network signatures, per run), its output
and log files, and ENV.json (portal version, installed patches as System Administration shows them, the issues
each installed hotfix fixes (hotfix.py), whether the fix keys in FIX.json are among them, and fingerprints
of the classes and JSPs listed in <script dir>/FIX.json). compare.py diffs two
labels. --repeat N runs every script N times, to tell flaky from stable results.
Every run also writes a trace next to its output (<name>[.N].trace.jsonl): the
requests the script made, through any channel, with their status and who made them,
snapshots of the Publications state, and the checks (see traces.py; missed.py reads it).

--cleanup sets what scripts do with the data they create (LR_CLEANUP for .py and
.mjs, CLEANUP_MODE for .groovy). Kept data is listed in <script dir>/KEPT.tsv;
cleanup.py removes it later.

After the run, the SCENARIOS.md of each ticket that ran and the root one are
rewritten with the latest results (summarize.py; "@@SUMMARIZED <file>").

Before the scripts run, the runtime they import (liferay.py, traces.py, browser/lr.mjs), the
tools to create an instance, remove kept data, browse the folder and set up the browser
(instance.py, cleanup.py, serve.py with caddy/, setup_browser.py), a package.json pinning
playwright-core to the skill's version with a .gitignore for node_modules/, and
node_modules/playwright-core itself when setup_browser.py has installed it in the skill, are
copied to <journeys>/lib/ ("@@RUNTIME <dir>"), <journeys> being the nearest folder
named journeys above each script, so the scripts also run without the skill:
python3 -I qa/journeys/<KEY>/<script>.py. --copy-runtime DIR only copies it to DIR/lib.

Exit code 5 means a person has to act on the portal first ("@@STOP <what and why>"): the
portal put a screen between sign-in and everything else (a password change, terms of
use, a reminder question, email verification). Stop, and tell the user: never complete
or work around that screen yourself. The runner stops at the first script that prints @@STOP.

Exit codes: 0 every script ran, 1 a script raised an error or gave no verdict,
2 the portal could not be reached or sign-in failed, 3 the script console is
disabled, 4 a browser script could not start (run setup_browser.py).
Standard library only.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shutil  # noqa: E402

import hotfix  # noqa: E402
import liferay  # noqa: E402
import summarize  # noqa: E402
import traces  # noqa: E402

TOUCHED = []  # ticket folders whose scripts ran: their summaries are refreshed at the end

RUNNABLE = (".groovy", ".py", ".mjs")


RUNTIME = (
    "liferay.py", "traces.py", "instance.py", "cleanup.py", "serve.py", "setup_browser.py",
    os.path.join("browser", "lr.mjs"),
)

RUNTIME_README = """# Runtime of the scenario scripts

Copied here by the lpp-qa-scenarios skill (run.py) before every run, from its
scripts/ folder: do not edit, the next run overwrites it. It lets the scripts in
qa/journeys/<KEY>/ run without the skill:

    python3 -I qa/journeys/<KEY>/<script>.py

Each .py script finds this folder by walking up from its own folder. Set the portal
with environment variables (defaults in brackets):

    LIFERAY_URL [http://localhost:8080]    the main instance: its script console runs the Groovy
    LIFERAY_USER [test@liferay.com], LIFERAY_PASSWORD [test]
    LIFERAY_VIRTUAL_HOST [none]            run in that portal instance (<name>.localhost)
    LIFERAY_INSTANCE_USER [test@<host>], LIFERAY_INSTANCE_PASSWORD [test]
    LR_CLEANUP [keep]                      keep | on-pass | always: what happens to the test data

If a script prints a line starting with @@STOP (exit code 5), the portal wants a person to
act before anyone can sign in: change the admin's password, accept the terms of use, set
a reminder question or verify an email address. Stop there and tell the user. Do not
complete that screen, change the password, edit the database or the portal's properties,
or work around it in any other way; run the script again once the user has dealt with it.

A password change for the admin often comes from the portal's embedded Hypersonic
database. Consider an actual database instead (MySQL, PostgreSQL, MariaDB, SQL Server or
DB2; in Liferay Environment Composer, enable one in gradle.properties, such as
lr.docker.environment.service.enabled[mysql]=true).

Run this way, a script prints its checks and its @@RESULT line, but the run is not
recorded: no trace, portal log, labelled results or KEPT.tsv (that is the skill's
run.py).

Three of the skill's tools are copied here too:

    python3 -I qa/journeys/lib/instance.py ensure <name>    # create <name>.localhost (list; delete <name> --yes)
    python3 -I qa/journeys/lib/cleanup.py --key <KEY>       # list a ticket's kept test data; add --yes to delete it
    python3 -I qa/journeys/lib/cleanup.py --run-id <id>     # one run (the run=<id> its output starts with)
    python3 -I qa/journeys/lib/serve.py                     # browse qa/journeys, Markdown rendered; --status, --stop

Scripts keep their test data by default; cleanup.py finds it by the run id in names, in
the instance LIFERAY_VIRTUAL_HOST (or --virtual-host) names.

serve.py serves qa/journeys read-only on 127.0.0.1 (port 8090, or the next free one) with
a local caddy binary, or else the caddy:2 Docker image, and prints "@@SERVE <url>". Start
it only when someone asks to browse the reports: it starts a server (often a Docker
container) on their machine. Stop it with --stop.

Browser parts (.mjs) need playwright-core and the Chromium build it expects. Nothing has
to be installed by hand: the first time a browser part runs, browser/lr.mjs runs
setup_browser.py, which installs playwright-core at the version package.json pins into
node_modules/ here (npm, from the npm registry) and downloads that Chromium build (several
hundred MB on disk, from Playwright's servers, into ~/.cache/ms-playwright, or %LOCALAPPDATA%\\ms-playwright
on Windows; once per machine). It prints "@@SETUP ..." lines while it does. It needs Node.js
with npm, and Python 3. node_modules/ is not committed (.gitignore here). To set up ahead
of time, or to see what is wrong:

    python3 -I qa/journeys/lib/setup_browser.py          # BROWSER_READY, or what to do
    python3 -I qa/journeys/lib/setup_browser.py --check  # report only

LR_NO_AUTO_INSTALL=1 stops the automatic install (the part then fails with exit code 4).
When this playwright-core is older than the OS (an Ubuntu release it does not list), the
download is retried as the newest Ubuntu it supports (PLAYWRIGHT_HOST_PLATFORM_OVERRIDE,
recorded in node_modules/.lr-host-platform for later runs).
On Linux, Chromium can also need system libraries; setup_browser.py then names the
command (install-deps, needs root): ask the user before running it.
"""


def stop(e):
    """A person has to act on the portal first: print the instruction where every reader sees it."""
    print(f"@@STOP {e}", flush=True)
    print(f"@@STOP {e}", file=sys.stderr)
    return liferay.SignInBlocked.EXIT_CODE


def journeys_root(path):
    """The nearest folder named journeys above path (qa/journeys), or None."""
    folder = os.path.dirname(os.path.abspath(path))
    while folder != os.path.dirname(folder):
        if os.path.basename(folder) == "journeys":
            return folder
        folder = os.path.dirname(folder)
    return None


def copy_runtime(root):
    """Copy the runtime the scripts import to <root>/lib, replacing older copies."""
    lib = os.path.join(root, "lib")
    for name in RUNTIME:
        target = os.path.join(lib, name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.join(liferay.SCRIPTS_DIR, name), target)
    # serve.py's Caddy config, which it looks for next to itself.
    caddy = os.path.join(lib, "caddy")
    shutil.rmtree(caddy, ignore_errors=True)
    shutil.copytree(os.path.join(liferay.SKILL_DIR, "assets", "caddy"), caddy)
    copy_playwright(lib)
    with open(os.path.join(lib, "README.md"), "w", encoding="utf-8") as f:
        f.write(RUNTIME_README)
    print(f"@@RUNTIME {lib}")


def package_version(folder):
    try:
        with open(os.path.join(folder, "package.json"), encoding="utf-8") as f:
            return json.load(f).get("version")
    except (OSError, ValueError):
        return None


def write_if_changed(path, text):
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except OSError:
        pass
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def copy_playwright(lib):
    """Pin the skill's playwright-core in <lib>/package.json (committed; setup_browser.py
    installs it on first browser use in a clone), ignore <lib>/node_modules, and copy the
    skill's playwright-core there when its version differs, so this machine needs no
    download. Chromium is not copied: Playwright keeps it per machine."""
    write_if_changed(os.path.join(lib, ".gitignore"), "node_modules/\n")
    source = os.path.join(liferay.SKILL_DIR, "node_modules", "playwright-core")
    version = package_version(source)
    if not version:
        print("@@RUNTIME_NOTE playwright-core is not installed in the skill (setup_browser.py): "
              "package.json and node_modules left as they are")
        return
    write_if_changed(os.path.join(lib, "package.json"), json.dumps({
        "private": True,
        "description": "Runtime of the qa/journeys scenario scripts. Browser parts install these "
                       "on first use (setup_browser.py); node_modules is not committed.",
        "dependencies": {"playwright-core": version},
    }, indent=2) + "\n")
    target = os.path.join(lib, "node_modules", "playwright-core")
    if package_version(target) == version:
        return
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target)
    print(f"@@RUNTIME_PLAYWRIGHT {version} {target}")


def natural(name):
    """related-9 before related-10 before related-100."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def expand(targets):
    for target in targets:
        if os.path.isdir(target):
            names = sorted(os.listdir(target), key=natural)
            for name in names:
                if ".part." in name or not name.endswith(RUNNABLE):
                    continue
                if name.startswith(("reproduce.", "related-", "regression-", "baseline-")):
                    yield os.path.join(target, name)
        else:
            yield target


def run_groovy(portal, path):
    with open(path, encoding="utf-8") as f:
        ok, text = portal.groovy(f.read(), bindings={"CLEANUP_MODE": liferay.cleanup_mode()})
    return (0 if ok else 1), text


def run_python(portal, path, timeout):
    bootstrap = (
        "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
        "sys.argv = sys.argv[2:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    env = liferay.browser_env(portal, os.path.splitext(path)[0] + ".artifacts")
    proc = subprocess.run(
        [sys.executable, "-I", "-c", bootstrap, liferay.SCRIPTS_DIR, os.path.abspath(path)],
        env=env, capture_output=True, text=True, timeout=timeout,
        cwd=os.path.dirname(os.path.abspath(path)),
    )
    return proc.returncode, proc.stdout + proc.stderr


def run_node(portal, path, timeout):
    env = liferay.browser_env(portal, os.path.splitext(path)[0] + ".artifacts")
    proc = subprocess.run(
        ["node", os.path.abspath(path)], env=env, capture_output=True, text=True,
        timeout=timeout, cwd=os.path.dirname(os.path.abspath(path)),
    )
    return proc.returncode, proc.stdout + proc.stderr


PART_REF = re.compile(r"""["']([\w.-]+\.part\.(?:groovy|mjs|py))["']""")


def script_files(path):
    """{file name: sha256[:12]} of the script and the *.part.* helpers it uses, followed
    through the helpers that name other helpers. Helpers it does not name are left out,
    so adding a helper for another script does not look like an edit to this one."""
    folder = os.path.dirname(os.path.abspath(path))
    files, todo = {}, [os.path.basename(path)]
    while todo:
        name = todo.pop()
        full = os.path.join(folder, name)
        if name in files or not os.path.isfile(full):
            continue
        with open(full, "rb") as f:
            data = f.read()
        files[name] = hashlib.sha256(data).hexdigest()[:12]
        todo += PART_REF.findall(data.decode("utf-8", "replace"))
    return files


def script_sha(path):
    """One hash of script_files(path), to detect edits between labels."""
    digest = hashlib.sha256()
    for name, sha in sorted(script_files(path).items()):
        digest.update(f"{name}\0{sha}\n".encode())
    return digest.hexdigest()[:12]


def run_once(portal, path, args):
    """Run one script once. Returns (code, text, log_entries); raises on portal problems."""
    mark = None if args.no_log else portal.log_mark()
    if path.endswith(".groovy"):
        code, text = run_groovy(portal, path)
    elif path.endswith(".py"):
        code, text = run_python(portal, path, args.timeout)
    else:
        code, text = run_node(portal, path, args.timeout)
    text = text.rstrip()
    print(text, flush=True)

    fetches = re.findall(r"^@@FETCH\s+(\S+)", text, re.M)
    if fetches:
        fetch_dir = path + ".fetch"
        os.makedirs(fetch_dir, exist_ok=True)
        for n, target in enumerate(fetches, 1):
            fcode, body = portal.fetch(target)
            file = os.path.join(fetch_dir, f"{n}.html")
            with open(file, "wb") as f:
                f.write(body)
            line = f"@@FETCHED {fcode} {len(body)} {file} {target}"
            print(line)
            text += "\n" + line

    entries = []
    if not args.no_log:
        entries = portal.log_since(mark)
        heads = [e for e in entries if re.match(r"^\d{4}-", e)]
        print(f"@@LOG {len(heads)} new ERROR/WARN entries")
        for e in heads[:10]:
            print(f"   {e[:300]}")
    return code, text, entries


def record_kept(script_dir, name, text, url):
    """Append every "@@KEPT <run id> ..." line to <script dir>/KEPT.tsv, for cleanup.py."""
    kept = re.findall(r"^@@KEPT\s+(\S+)(.*)$", text, re.M)
    if not kept:
        return
    changed = "; ".join(c.strip() for c in re.findall(r"^@@CHANGED\s+(.*)$", text, re.M))
    path = os.path.join(script_dir, "KEPT.tsv")
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write("run_id\tscript\twhen\turl\tnote\n")
        for run_id, note in kept:
            note = note.strip() + (f" settings left changed: {changed}" if changed else "")
            f.write(f"{run_id}\t{name}\t{time.strftime('%Y-%m-%d %H:%M')}\t{url}\t{note}\n")
    print(f"@@KEPT_RECORDED {path}")


def record_env(portal, script_dir, label_dir):
    """Write ENV.json for a labelled run: portal facts, and fingerprints of the code FIX.json lists."""
    env_file = os.path.join(label_dir, "ENV.json")
    if os.path.exists(env_file):
        # A label names one portal version: warn when it is reused on another one.
        with open(env_file, encoding="utf-8") as f:
            old = (json.load(f).get("system_admin") or {})
        now = portal.server_admin_info()
        if "releaseInfo" in old and "releaseInfo" in now and (
                (old["releaseInfo"], old.get("patches")) != (now["releaseInfo"], now.get("patches"))):
            print(f"@@LABEL_MISMATCH {os.path.basename(label_dir)} was recorded on "
                  f"{old['releaseInfo']} {old.get('patches') or []}, this portal is "
                  f"{now['releaseInfo']} {now.get('patches') or []}: use a new label")
        return
    env = {"url": portal.url, "virtual_host": portal.virtual_host, "console_url": portal.console_url}
    try:
        env["portal"] = portal.info()
    except Exception as e:  # noqa: BLE001
        env["portal_error"] = str(e)[:300]
    env["system_admin"] = portal.server_admin_info()
    env["hotfixes"] = hotfix.installed(portal, env["system_admin"].get("patches"))
    fix_file = os.path.join(script_dir, "FIX.json")
    if os.path.isfile(fix_file):
        with open(fix_file, encoding="utf-8") as f:
            fix = json.load(f)
        env["fingerprints"] = portal.fingerprints(fix.get("classes", []), fix.get("jsps", []))
        keys = hotfix.fix_keys(fix)
        if keys:
            env["fix_keys"] = hotfix.key_status(env["hotfixes"], keys)
    with open(env_file, "w", encoding="utf-8") as f:
        json.dump(env, f, indent=2)


def main():
    url, user, password = liferay.env_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=url)
    parser.add_argument("--user", default=user)
    parser.add_argument("--password", default=password)
    parser.add_argument("--virtual-host", default=os.environ.get("LIFERAY_VIRTUAL_HOST", ""),
                        help="portal instance to run in (<name>.localhost); empty: the default instance")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--no-log", action="store_true")
    parser.add_argument("--label", help="record results under <script dir>/runs/<label>/ for compare.py")
    parser.add_argument("--repeat", type=int, default=1, help="run each script N times (flaky detection)")
    parser.add_argument("--cleanup", choices=liferay.CLEANUP_MODES, default=liferay.cleanup_mode(),
                        help="always: delete test data; on-pass: keep it unless the result is "
                             "NOT_REPRODUCED; keep: never delete (default: LR_CLEANUP, else keep)")
    parser.add_argument("--copy-runtime", metavar="DIR",
                        help="only copy the scripts' runtime to DIR/lib (DIR: qa/journeys), then exit")
    parser.add_argument("scripts", nargs="*")
    args = parser.parse_args()
    if args.copy_runtime:
        copy_runtime(args.copy_runtime)
        return 0
    if not args.scripts:
        parser.error("give scripts or folders to run")
    for root in sorted({r for r in (journeys_root(p) for p in expand(args.scripts)) if r}):
        copy_runtime(root)
    os.environ["LR_CLEANUP"] = args.cleanup
    try:
        args.virtual_host = liferay.normalize_virtual_host(args.virtual_host)
    except ValueError as e:
        parser.error(str(e))
    os.environ.update({"LIFERAY_URL": args.url, "LIFERAY_USER": args.user, "LIFERAY_PASSWORD": args.password,
                       "LIFERAY_VIRTUAL_HOST": args.virtual_host})

    portal = liferay.Portal(args.url, args.user, args.password, args.timeout, virtual_host=args.virtual_host)
    try:
        portal.login()
        portal.login_instance()
    except liferay.SignInBlocked as e:
        return stop(e)
    except liferay.PortalUnavailable as e:
        print(f"PORTAL_UNAVAILABLE: {e}", file=sys.stderr)
        return 2
    if portal.virtual_host:
        print(f"@@INSTANCE {portal.virtual_host} url={portal.url} admin={portal.user} "
              f"console={portal.console_url}", flush=True)

    status = 0
    for path in expand(args.scripts):
        if not path.endswith(RUNNABLE):
            print(f"skipped {path}: not a {', '.join(RUNNABLE)} file")
            continue
        script_dir, name = os.path.split(os.path.abspath(path))
        if script_dir not in TOUCHED:
            TOUCHED.append(script_dir)
        label_dir = os.path.join(script_dir, "runs", args.label) if args.label else None
        if label_dir:
            os.makedirs(label_dir, exist_ok=True)
            record_env(portal, script_dir, label_dir)
        runs = []
        for n in range(1, args.repeat + 1):
            print(f"===== {path}" + (f" (run {n}/{args.repeat})" if args.repeat > 1 else ""), flush=True)
            started = time.time()
            suffix = f".{n}" if args.repeat > 1 else ""
            out_base = os.path.join(label_dir, name + suffix) if label_dir else path
            trace_file = out_base + ".trace.jsonl"
            if os.path.exists(trace_file):
                os.remove(trace_file)
            os.environ[traces.ENV] = trace_file
            traces.write({"k": "start", "admin": portal.user, "script": name, "label": args.label,
                          "virtual_host": portal.virtual_host})
            traces.probe()
            try:
                code, text, entries = run_once(portal, path, args)
            except liferay.ConsoleDisabled as e:
                print(f"SCRIPT_CONSOLE_DISABLED: {e}", file=sys.stderr)
                return 3
            except liferay.SignInBlocked as e:
                return stop(e)
            except liferay.PortalUnavailable as e:
                print(f"PORTAL_UNAVAILABLE: {e}", file=sys.stderr)
                return 2
            except subprocess.TimeoutExpired:
                code, text, entries = 1, f"@@RESULT ERROR timed out after {args.timeout}s", []
            finally:
                traces.probe()
                os.environ.pop(traces.ENV, None)

            blocked = re.search(r"^@@STOP .*$", text, re.M)
            if blocked:
                print(blocked.group(0), file=sys.stderr)
                return liferay.SignInBlocked.EXIT_CODE
            results = re.findall(r"^@@RESULT\s+(\S+)\s*(.*)$", text, re.M)
            verdict, reason = results[-1] if results else ("MISSING", "")
            if path.endswith(".mjs") and code == 4:
                print("BROWSER_UNAVAILABLE: run setup_browser.py", file=sys.stderr)
                status = max(status, 4)
            elif code != 0 or verdict in ("MISSING", "ERROR"):
                print("===== SCRIPT_ERROR")
                status = max(status, 1)
            print(f"@@VERDICT {path} {verdict}", flush=True)

            record_kept(script_dir, name, text, portal.url)
            with open(out_base + ".out.txt", "w", encoding="utf-8") as f:
                f.write(text + "\n")
            if entries:
                with open(out_base + ".portal-log.txt", "w", encoding="utf-8") as f:
                    f.write("\n".join(entries) + "\n")
            console, net = liferay.side_signals(text)
            runs.append({
                "verdict": verdict,
                "reason": reason,
                "exit": code,
                "seconds": round(time.time() - started, 1),
                "checks": liferay.checks_of(text),
                "log": sorted({liferay.log_signature(e) for e in entries if re.match(r"^\d{4}-", e)}),
                "console": console,
                "net": net,
                "trace": os.path.basename(trace_file),
            })
        if label_dir:
            record = {"script": name, "label": args.label, "url": portal.url, "virtual_host": portal.virtual_host,
                      "sha": script_sha(path), "files": script_files(path), "runs": runs}
            with open(os.path.join(label_dir, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(record, f, indent=2)
    return status


if __name__ == "__main__":
    try:
        code = main()
    finally:
        # The latest results changed: rewrite the tickets' SCENARIOS.md and the root one.
        summarize.refresh_after(TOUCHED)
    sys.exit(code)
