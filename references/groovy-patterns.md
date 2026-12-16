# Liferay Groovy Script Console Patterns

Read this before you write the first script of a run. Every pattern here was checked against `liferay-portal` source; when the target repository is a different version, check each API you use against that version (see "Finding the Right API").

## How the Console Runs a Script

- Path: Control Panel > Server Administration > Script. It runs as the signed-in administrator, in that request's company. `PrincipalThreadLocal`, `PermissionThreadLocal` and `CompanyThreadLocal` are already set.
- Only the default instance's administrators (omniadmins) get the console, so it always runs in the default company. A scenario that runs in another portal instance switches to it itself (see "Portal Instance").
- Bound variables: `out` (a `PrintWriter`: the only output the console shows), `actionRequest`, `actionResponse`, `portletConfig`, `portletContext`, `preferences`, `userInfo`.
- `println` writes to the portal log, not to the console. Always use `out.println`.
- Newer versions disable the console by default: Control Panel > System Settings > Script Management > "Allow script content to be executed or included". The runner exits with code 3 when it is off.
- A script runs inside one HTTP request. Keep each script well under the proxy or app-server timeout (aim for less than a minute). Never call `System.exit`, shut down, or change global configuration without restoring it.
- An uncaught exception shows up as a `ScriptingException` with Groovy's message, often without the stack trace. Wrap the body in `try`/`catch`, print the stack trace to `out` and then print the verdict.

## Imports and Service Lookup

- `*LocalServiceUtil` / `*ServiceUtil` classes in portal-kernel (`com.liferay.portal.kernel.service.*`) always resolve.
- Classes from module API packages (for example `com.liferay.journal.service.JournalArticleLocalServiceUtil`) usually import fine too, but that depends on the class loader the console gets in that version. Packages named `*.internal.*` are never exported: do not import them.
- When a script fails with `unable to resolve class`, or a module's `*Util` class no longer exists, look up the OSGi service by name and use dynamic typing:

```groovy
import com.liferay.portal.kernel.module.util.SystemBundleUtil

def withService = { String className, Closure body ->
	SystemBundleUtil.callService(className, { service ->
		if (service == null) {
			throw new IllegalStateException("Service not available: " + className)
		}

		body(service)
	})
}

def article = withService("com.liferay.journal.service.JournalArticleLocalService") { s ->
	s.fetchLatestArticle(resourcePrimKey)
}
```

- Use the typed form `SystemBundleUtil.callService(JournalArticleLocalService.class, {...})` when the import works.
- To reach an internal component (a `*.internal.*` class registered under an exported interface), look it up by interface plus an OSGi filter with `bundleContext.getServiceReferences(interfaceName, "(component.name=...)")`.

## Portal Instance

