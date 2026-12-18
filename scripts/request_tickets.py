#!/usr/bin/env python3
"""Get Jira ticket exports through the user's own browser (their Jira sign-in), no token.

Usage:
    request_tickets.py fetch   [--jira URL] [--scenarios DIR] [--force] KEY [...]
    request_tickets.py urls    [--jira URL] [--scenarios DIR] [--open] [--force] KEY [...]
    request_tickets.py collect [--scenarios DIR] [--since-minutes N] [--downloads DIR ...] KEY [...]

fetch    Downloads each key not yet in --scenarios straight from the Jira REST API with
         the Jira session cookie (tenant.session.token) that Firefox keeps for the Jira
         host (firefox_cookies.py: Windows Firefox through WSL, then Linux Firefox;
         FIREFOX_PROFILE picks one profile), and writes <scenarios>/<KEY>.json. Prints
         one line per key: SAVED, ALREADY, NOT_FOUND (no such ticket, or this session
         cannot see it) or ERROR. Exit code 0 when every key is present, 1 otherwise,
         2 when Firefox has no valid Jira session (LOGIN: sign in to Jira in Firefox,
         wait ~15 seconds so it writes the session to disk, and run again). Only reads.
urls     Prints, for each key not yet in --scenarios, the REST URL that returns the
         ticket as JSON (the same format extract_tickets.py reads). With --open, also
         opens each URL in the default browser (Windows browser from WSL, xdg-open on
         Linux, open on macOS). The user saves each page (Ctrl+S) as JSON.
collect  Looks in the download folders for JSON files saved in the last N minutes
         (default 120), and copies each one whose "key" is a requested ticket to
         <scenarios>/<KEY>.json. Prints one line per key: SAVED, ALREADY, LOGIN (the
         browser saved a sign-in or error page, not the ticket), or MISSING.
         Exit code 0 when every key is present, 1 otherwise.

Download folders: --downloads, else JIRA_DOWNLOADS (colon-separated), else ~/Downloads
and every /mnt/c/Users/*/Downloads (WSL). The Jira site: --jira, else JIRA_URL, else
https://liferay.atlassian.net. Standard library only.
"""

import argparse
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from firefox_cookies import get_firefox_cookies

FIELDS_EXPAND = "renderedFields,names"
KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


def ticket_url(jira, key):
    return f"{jira.rstrip('/')}/rest/api/3/issue/{key}?expand={FIELDS_EXPAND}"


def open_url(url):
    if shutil.which("explorer.exe"):
        # WSL: explorer.exe hands a URL to the Windows default browser (it exits 1 even on success).
        subprocess.run(["explorer.exe", url], capture_output=True)
        return True
    for opener in ("wslview", "xdg-open", "open"):
        if shutil.which(opener) and (opener != "open" or platform.system() == "Darwin"):
            return subprocess.run([opener, url], capture_output=True).returncode == 0
    return False


def download_dirs(explicit):
    if explicit:
        return explicit
    if os.environ.get("JIRA_DOWNLOADS"):
        return os.environ["JIRA_DOWNLOADS"].split(":")
    dirs = [os.path.expanduser("~/Downloads")]
    for d in glob.glob("/mnt/c/Users/*/Downloads"):
        if os.path.basename(os.path.dirname(d)) not in ("Default", "Default User", "Public", "All Users"):
            dirs.append(d)
    return [d for d in dirs if os.path.isdir(d)]


def existing(scenarios, key):
    path = os.path.join(scenarios, f"{key}.json")
    return path if os.path.isfile(path) else None


