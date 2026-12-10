#!/usr/bin/env python3
"""Find, and with --yes delete, test data that scenario scripts kept.

Usage:
    cleanup.py [--url URL] [--user EMAIL] [--password PW] [--yes]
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

Exit codes: 0 done, 1 something could not be deleted, 2 the portal is unreachable.
Standard library only.
"""

import argparse
import json
import os
import re
import sys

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

long companyId = CompanyThreadLocal.getCompanyId()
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


def kept_ids(folder):
    path = os.path.join(folder, "KEPT.tsv")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        rows = [line.rstrip("\n").split("\t") for line in f][1:]
    return [r[0] for r in rows if r and r[0]]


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
    parser.add_argument("--yes", action="store_true", help="delete; without it, only list")
    parser.add_argument("--run-id", action="append", default=[])
    parser.add_argument("--key", action="append", default=[])
    parser.add_argument("dirs", nargs="*")
    args = parser.parse_args()

    ids = list(args.run_id) + [f"qa-{k.upper()}-" for k in args.key]
    by_dir = {d: kept_ids(d) for d in args.dirs}
    for found in by_dir.values():
        ids += found
    ids = sorted(set(i for i in ids if i.startswith("qa-") and len(i) > 6))
    if not ids:
        print("NOTHING: no run ids given or recorded in KEPT.tsv")
        return 0

    portal = liferay.Portal(args.url, args.user, args.password)
    try:
        ok, text = portal.groovy(SWEEP_GROOVY, {"ids": ids, "dryRun": not args.yes})
    except (liferay.PortalUnavailable, liferay.ConsoleDisabled) as e:
        print(f"PORTAL_UNAVAILABLE: {e}", file=sys.stderr)
        return 2
    print("run ids: " + ", ".join(ids))
    print(text.rstrip())
    if not ok:
        return 1
    failed = re.search(r"@@SWEEP \S+ failed=(\d+)", text)
    if args.yes and failed and failed.group(1) == "0":
        for d, found in by_dir.items():
            forget(d, set(found) | set(args.run_id))
    return 1 if failed and failed.group(1) != "0" else 0


if __name__ == "__main__":
    sys.exit(main())
