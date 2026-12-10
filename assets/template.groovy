/**
 * Ticket:     {{KEY}}: {{SUMMARY}}
 * Scenario:   {{one or two plain sentences: what a person does and what they should see; no API names}}
 * Kind:       {{reproduce | related | regression}}
 * Hypothesis: {{related/regression only: what may go wrong here and why it is plausible (code pointer or ticket); "reported scenario" for reproduce}}
 * Channels:   {{e.g. Groovy setup -> REST action -> browser check}}
 * Setup:      {{the state the script builds: site, users and roles, content, settings it changes}}
 * Source:     qa/scenarios/{{FILE}}.json (sha {{SHA}})
 * Version:    written against {{portal version}} / {{source branch and commit}}
 *
 * Steps
 *   1.1 {{UI step, in the ticket's words}}  ->  {{Service.method(...)}}
 *   ...
 *
 * Expected (fixed): {{the correct behavior; for regression scripts, the behavior that must not change}}
 * Actual (bug):     {{the broken behavior; for regression scripts, what breaking would look like}}
 * Decided by:       {{the exact check that tells the two apart}}
 *
 * Run:    Control Panel > Server Administration > Script (Groovy), or run.py {{this file}}
 * Output: ends with one "@@RESULT <VERDICT> <reason>" line.
 */

import com.liferay.portal.kernel.model.GroupConstants
import com.liferay.portal.kernel.security.auth.CompanyThreadLocal
import com.liferay.portal.kernel.security.auth.PrincipalThreadLocal
import com.liferay.portal.kernel.service.GroupLocalServiceUtil
import com.liferay.portal.kernel.service.ServiceContext
import com.liferay.portal.kernel.service.UserLocalServiceUtil

// always: delete what the script created; on-pass: keep it when the result is not
// NOT_REPRODUCED; keep: never delete. run.py sets CLEANUP_MODE; pasted into the console,
// the script cleans up. MANUAL_CHECK always keeps its data, since a person still has to look.
String cleanupMode = binding.hasVariable("CLEANUP_MODE") ? CLEANUP_MODE : "always"
String RUN_ID = "qa-{{KEY}}-" + System.currentTimeMillis()

List<Closure> cleanups = []
List<String> failures = []
String result = null

def step = { String name -> out.println("-- " + name) }

// For MANUAL_CHECK only: one end state a person should look at. The script has already done
// every step; never describe actions for the person to take. Its data is kept for them.
def look = { String url, String correct, String broken ->
	out.println("@@LOOK " + url + " :: " + correct + " :: " + broken)
}

def check = { String what, expected, actual ->
	boolean pass = Objects.equals(expected, actual)

	out.println("@@CHECK " + (pass ? "PASS" : "FAIL") + " " + what + " expected=" + expected + " actual=" + actual)

	if (!pass) {
		failures << what
	}

	return pass
}

def verdict = { String value, String reason ->
	if (result == null) {
		result = value

		out.println("@@RESULT " + value + " " + reason)
	}
}

long companyId = CompanyThreadLocal.getCompanyId()
def user = UserLocalServiceUtil.getUser(PrincipalThreadLocal.getUserId())
def group = GroupLocalServiceUtil.getGroup(companyId, GroupConstants.GUEST)

ServiceContext serviceContext = new ServiceContext()

serviceContext.setAddGroupPermissions(true)
serviceContext.setAddGuestPermissions(true)
serviceContext.setCompanyId(companyId)
serviceContext.setScopeGroupId(group.getGroupId())
serviceContext.setUserId(user.getUserId())

out.println("run=" + RUN_ID + " company=" + companyId + " user=" + user.getEmailAddress() + " group=" + group.getGroupId())

try {
	step("1.1 {{UI step}}")

	// def thing = SomeLocalServiceUtil.addThing(..., RUN_ID + "-name", ..., serviceContext)
	// cleanups << { SomeLocalServiceUtil.deleteThing(thing) }

	step("N. Observe")

	// boolean symptom = ...
	// check("images resolvable in review", true, !symptom)

	if (failures) {
		verdict("REPRODUCED", "failed checks: " + failures.join(", "))
	}
	else {
		verdict("NOT_REPRODUCED", "all checks passed")
	}
}
catch (Throwable throwable) {
	def stringWriter = new StringWriter()

	throwable.printStackTrace(new PrintWriter(stringWriter))

	out.println(stringWriter.toString())

	verdict("ERROR", throwable.getClass().getName() + ": " + throwable.getMessage())
}
finally {
	boolean clean = (result != "MANUAL_CHECK") && (cleanupMode == "always" || (cleanupMode == "on-pass" && result == "NOT_REPRODUCED"))

	if (clean) {
		cleanups.reverse().each { cleanup ->
			try {
				cleanup()
			}
			catch (Throwable throwable) {
				out.println("cleanup failed: " + throwable)
			}
		}
	}
	else {
		out.println("@@KEPT " + RUN_ID + " cleanup=" + cleanupMode + " result=" + result)
	}
}
