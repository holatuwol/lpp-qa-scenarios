#!/usr/bin/env python3
"""Find, and with --yes delete, test data that scenario scripts kept.

Usage:
    cleanup.py [--url URL] [--user EMAIL] [--password PW] [--virtual-host HOST] [--yes]
               [--run-id ID ...] [--key KEY ...] [DIR ...]

What to look for:
  DIR        every run id listed in DIR/KEPT.tsv (written by run.py)
  --run-id   one run id (qa-<KEY>-<millis>)
  --key      every run of a ticket (the prefix qa-<KEY>-), kept or left behind by a crash

Without --yes it only lists what it found (a dry run). With --yes it deletes, in
this order: Publications (discarding their changes), web content, documents,
folders, pages, user groups, roles, users, sites; then removes the cleaned run
ids from KEPT.tsv. Matching is by the run id appearing in names, titles, friendly
URLs, screen names or email addresses, which is how the templates name everything.
Data a script created under another name is not found: say so in the report.

Data is swept in the instance it was created in: for KEPT.tsv rows, the virtual host
of the url run.py recorded (a *.localhost host, or the default instance); for --run-id
and --key, --virtual-host (default LIFERAY_VIRTUAL_HOST, else the default instance).

Exit codes: 0 done, 1 something could not be deleted, 2 the portal is unreachable, 5 a person
has to act on the portal first ("@@STOP": stop and tell the user).
Standard library only.
"""

import argparse
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import liferay  # noqa: E402

SWEEP_GROOVY = r"""
import com.liferay.document.library.kernel.service.DLAppLocalServiceUtil
import com.liferay.document.library.kernel.service.DLFileEntryLocalServiceUtil
import com.liferay.document.library.kernel.service.DLFolderLocalServiceUtil
import com.liferay.portal.kernel.dao.orm.RestrictionsFactoryUtil
import com.liferay.portal.kernel.module.util.SystemBundleUtil
import com.liferay.portal.kernel.security.auth.CompanyThreadLocal
import com.liferay.portal.kernel.security.auth.PrincipalThreadLocal
import com.liferay.portal.kernel.service.GroupLocalServiceUtil
import com.liferay.portal.kernel.service.LayoutLocalServiceUtil
import com.liferay.portal.kernel.service.RoleLocalServiceUtil
import com.liferay.portal.kernel.service.ServiceContext
import com.liferay.portal.kernel.service.UserGroupLocalServiceUtil
import com.liferay.portal.kernel.service.UserLocalServiceUtil
import com.liferay.portal.kernel.util.LocaleUtil

// companyId and the signed-in user are the instance's (liferay.in_instance)
long me = PrincipalThreadLocal.getUserId()
boolean dryRun = ARGS.dryRun
List<String> ids = ARGS.ids.collect { it.toLowerCase() }
def matches = { String text -> text != null && ids.any { text.toLowerCase().contains(it) } }
def failed = []

def sweep = { String type, Closure<List> find, Closure describe, Closure delete ->
	List items = []
	try { items = find() } catch (Throwable t) { out.println("@@SKIP " + type + " " + t.getClass().getSimpleName() + ": " + t.getMessage()); return }
	items.each { item ->
		String label = describe(item)
		if (dryRun) { out.println("@@FOUND " + type + " " + label); return }
		try { delete(item); out.println("@@DELETED " + type + " " + label) }
		catch (Throwable t) { failed << label; out.println("@@FAILED " + type + " " + label + " " + t.getClass().getSimpleName() + ": " + t.getMessage()) }
	}
}

def withService = { String className, Closure body ->
	SystemBundleUtil.callService(className, { s -> s == null ? [] : body(s) })
}

def ilikeAny = { dq, String property ->
	def disjunction = RestrictionsFactoryUtil.disjunction()
	ids.each { disjunction.add(RestrictionsFactoryUtil.ilike(property, "%" + it + "%")) }
	dq.add(disjunction)
	dq
}

sweep("publication",
	{ withService("com.liferay.change.tracking.service.CTCollectionLocalService") { s -> s.dynamicQuery(ilikeAny(s.dynamicQuery(), "name")) } },
	{ c -> c.getName() + " (" + c.getCtCollectionId() + ")" },
	{ c -> withService("com.liferay.change.tracking.service.CTCollectionLocalService") { s -> s.deleteCTCollection(c) } })

sweep("web-content",
	{ withService("com.liferay.journal.service.JournalArticleLocalService") { s ->
		new ArrayList(s.dynamicQuery(ilikeAny(s.dynamicQuery(), "urlTitle"))).unique { [it.getGroupId(), it.getArticleId()] } } },
	{ a -> a.getUrlTitle() + " (group " + a.getGroupId() + ", article " + a.getArticleId() + ")" },
	{ a -> withService("com.liferay.journal.service.JournalArticleLocalService") { s -> s.deleteArticle(a.getGroupId(), a.getArticleId(), new ServiceContext()) } })

sweep("document",
	{ DLFileEntryLocalServiceUtil.dynamicQuery(ilikeAny(DLFileEntryLocalServiceUtil.dynamicQuery(), "title")) },
	{ f -> f.getTitle() + " (" + f.getFileEntryId() + ")" },
	{ f -> DLAppLocalServiceUtil.deleteFileEntry(f.getFileEntryId()) })

sweep("folder",
	{ DLFolderLocalServiceUtil.dynamicQuery(ilikeAny(DLFolderLocalServiceUtil.dynamicQuery(), "name")) },
	{ f -> f.getName() + " (" + f.getFolderId() + ")" },
	{ f -> DLAppLocalServiceUtil.deleteFolder(f.getFolderId()) })

sweep("page",
	{ LayoutLocalServiceUtil.dynamicQuery(ilikeAny(LayoutLocalServiceUtil.dynamicQuery(), "friendlyURL")) },
	{ l -> l.getFriendlyURL() + " (plid " + l.getPlid() + ")" },
	{ l -> LayoutLocalServiceUtil.deleteLayout(l.getPlid()) })

sweep("user-group",
	{ UserGroupLocalServiceUtil.getUserGroups(companyId).findAll { matches(it.getName()) } },
	{ g -> g.getName() },
	{ g -> UserGroupLocalServiceUtil.deleteUserGroup(g) })

sweep("role",
	{ RoleLocalServiceUtil.getRoles(companyId).findAll { matches(it.getName()) } },
	{ r -> r.getName() },
	{ r -> RoleLocalServiceUtil.deleteRole(r) })

sweep("user",
	{ UserLocalServiceUtil.getCompanyUsers(companyId, -1, -1).findAll { u ->
		u.getUserId() != me && !u.isGuestUser() && (matches(u.getScreenName()) || matches(u.getEmailAddress())) } },
	{ u -> u.getEmailAddress() + " (" + u.getUserId() + ")" },
	{ u -> UserLocalServiceUtil.deleteUser(u) })

sweep("site",
	{ GroupLocalServiceUtil.getCompanyGroups(companyId, -1, -1).findAll { g ->
		g.isSite() && !g.isGuest() && (matches(g.getGroupKey()) || matches(g.getName(LocaleUtil.getDefault())) || matches(g.getFriendlyURL())) } },
	{ g -> g.getGroupKey() + " (" + g.getGroupId() + ")" },
	{ g -> GroupLocalServiceUtil.deleteGroup(g) })

out.println("@@SWEEP " + (dryRun ? "dry-run" : "done") + " failed=" + failed.size())
"""