def read_issue(path):
    """Return (key, issue) for a Jira issue JSON file, (None, reason) otherwise."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None, "login" if re.search(r"<html|log in|sign in", text[:5000], re.I) else "not json"
    if isinstance(data, dict) and data.get("key") and data.get("fields") is not None:
        return data["key"].upper(), data
    if isinstance(data, dict) and (data.get("errorMessages") or data.get("errors")):
        return None, "login"
    return None, "not an issue"


def cmd_urls(args):
    for key in args.keys:
        if existing(args.scenarios, key) and not args.force:
            print(f"ALREADY\t{key}\t{existing(args.scenarios, key)}")
            continue
        url = ticket_url(args.jira, key)
        print(f"URL\t{key}\t{url}")
        if args.open and not open_url(url):
            print(f"NO_BROWSER\t{key}\topen the URL by hand")
    return 0


EXIT_LOGIN_REQUIRED = 2


def cmd_fetch(args):
    host = re.sub(r"^https?://", "", args.jira.rstrip("/")).split("/")[0]
    wanted = [k for k in args.keys if args.force or not existing(args.scenarios, k)]
    for key in args.keys:
        if key not in wanted:
            print(f"ALREADY\t{key}\t{existing(args.scenarios, key)}")
    if not wanted:
        return 0
    cookies = get_firefox_cookies(host, ["tenant.session.token"])
    if cookies is None:
        print(f"LOGIN\tno Firefox profile has a {host} session: sign in to {args.jira} in Firefox, wait ~15 seconds, then run this again")
        return EXIT_LOGIN_REQUIRED

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    os.makedirs(args.scenarios, exist_ok=True)
    missing = 0
    for key in wanted:
        request = urllib.request.Request(ticket_url(args.jira, key), headers={
            "Accept": "application/json",
            "Cookie": "; ".join(f"{n}={v}" for n, v in cookies.items()),
        })
        try:
            with opener.open(request, timeout=60) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403) or 300 <= e.code < 400:
                print(f"LOGIN\tJira returned {e.code}, the Firefox session has expired: sign in to {args.jira} in Firefox, wait ~15 seconds, then run this again")
                return EXIT_LOGIN_REQUIRED
            missing += 1
            print(f"NOT_FOUND\t{key}\tJira returned {e.code}" if e.code == 404 else f"ERROR\t{key}\tJira returned {e.code}")
            continue
        except (urllib.error.URLError, OSError) as e:
            missing += 1
            print(f"ERROR\t{key}\t{e}")
            continue
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            print(f"LOGIN\tJira did not return JSON for {key}, the Firefox session has expired: sign in to {args.jira} in Firefox, wait ~15 seconds, then run this again")
            return EXIT_LOGIN_REQUIRED
        if not (isinstance(data, dict) and data.get("key") and data.get("fields") is not None):
            missing += 1
            print(f"ERROR\t{key}\tnot an issue: {body[:200]}")
            continue
        target = os.path.join(args.scenarios, f"{key}.json")
        with open(target, "w", encoding="utf-8") as f:
            f.write(body)
        print(f"SAVED\t{key}\t{target}")
    return 1 if missing else 0


def cmd_collect(args):
    cutoff = time.time() - args.since_minutes * 60
    wanted = set(args.keys)
    found, problems = {}, {}
    for d in download_dirs(args.downloads):
        for path in glob.glob(os.path.join(d, "*")):
            if not os.path.isfile(path) or "Zone.Identifier" in path or os.path.getmtime(path) < cutoff:
                continue
            if not re.search(r"\.(json|txt)$|^[A-Z][A-Z0-9]+-\d+[^.]*$", os.path.basename(path)):
                continue
            key, issue = read_issue(path)
            if key in wanted:
                if key not in found or os.path.getmtime(path) > os.path.getmtime(found[key]):
                    found[key] = path
            elif key is None and issue == "login":
                for k in wanted:
                    if k.lower() in os.path.basename(path).lower():
                        problems[k] = path

    os.makedirs(args.scenarios, exist_ok=True)
    missing = 0
    for key in args.keys:
        target = os.path.join(args.scenarios, f"{key}.json")
        if key in found:
            shutil.copyfile(found[key], target)
            print(f"SAVED\t{key}\t{target}\tfrom {found[key]}")
        elif os.path.isfile(target):
            print(f"ALREADY\t{key}\t{target}")
        elif key in problems:
            missing += 1
            print(f"LOGIN\t{key}\t{problems[key]}\tthe browser saved a sign-in or error page: sign in to Jira and save again")
        else:
            missing += 1
            print(f"MISSING\t{key}\tno JSON for it saved in the last {args.since_minutes} minutes in: {', '.join(download_dirs(args.downloads))}")
    return 1 if missing else 0


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("fetch", "urls", "collect"):
        p = sub.add_parser(name)
        p.add_argument("--scenarios", default="qa/scenarios")
        p.add_argument("keys", nargs="+")
        if name in ("fetch", "urls"):
            p.add_argument("--jira", default=os.environ.get("JIRA_URL", "https://liferay.atlassian.net"))
            p.add_argument("--force", action="store_true")
        if name == "urls":
            p.add_argument("--open", action="store_true")
        else:
            p.add_argument("--since-minutes", type=int, default=120)
            p.add_argument("--downloads", action="append")
    args = parser.parse_args()
    args.keys = [k.upper() for k in args.keys]
    bad = [k for k in args.keys if not KEY.match(k)]
    if bad:
        sys.exit("Not ticket keys: " + " ".join(bad))
    made_up = [k for k in args.keys if k.startswith("PLACEHOLDER-")]
    if made_up:
        sys.exit("Not in Jira (written from a description; see SKILL.md): " + " ".join(made_up))
    return {"fetch": cmd_fetch, "urls": cmd_urls, "collect": cmd_collect}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
