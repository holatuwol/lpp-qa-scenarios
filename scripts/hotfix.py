#!/usr/bin/env python3
"""Read the installed hotfixes' metadata (hotfix.json) from the running portal itself.

Usage:
    hotfix.py [--url URL] [--user EMAIL] [--password PW] [KEY ...]

A hotfix archive carries hotfix.json: the patch id, the build, and "fixed-issues", the
ticket keys (mostly LPD, sometimes LPP) it fixes. The portal's own API does not expose
that list (patcher.properties has an empty fixed.issues), so a Groovy script in the
script console opens the archives the patching tool keeps, <liferay.home>/patching-tool/
patches/*.zip (else /mnt/liferay/patching/*.zip, where the Docker image takes them from),
and prints their hotfix.json. It reads only; nothing on the portal is changed. Needs the
script console (the groovy channel).

Prints JSON: {"liferay_home", "hotfixes": [{"name", "id", "file", "build",
"product_version", "fixed_issues", "shown": whether System Administration lists it}]},
or {"error"}. With KEYs, also "keys": {KEY: "listed" | "not listed" | "unknown"} for the
hotfixes the portal shows as installed.
Exit codes: 0 read, 1 not readable (see "error").
Standard library only.
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import liferay  # noqa: E402

KEY_RE = re.compile(r"\b(?:LPD|LPS|LPP|LRQA|LRCI|LPSA|COMMERCE|LRAC)-\d+\b")

READ_GROOVY = r'''
import java.util.zip.ZipFile

def home = com.liferay.portal.kernel.util.PropsUtil.get("liferay.home")
out.println("@@HOME " + home)
def folders = [new File(home, "patching-tool/patches"), new File("/mnt/liferay/patching")]
for (File folder : folders) {
	def archives = folder.isDirectory() ? folder.listFiles().findAll { it.name.endsWith(".zip") }.sort { it.name } : []
	if (!archives) {
		continue
	}
	for (File archive : archives) {
		out.println("@@HOTFIX " + archive.absolutePath)
		try {
			def zip = new ZipFile(archive)
			try {
				def entry = zip.getEntry("hotfix.json")
				out.println(entry == null ? "@@ERROR no hotfix.json in the archive" : zip.getInputStream(entry).getText("UTF-8"))
			}
			finally {
				zip.close()
			}
		}
		catch (Throwable t) {
			out.println("@@ERROR " + t)
		}
		out.println("@@END")
	}
	break
}
'''


def parse_hotfix(text):
    data, _ = json.JSONDecoder().raw_decode(text.lstrip())
    patch_id = str((data.get("patch") or {}).get("id") or "")
    return {
        "name": f"hotfix-{patch_id}" if patch_id else "",
        "id": patch_id,
        "build": data.get("build") or {},
        "product_version": (data.get("requirement") or {}).get("product-version"),
        "fixed_issues": sorted(set(data.get("fixed-issues") or [])),
    }


def installed(portal, shown_patches=()):
    """What the portal's hotfix archives say, marked by whether System Administration shows them."""
    try:
        ok, text = portal.groovy(READ_GROOVY)
    except Exception as e:  # noqa: BLE001  console disabled, portal down
        return {"error": f"the script console could not read the hotfix archives: {str(e)[:200]}"}
    if not ok:
        return {"error": f"the hotfix-reading script failed: {text.strip()[-300:]}"}
    shown = {p.strip().lower() for p in shown_patches or []}
    result = {"liferay_home": None, "hotfixes": []}
    archive, body = None, []
    for line in text.splitlines():
        if line.startswith("@@HOME "):
            result["liferay_home"] = line[7:].strip()
        elif line.startswith("@@HOTFIX "):
            archive, body = line[9:].strip(), []
        elif line == "@@END" and archive:
            joined = "\n".join(body)
            if joined.startswith("@@ERROR "):
                result["hotfixes"].append({"file": archive, "error": joined[8:200]})
            else:
                try:
                    item = parse_hotfix(joined)
                    item["file"] = archive
                    item["shown"] = item["name"].lower() in shown
                    result["hotfixes"].append(item)
                except (ValueError, AttributeError) as e:
                    result["hotfixes"].append({"file": archive, "error": f"unreadable hotfix.json: {e}"})
            archive = None
        elif archive:
            body.append(line)
    if not result["hotfixes"]:
        result["error"] = (f"no hotfix archive under {result['liferay_home']}/patching-tool/patches "
                           "or /mnt/liferay/patching")
    return result


def key_status(info, keys):
    """listed / not listed / unknown, per key, from the hotfixes System Administration shows."""
    active = [h for h in (info or {}).get("hotfixes", []) if h.get("shown") and "fixed_issues" in h]
    if not active:
        return {k: "unknown" for k in keys}
    issues = set().union(*(h["fixed_issues"] for h in active))
    return {k: "listed" if k in issues else "not listed" for k in keys}


def fix_keys(fix):
    """The fix tickets named in FIX.json's commit subjects (LPP keys left out)."""
    keys = []
    for c in (fix or {}).get("commits", []):
        for k in KEY_RE.findall(c.get("subject", "")):
            if k not in keys and not k.startswith("LPP-"):
                keys.append(k)
    return keys


def main():
    url, user, password = liferay.env_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=url)
    parser.add_argument("--user", default=user)
    parser.add_argument("--password", default=password)
    parser.add_argument("keys", nargs="*")
    args = parser.parse_args()
    portal = liferay.Portal(args.url, args.user, args.password)
    try:
        portal.login()
    except liferay.PortalUnavailable as e:
        print(json.dumps({"error": str(e)}, indent=2))
        return 1
    info = installed(portal, portal.server_admin_info().get("patches") or [])
    if args.keys:
        info["keys"] = key_status(info, args.keys)
    print(json.dumps(info, indent=2))
    return 1 if "error" in info else 0


if __name__ == "__main__":
    sys.exit(main())