def recorded_host(url, default_host):
    """The virtual host of a KEPT.tsv url: "" for the default instance, default_host when none was recorded."""
    if not url:
        return default_host
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host if host.endswith(liferay.VIRTUAL_HOST_SUFFIX) else ""


def kept_rows(folder):
    """[(run id, url)] of a KEPT.tsv; url is "" in files written before the url column."""
    path = os.path.join(folder, "KEPT.tsv")
    if not os.path.isfile(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f.readlines()[1:]:
            cols = line.rstrip("\n").split("\t")
            if cols and cols[0]:
                rows.append((cols[0], cols[3] if len(cols) > 3 else ""))
    return rows


def forget(folder, ids):
    path = os.path.join(folder, "KEPT.tsv")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    keep = lines[:1] + [l for l in lines[1:] if l.split("\t", 1)[0] not in ids]
    if len(keep) == 1:
        os.remove(path)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(keep)


def main():
    url, user, password = liferay.env_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=url)
    parser.add_argument("--user", default=user)
    parser.add_argument("--password", default=password)
    parser.add_argument("--virtual-host", default=None,
                        help="instance of the --run-id/--key data (default: LIFERAY_VIRTUAL_HOST); "
                             "KEPT.tsv rows use the host recorded in their url")
    parser.add_argument("--yes", action="store_true", help="delete; without it, only list")
    parser.add_argument("--run-id", action="append", default=[])
    parser.add_argument("--key", action="append", default=[])
    parser.add_argument("dirs", nargs="*")
    args = parser.parse_args()

    default_host = liferay.instance_settings(args.virtual_host)[0]
    # The data lives in the instance it was created in: sweep each virtual host separately.
    by_host = {}
    for i in list(args.run_id) + [f"qa-{k.upper()}-" for k in args.key]:
        by_host.setdefault(default_host, set()).add(i)
    by_dir = {d: kept_rows(d) for d in args.dirs}
    for rows in by_dir.values():
        for i, url in rows:
            by_host.setdefault(recorded_host(url, default_host), set()).add(i)
    by_host = {h: sorted(i for i in ids if i.startswith("qa-") and len(i) > 6) for h, ids in by_host.items()}
    by_host = {h: ids for h, ids in by_host.items() if ids}
    if not by_host:
        print("NOTHING: no run ids given or recorded in KEPT.tsv")
        return 0

    status, swept = 0, set()
    for host, ids in sorted(by_host.items()):
        portal = liferay.Portal(args.url, args.user, args.password, virtual_host=host)
        try:
            ok, text = portal.groovy(liferay.in_instance(SWEEP_GROOVY), {"ids": ids, "dryRun": not args.yes})
        except liferay.SignInBlocked as e:
            print(f"@@STOP {e}")
            return liferay.SignInBlocked.EXIT_CODE
        except (liferay.PortalUnavailable, liferay.ConsoleDisabled) as e:
            print(f"PORTAL_UNAVAILABLE: {e}", file=sys.stderr)
            return 2
        print("instance: " + (host or "default") + "; run ids: " + ", ".join(ids))
        print(text.rstrip())
        if not ok:
            status = 1
            continue
        failed = re.search(r"@@SWEEP \S+ failed=(\d+)", text)
        if failed and failed.group(1) != "0":
            status = 1
        elif args.yes and failed:
            swept |= set(ids)
    for d in by_dir:
        forget(d, swept)
    return status


if __name__ == "__main__":
    sys.exit(main())
