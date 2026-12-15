"""
Ticket:     {{KEY}}: {{SUMMARY}}
Scenario:   {{one or two plain sentences: what a person does and what they should see; no API names}}
Kind:       {{reproduce | related | regression}}
Hypothesis: {{related/regression only: what may go wrong here and why it is plausible (code pointer or ticket); "reported scenario" for reproduce}}
Channels:   {{e.g. Groovy setup -> REST action -> browser check}}
Setup:      {{the state the script builds: site, users and roles, content, settings it changes}}
Source:     qa/scenarios/{{FILE}}.json (sha {{SHA}})
Version:    written against {{portal version}} / {{source branch and commit}}

Steps
  1.1 {{UI step, in the ticket's words}}  ->  {{REST endpoint | Groovy service call | browser action}}
  ...

Expected (fixed): {{the correct behavior; for regression scripts, the behavior that must not change}}
Actual (bug):     {{the broken behavior; for regression scripts, what breaking would look like}}
Decided by:       {{the exact check that tells the two apart}}

Run:    run.py {{this file}}, or without the skill: python3 -I {{this file}} (qa/journeys/lib/README.md)
Output: ends with one "@@RESULT <VERDICT> <reason>" line. A "@@STOP ..." line (exit code 5) means the
        portal wants a person to act before sign-in (a password change, terms of use): stop and tell
        the user; never complete or work around that screen.
Trace:  send HTTP only through urllib or liferay.Portal, so run.py traces every request;
        s.state(key=value) for state the Publications probe cannot see (SKILL.md, "Writing Scripts").
"""

import os
import sys

# The skill's runner puts its scripts/ folder first on the path; without it, use the copy
# in qa/journeys/lib (run.py refreshes it on every run).
_root = os.path.dirname(os.path.abspath(__file__))
while _root != os.path.dirname(_root) and not os.path.isfile(os.path.join(_root, "lib", "liferay.py")):
    _root = os.path.dirname(_root)
sys.path.append(os.path.join(_root, "lib"))

import liferay  # noqa: E402

with liferay.Scenario("{{KEY}}") as s:
    portal = s.portal

    s.step("1.1 {{UI step}}")

    # Groovy for setup the API does not expose. A .part.groovy prints "@@VAR name value"
    # lines, which land in s.vars. It receives the dict below as ARGS.
    # s.groovy_file("setup.part.groovy", {"runId": s.run_id})
    # s.on_cleanup(lambda: s.groovy_file("cleanup.part.groovy", {"runId": s.run_id}))

    # Headless REST as the admin, or as another user with auth=(email, password).
    # status, body = portal.rest("POST", f"/o/headless-delivery/v1.0/sites/{site_id}/structured-contents", {...})
    # s.check("create returns 200", 200, status)

    s.step("N. Observe")

    # Browser check for what only the page shows. Its @@CHECK lines are printed here;
    # its own @@RESULT comes back as the first return value ("REPRODUCED", ...).
    # part, _ = s.browser("observe.part.mjs", url=s.vars["reviewUrl"])
    # s.check("images load in Review Changes", "NOT_REPRODUCED", part)

    # With no explicit s.verdict(...), any failed check means REPRODUCED.
