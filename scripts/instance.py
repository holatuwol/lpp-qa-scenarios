#!/usr/bin/env python3
"""Create, list or delete the portal instance (company) a ticket is reproduced in.

Usage:
    instance.py [--url URL] [--user EMAIL] [--password PW] ensure NAME
    instance.py [--url URL] [--user EMAIL] [--password PW] list
    instance.py [--url URL] [--user EMAIL] [--password PW] delete NAME --yes

NAME is a host name; ".localhost" is appended when missing (LRHC-164477 becomes
lrhc-164477.localhost), so every instance resolves to this machine without editing
/etc/hosts: browsers resolve *.localhost to the loopback address, and liferay.py and
lr.mjs do the same for Python and Node.

ensure  creates the instance when no instance has that virtual host, through the headless
        API (POST /o/headless-portal-instances/v1.0/portal-instances, as the default
        instance's administrator): web id, virtual host and mail domain are all NAME, and
        the portal adds its default admin test@NAME with the default admin password
        ("test" unless default.admin.password says otherwise). Then it signs in as that admin
        at http://NAME:<port of --url>, retrying while the instance starts. Prints
        "@@INSTANCE <host> companyId=<id> url=<url> admin=<email> created|existing".
list    prints one "@@INSTANCE" line per instance, the default one included.
delete  deletes the instance and everything in it; only with --yes, and only when the user
        asked for it.

Then pass --virtual-host NAME to run.py (or set LIFERAY_VIRTUAL_HOST).

Exit codes: 0 done, 1 the API refused, 2 the portal is unreachable or sign-in failed,
5 a person has to act on the portal first ("@@STOP": stop and tell the user).
Standard library only.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import liferay  # noqa: E402

API = "/o/headless-portal-instances/v1.0/portal-instances"


def instances(console):
    status, body = console.rest("GET", API)
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"GET {API}: HTTP {status} {str(body)[:300]}")
    return body.get("items") or []


def line(item, url, admin, note):
    return (f"@@INSTANCE {item.get('virtualHost')} companyId={item.get('companyId')} "
            f"webId={item.get('portalInstanceId')} url={url} admin={admin} {note}").rstrip()


def wait_for_sign_in(console, host, seconds):
    portal = liferay.Portal(console.console_url, console.console_user, console.console_password,
                            virtual_host=host)
    deadline = time.time() + seconds
    while True:
        status, body = portal.rest("GET", "/o/headless-admin-user/v1.0/my-user-account")
        if status == 200 and isinstance(body, dict):
            return portal
        if time.time() > deadline:
            raise liferay.PortalUnavailable(
                f"{portal.url}: {portal.user} cannot sign in (HTTP {status}). If the instance has another "
                "admin, set LIFERAY_INSTANCE_USER and LIFERAY_INSTANCE_PASSWORD.")
        time.sleep(3)


def main():
    url, user, password = liferay.env_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=url, help="the default instance (its administrator creates instances)")
    parser.add_argument("--user", default=user)
    parser.add_argument("--password", default=password)
    parser.add_argument("--wait", type=int, default=180, help="seconds to wait for the new instance's sign-in")
    parser.add_argument("--yes", action="store_true", help="confirm delete")
    parser.add_argument("action", choices=("ensure", "list", "delete"))
    parser.add_argument("name", nargs="?")
    args = parser.parse_args()

    console = liferay.Portal(args.url, args.user, args.password, virtual_host="")
    host = ""
    if args.action != "list":
        try:
            host = liferay.normalize_virtual_host(args.name)
        except ValueError as e:
            parser.error(str(e))
        if not host:
            parser.error("give the instance's name, for example the ticket key (localhost is the default instance)")

    try:
        console.login()  # a session sign-in tells a blocking screen apart from a refused API
        items = instances(console)
        if args.action == "list":
            for item in items:
                vh = item.get("virtualHost") or ""
                print(line(item, liferay.instance_url(console.console_url, vh), "", ""))
            return 0

        found = [i for i in items if (i.get("virtualHost") or "").lower() == host]
        if args.action == "delete":
            if not found:
                print(f"NOT_FOUND {host}")
                return 0
            if not args.yes:
                print(line(found[0], liferay.instance_url(console.console_url, host), "", "would be deleted (add --yes)"))
                return 0
            status, body = console.rest("DELETE", f"{API}/{found[0]['portalInstanceId']}")
            if status not in (200, 204):
                print(f"DELETE {host}: HTTP {status} {str(body)[:300]}", file=sys.stderr)
                return 1
            print(f"@@DELETED {host}")
            return 0

        note = "existing"
        item = found[0] if found else None
        if item is None:
            status, body = console.rest(
                "POST", API, {"portalInstanceId": host, "virtualHost": host, "domain": host})
            if status not in (200, 201) or not isinstance(body, dict):
                print(f"POST {API}: HTTP {status} {str(body)[:500]}", file=sys.stderr)
                return 1
            item, note = body, "created"
        portal = wait_for_sign_in(console, host, args.wait)
        print(line(item, portal.url, portal.user, note))
        return 0
    except liferay.SignInBlocked as e:
        print(f"@@STOP {e}")
        return liferay.SignInBlocked.EXIT_CODE
    except liferay.PortalUnavailable as e:
        print(f"PORTAL_UNAVAILABLE: {e}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
