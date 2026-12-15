#!/usr/bin/env python3
"""Report what the target portal offers, so the skill can choose channels.

Usage:
    probe_portal.py [--url URL] [--user EMAIL] [--password PW] [--virtual-host HOST] [--source DIR]

Prints one JSON object: portal version and build, the version and hotfixes shown on
Control Panel > System Administration, Groovy and Java versions, which
channels work (script console, headless REST with Basic auth, JSON-WS, browser),
the portal log location, the installed hotfixes' metadata (hotfix.py: the issues each
hotfix fixes, read through the script console from the hotfix archives), the commit the
running code was built from ("revision": the hotfix's build id and git-revision, else the
release tag; source.py checkout checks it out), and, with --source, the source checkout's branch, commit
and commit date, to compare with the portal version.
Exit codes: 0 probed, 2 the portal could not be reached or sign-in failed, 5 a person has
to act on the portal first ("stop" in the report, "@@STOP" on stderr: stop and tell the user).
Standard library only.
"""

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hotfix  # noqa: E402
import liferay  # noqa: E402


def git(source, *args):
    try:
        return subprocess.run(
            ["git", "-C", source, *args], capture_output=True, text=True, timeout=30
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def suggested_label(system_admin):
    """A run label naming the version and hotfixes, e.g. 2025.q1.14-hotfix-661."""
    release = system_admin.get("releaseInfo") or ""
    m = (re.search(r"\b(\d{4}\.Q\d+\.\d+)", release, re.I)
         or re.search(r"\b(7\.\d+\.\d+(?:\.\d+)?(?:\s*(?:GA|U)\d+)?)", release))
    version = re.sub(r"\s+", "", m.group(1)).lower() if m else "unknown"
    patches = [re.sub(r"[^a-z0-9.-]+", "-", p.lower()) for p in system_admin.get("patches") or []]
    return "-".join([version] + patches) if patches else version


def main():
    url, user, password = liferay.env_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=url)
    parser.add_argument("--user", default=user)
    parser.add_argument("--password", default=password)
    parser.add_argument("--virtual-host", default=None,
                        help="portal instance to probe (<name>.localhost; default LIFERAY_VIRTUAL_HOST)")
    parser.add_argument("--source", help="Liferay source checkout to compare against")
    args = parser.parse_args()

    portal = liferay.Portal(args.url, args.user, args.password, 120, virtual_host=args.virtual_host)
    report = {"url": portal.url, "local": liferay.is_local(portal.url), "channels": {}}
    if portal.virtual_host:
        report.update(virtual_host=portal.virtual_host, console_url=portal.console_url, instance_user=portal.user)

    try:
        portal.login()
        portal.login_instance()
    except liferay.SignInBlocked as e:
        report["stop"] = str(e)
        print(json.dumps(report, indent=2))
        print(f"@@STOP {e}", file=sys.stderr)
        return liferay.SignInBlocked.EXIT_CODE
    except liferay.PortalUnavailable as e:
        report["error"] = str(e)
        print(json.dumps(report, indent=2))
        return 2

    try:
        report["portal"] = portal.info()
        report["channels"]["groovy"] = True
    except liferay.ConsoleDisabled as e:
        report["channels"]["groovy"] = False
        report["groovy_error"] = str(e)
    except RuntimeError as e:
        report["channels"]["groovy"] = False
        report["groovy_error"] = str(e)[:300]

    # What Control Panel > System Administration shows: the version and hotfixes to
    # quote in reports. Read from the page, so it is recorded without the console too.
    report["system_admin"] = portal.server_admin_info()
    report["label"] = suggested_label(report["system_admin"])
    # Which issues the installed hotfixes fix: hotfix.json in the archives the patching
    # tool keeps, read by the portal itself. Its API does not expose the list.
    report["hotfixes"] = hotfix.installed(portal, report["system_admin"].get("patches"))
    # The commit the running code was built from: the hotfix's git-revision, else the
    # release tag. source.py checkout checks out exactly this.
    report["revision"] = hotfix.revision(report["hotfixes"], report["system_admin"].get("releaseInfo"),
                                         report["system_admin"].get("patches") or [])

    status, body = portal.rest("GET", "/o/headless-admin-user/v1.0/my-user-account")
    report["channels"]["headless"] = status == 200
    if status == 200 and isinstance(body, dict):
        report["user"] = {"id": body.get("id"), "email": body.get("emailAddress")}
    status, _ = portal.rest("GET", "/o/openapi/openapi.json", raw=True)
    report["openapi_index"] = "/o/openapi/openapi.json" if status == 200 else None

    status, _ = portal.jsonws("user/get-current-user")
    report["channels"]["jsonws"] = status == 200

    setup = os.path.join(liferay.SCRIPTS_DIR, "setup_browser.py")
    proc = subprocess.run(
        [sys.executable, "-I", setup, "--check"], capture_output=True, text=True, timeout=180
    )
    report["channels"]["browser"] = proc.returncode == 0
    report["browser"] = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""

    if args.source:
        report["source"] = {
            "path": os.path.abspath(args.source),
            "branch": git(args.source, "rev-parse", "--abbrev-ref", "HEAD"),
            "commit": git(args.source, "rev-parse", "--short", "HEAD"),
        }
        report["source"]["commit_date"] = git(args.source, "log", "-1", "--format=%cs")
        report["source"]["note"] = (
            "Compare with portal.releaseInfo: a master checkout is newer than any "
            "quarterly release, so APIs and fixes in source may be missing from the portal."
        )

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