The user chooses where a ticket is reproduced: the main instance, or a separate instance whose virtual host ends in `.localhost` (SKILL.md step 1.3). `run.py` and `Portal.groovy` bind `VIRTUAL_HOST` (`""` for the main instance) and `INSTANCE_USER` (that instance's admin email) in every script and part. Every reproduction, related and regression script, and every `*.part.groovy`, starts with the switch from `assets/template.groovy`, right after the imports:

- Find the company: `CompanyLocalServiceUtil.getCompanyByVirtualHost(VIRTUAL_HOST)`, or the console's when it is empty. Find the user: `UserLocalServiceUtil.getUserByEmailAddress(companyId, INSTANCE_USER)`, or the instance's first administrator.
- When the company is not the console's, set `CompanyThreadLocal.setCompanyIdWithSafeCloseable(companyId)`, `PrincipalThreadLocal.setName(user.getUserId())` and `PermissionThreadLocal.setPermissionChecker(PermissionCheckerFactoryUtil.create(user))`, and register a closure that restores all three. The body goes in `try`, and `finally` runs the restores last, after the cleanups, which must run in the instance too. Never leave the console's thread in another company.
- From then on, use `companyId` and `user`: never `PortalUtil.getCompanyId(actionRequest)` or `PortalUtil.getUserId(actionRequest)`, which stay the console's, and never a call that falls back to the default company (`PortalInstancePool.getDefaultCompanyId()`, `CompanyLocalServiceUtil.getCompanies().first()`). Pass `companyId` to every company-scoped call and set it on every `ServiceContext`.
- Ids that a `.py` scenario passes in `ARGS` (a site id from REST, a plid) already belong to the instance, since REST runs there.
- Scripts that touch only portal-wide state (OSGi components, system configuration, the portal log) need no switch, but say in their header that the change affects every instance.
- Pasted into the console by hand, the script runs in the console's company unless `VIRTUAL_HOST` is set at the top.

## Groovy as a Part of a .py Scenario

A `.py` scenario can run Groovy for the steps no API exposes (see `channels.md`). Put that Groovy in `<name>.part.groovy`:

- `s.groovy_file("setup.part.groovy", {"runId": s.run_id})` makes the dict available as `ARGS` (parsed JSON; the runner inserts `def ARGS = ...` after the imports).
- Print `@@VAR <name> <value>` for every id or URL the next steps need; the value lands in `s.vars[name]` (a string).
- A part prints no `@@RESULT`; if it does, it is shown as `@@PART`. A part that raises fails the scenario with `ERROR`.
- Register the matching cleanup part right after the setup part: `s.on_cleanup(lambda: s.groovy_file("cleanup.part.groovy", {"runId": s.run_id}))`. Cleanup finds data by `RUN_ID` in names, so it also works after a partial setup.

## Reading the Portal Log

The runner records the ERROR and WARN entries logged while each script runs (`@@LOG`, saved to `<script>.portal-log.txt`). A script that fails in the console logs one entry of its own (`EditServerMVCActionCommand`): ignore that one. Any other new entry is evidence, even when every check passed: list it in the report.

## Script Skeleton

Start from `assets/template.groovy`. It provides:

- `RUN_ID`, a unique suffix for every name the script creates. Reruns do not collide, and leftovers are easy to find.
- `cleanupMode` (from the runner's `--cleanup`: `keep`, the default, `on-pass` or `always`; `keep` when pasted into the console) and a `cleanups` list of closures that run in reverse order in `finally`, when the mode says so. Register a cleanup right after each create, including the one that restores a setting. When data is kept, the template prints `@@KEPT <run id>` and the runner records it in `KEPT.tsv`.
- Restoring a portal-wide setting (enabling Publications, a system or instance configuration) is a cleanup too, so kept data keeps the setting changed, as it must for the data to be inspectable. Right after changing one, print `@@CHANGED <setting> was=<old value>`; the runner adds it to `KEPT.tsv` so the user knows what to restore.
- `step`, `check`, `verdict` helpers. Every script must end by printing exactly one `@@RESULT` line.
- A `ServiceContext` for the current user and site.

## Verdict Protocol

The runner and the reports rely on these output lines:

| Line | Meaning |
|---|---|
| `-- <step>` | Progress marker, one per mapped ticket step. |
| `@@CHECK PASS\|FAIL <what> expected=<x> actual=<y>` | One observation. |
| `@@FETCH <portal path>` | Ask the runner to GET this page with the admin session and save it. |
| `@@RESULT REPRODUCED <why>` | The bug's symptom was observed. |
| `@@RESULT NOT_REPRODUCED <why>` | The steps ran and the expected (correct) behavior was observed. |
| `@@LOOK <url> :: <correct> :: <broken>[ :: <screenshot>]` | An end state for a person to look at (printed by `look`). Only with `MANUAL_CHECK`. |
| `@@RESULT MANUAL_CHECK <why>` | The script did every step, but cannot judge the end state by itself: the result was ambiguous (repetitions or checks disagree), background work had not finished when it stopped waiting, or no available channel can observe the symptom. A person only looks: before this line, call `look` for each end state, and the data is kept whatever the cleanup mode (the run id is printed at the start). Never print steps for a person to perform. If reaching the end state needs an action the script cannot do, that is a script gap: do it through another channel (usually the browser), or report `ERROR`. |
| `@@RESULT ERROR <why>` | The script failed before reaching a decision. |

Decide the verdict from an explicit check against the ticket's **Expected Behavior** and **Current Behavior**, never from "no exception was thrown".

## Users, Roles and Permissions

```groovy
import com.liferay.portal.kernel.security.auth.PrincipalThreadLocal
import com.liferay.portal.kernel.security.permission.PermissionCheckerFactoryUtil
import com.liferay.portal.kernel.security.permission.PermissionThreadLocal

def runAs = { user, Closure body ->
	def oldName = PrincipalThreadLocal.getName()
	def oldChecker = PermissionThreadLocal.getPermissionChecker()

	PrincipalThreadLocal.setName(user.userId)
	PermissionThreadLocal.setPermissionChecker(PermissionCheckerFactoryUtil.create(user))

	try {
		return body()
	}
	finally {
		PrincipalThreadLocal.setName(oldName)
		PermissionThreadLocal.setPermissionChecker(oldChecker)
	}
}
```

- `PrincipalThreadLocal.setName(...)` also **clears the current Publication** (`CTCollectionThreadLocal`). Switch the user first, then enter the Publication.
- `*LocalService` methods skip permission checks; `*Service` (remote) methods enforce them. Use the remote service when the ticket is about what a role can or cannot do.

## Sites, Locales and Request Context

- Guest site: `GroupLocalServiceUtil.getGroup(companyId, GroupConstants.GUEST)`. For anything the test changes, create a dedicated site named with `RUN_ID`.
- Localized fields take `Map<Locale, String>`: `[(LocaleUtil.US): "Title", (LocaleUtil.JAPAN): "タイトル"]`. Locale bugs are a frequent related issue: try a non-default locale whenever the ticket mentions one, or a URL with `/ja/` and similar.
- Code that reads `ThemeDisplay` or `HttpServletRequest` (rendering, display contexts) fails outside a real request. Either check the underlying data or service, or print `@@FETCH` for the page and check the saved HTML.

## Publications (Change Tracking)

- Enable: the "Enable Publications" settings are stored per company; check the repository's `CTSettingsConfigurationHelper` or `CTPreferencesLocalService` for the version at hand. Record whether Publications was already enabled and restore that state.
- Create: `CTCollectionLocalService.addCTCollection(...)`. Check the signature, because it changes between versions.
- Work inside it:

```groovy
import com.liferay.portal.kernel.change.tracking.CTCollectionThreadLocal

def ctCloseable = CTCollectionThreadLocal.setCTCollectionIdWithSafeCloseable(ctCollection.getCtCollectionId())

try {
	// adds and updates here are recorded in the Publication
}
finally {
	ctCloseable.close()
}
```

- Publish and schedule go through `CTCollectionService` / `PublishScheduler`. Scheduled publishing runs later on the scheduler: call the service directly or poll with a timeout; do not wait for the job.
- Clean up by deleting the `CTCollection`, which discards its changes. Never publish test data to production unless the scenario requires it, and then delete it afterwards.

## Transactions, Async Work and Search

- Every `*LocalService` call is its own transaction. When a scenario needs several steps to be atomic, use `TransactionInvokerUtil.invoke(TransactionConfig.Factory.create(Propagation.REQUIRED, [Exception] as Class[]), callable)`.
- Indexing, previews, workflow and message-bus listeners run asynchronously. Poll for up to N seconds before you decide (`(1..30).find { sleep(1000); condition() }`). Report `MANUAL_CHECK` on timeout, not `NOT_REPRODUCED`.
- Caches: a bug that "appears after some actions" may be a cache issue. Compare `fetch` (cached) and a fresh query, or clear with `CacheRegistryUtil.clear()` / `MultiVMPoolUtil.clear()` and say so in the output.

## Diagnostic and Fix Scripts

Scripts that find or repair affected data (the ones in `diagnostics/`, handed to a customer or support) are run by someone else, on a portal we do not control, often Liferay SaaS. They are not reproduction scripts: no `RUN_ID`, no `@@RESULT`, no test data. Write them so that one run is correct everywhere:

- Run the whole body inside `CompanyLocalServiceUtil.forEachCompanyId`. On a self-hosted portal it visits every company, setting `CompanyThreadLocal` for each; on SaaS the company is locked (`CompanyThreadLocal.isLocked()`) and it runs once, for the request's company. So never loop over `CompanyLocalServiceUtil.getCompanies()` yourself, and never take the company from `PortalUtil.getCompanyId(actionRequest)` or `CompanyThreadLocal` outside the loop.
- Declare `long ONLY_COMPANYID = 0` next to the other settings at the top, and make it the loop's first statement: `if (ONLY_COMPANYID > 0 && companyId != ONLY_COMPANYID) { return }` (`return` skips to the next company). 0 covers every company; a company id limits the run to that one virtual instance. Document it in the header with the other settings. If the run ends without visiting `ONLY_COMPANYID` (a wrong id, or on SaaS a company other than the one the script runs in), say so at the end, so an empty result is not mistaken for "nothing affected".
- Pass the loop's `companyId` to every company-scoped call, and put `companyId=<id>` on every line printed inside the loop, so each line stands on its own when output is grepped or excerpted; print a total across companies at the end.
- A filter by id (`ONLY_PLID` and the like) must skip entities of other companies: `fetch*` the entity and compare `getCompanyId()` with the loop's, rather than `get*` (which would act on it once per company, or throw).
- The signed-in user belongs to the request's company only. When a fix records a user id in another company, use an administrator of that company (`UserLocalServiceUtil.getRoleUserIds(RoleLocalServiceUtil.getRole(companyId, RoleConstants.ADMINISTRATOR).getRoleId())`), and look it up only when something is written.
- A fix script defaults to a dry run (`DRY_RUN = true`) that prints what it would change; it changes data only when the person sets it to `false`. Keep each unit of change in one transaction (`TransactionInvokerUtil`, see above), inside the loop.
- Counters and other state shared across companies are declared before the loop; closures capture them by reference.

```groovy
import com.liferay.petra.function.UnsafeConsumer
import com.liferay.portal.kernel.service.CompanyLocalServiceUtil

boolean DRY_RUN = true
long ONLY_COMPANYID = 0

int companies = 0
int total = 0

CompanyLocalServiceUtil.forEachCompanyId({ Long companyId ->
	if (ONLY_COMPANYID > 0 && companyId != ONLY_COMPANYID) {
		return
	}

	companies++

	int found = 0

	// ... every lookup and change uses companyId ...

	out.println("companyId=" + companyId + ": " + found + " affected")

	total += found
} as UnsafeConsumer)

if (companies == 0) {
	out.println("No company checked: ONLY_COMPANYID " + ONLY_COMPANYID + " is not this portal's (or, on SaaS, this instance's)")
}

out.println((DRY_RUN ? "DRY RUN: " : "") + "total: " + total + " affected")
```

## Groovy Gotchas

- **The console runs Groovy 2.4** (check `portal-scripting-groovy/build.gradle` for the version at hand). That rules out Java lambdas (`x -> ...`; use closures `{ x -> ... }`), method references (`Foo::bar`), try-with-resources (use `try`/`finally` and `close()`), `var`, `!in`, `!instanceof`, `?=`, and `do`/`while` loops. Anonymous inner classes work: `new UnsafeFunction() { ... }` or `{ ... } as UnsafeFunction`.

- Overloads with `null` arguments are ambiguous at runtime: cast them (`(String)null`, `(ServiceContext)null`).
- `long` vs `Long` vs `int`: pass `0L` where a primitive `long` is expected and the call is overloaded.
- Closures capture variables by reference. Copy loop variables before you register a cleanup closure.
- A `class` declared in a script is fine, but keep helpers as closures so the script pastes cleanly into the console.
- Groovy GStrings are not `String`: call `.toString()` when an API wants a `String` key, for example in maps passed to Java.

## Finding the Right API

1. When the repository is `liferay-portal` (or a sibling checkout exists), read the code behind the UI action in the ticket: the portlet's `*MVCActionCommand` or the headless resource. That is the exact service call sequence the UI makes. Mirror it.
2. Integration tests (`modules/apps/**/src/testIntegration/**/*Test.java`) show working setup code for almost every entity. Copy their sequences, but replace test utilities (`ServiceContextTestUtil`, `GroupTestUtil`, `UserTestUtil`, `RandomTestUtil`): they are not deployed in a running portal.
3. Before you call any method, `grep` its exact signature in the repository. Never guess parameter lists: they change between releases.
4. When the ticket names a fix (an `LPD-` key in the links or comments), find its commits with `analyze_fix.py` (SKILL.md, step 3), which honors the cutoff in `blind` and `scored` mode (`--until`, `--at`), and read the diff with `git show <sha>`. It shows the code path at fault, and gives the observable check that tells fixed from broken. Never search the history yourself with `git log --all`: in blind modes it reaches past the cutoff (SKILL.md, "Blind Rules").
