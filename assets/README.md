# QA Journeys

This folder is written by the **lpp-qa-scenarios** skill for Claude Code. It turns the Jira exports in `qa/scenarios/*.json` into scripts that reproduce each ticket against a local Liferay portal. It also writes scripts that predict related bugs and regressions of the fix, runs them, and reports what happened.

The skill copies this file here on every run: edit the copy in the skill (`assets/README.md`), not this one.

## Resuming in a New Claude Session

Start Claude Code in the repository (the folder that holds `qa/`) and say what you want in plain words. Mention the skill so it is loaded, for example:

| You want to | Say |
|---|---|
| Run everything | "Use lpp-qa-scenarios." It goes over every ticket in `qa/scenarios/`: tickets without scripts get them written and run; tickets with scripts have all of them run again, unchanged. |
| See where things stand | "Use lpp-qa-scenarios: summarize the state of qa/journeys and what is left to do." |
| Process new tickets | Save the Jira JSON in `qa/scenarios/` and run everything: only the new tickets get scripts written. (Or name keys that have no file yet: it opens them in your browser to save.) |
| Re-run the tests on a new version or hotfix | Start that portal and run everything (or name tickets): it labels the run with the new version and compares with the last one (see "Re-running, Also on Another Version"). |
| Compare with another earlier run | "Use lpp-qa-scenarios to compare LPP-12345's latest run with the 2025.q1.14-hotfix-661 run." |
| Add more scripts | "Use lpp-qa-scenarios --more on LPP-12345" (optionally `--related 10 --regression 10`). |
| Start a ticket over | "Use lpp-qa-scenarios --force on LPP-12345" (regenerates every script, then runs them). |
| Only write scripts | "Use lpp-qa-scenarios --no-run" (tickets that already have scripts are left alone). |
| Score the predictions | "Use lpp-qa-scenarios to freeze and reveal LPP-12345 and score the predictions." |
| Browse the results | "Start the qa/journeys results server." |
| Use a Liferay repository you already have | "Use lpp-qa-scenarios with the source at ~/dev/projects/liferay-portal-ee" (or pass `--source <path>`): a worktree of it at the portal's build goes in `qa/source/`. |
| Read a release tag instead of the portal's build | "Use lpp-qa-scenarios with tag 2025.q1.15" (or pass `--tag 2025.q1.15`). |
| See which source is in use | "Which Liferay source is lpp-qa-scenarios using?" |
| Remove the source of an old build | "Use lpp-qa-scenarios to remove the source for 2025.q1.14-hotfix-661" (or `source.py remove <label>`, see "Liferay Source"). |
| Remove the test data the scripts kept | "Use lpp-qa-scenarios to clean up the data kept for LPP-12345." |

The skill reads the state from the files below, so a new session needs no other context. Before it changes anything it asks the questions that matter: the prediction mode, what to do with test data, whether to run against a portal that is not local, and, the first time a build needs its source, whether to make it from a Liferay repository of yours or to clone it (see "Liferay Source").

## Where Things Are

```
qa/.gitignore                    lists source/, so the Liferay source stays out of git (added by the skill)
qa/source/<label>/               the Liferay source at the portal's exact build, one folder per build
                                 (such as 2025.q1.14-hotfix-922): a worktree of your repository, or a clone
qa/scenarios/<KEY>.json          the Jira exports (input; never edited)
qa/scenarios/MISSED.tsv          which earlier ticket each missed LPP was missed from (you may edit it)
qa/journeys/
  README.md                      this file
  ENV.json                       the last probe: portal URL, version and hotfixes, the commit it runs, channels
  SOURCE.json                    the Liferay source the skill reads: its folder in qa/source/ and where it came from
  SUMMARY.md                     one row per script across tickets; regressions and new bugs first
  SCENARIOS.md                   every scenario under test, in plain words, with its latest result and the run
                                 (portal version and hotfix) it comes from; rewritten after every run
  <KEY>/
    REPORT.md                    start here: results, analysis, front matter (mode, cutoff, portal)
    SCENARIOS.md                 what each script tests, its batch and its latest result
    ticket.md                    the ticket as the scripts saw it (blind modes: as of the cutoff)
    CUTOFF.json, FIX.md/.json    when the fix landed, and what it changed and reaches
    reproduce.*                  the reported scenario
    related-NN-*.*               one hypothesis each: a related bug the ticket did not report
    regression-NN-*.*            one path the fix reaches, which must keep working
    runs/<label>/                results per portal version: ENV.json (version, hotfixes), verdicts,
                                 and per run a trace of the requests made and the Publications state
    COMPARE.md                   one label compared with another
    PREDICTIONS.json             frozen predictions (scored mode); HINDSIGHT.md: what happened later
    KEPT.tsv                     test data left in the portal, for cleanup
```

## Liferay Source

The skill reads Liferay's source to write scripts against APIs that exist in the version under test, and to analyze each fix: what it changed, what reaches it, and where the same bug may still live. Running existing scripts does not need it; writing new ones and revealing (scored mode) do.

**Where it lives.** In `qa/source/<label>`, at exactly the code the portal runs, as ordinary files: the skill reads and searches them directly. The label is the probe's, such as `2025.q1.14-hotfix-922`, so each build gets its own folder. When the skill runs inside a liferay-portal checkout, that checkout is the source instead: it is the code you are working on.

**Which commit that is.** Every probe records it (`revision` in `ENV.json`). A hotfix archive's `hotfix.json` names the build (`id`) and the commit it was built from (`git-revision`), which holds the hotfix's own changes that the release tag lacks. The skill uses that commit; when it cannot be fetched, the `fix-pack-fix-<build id>` tag; without a hotfix, the release tag (such as `2025.q1.14`). When a hotfix is installed but its `hotfix.json` cannot be read (no script console), the skill says that the release tag would lack the hotfix's changes. Probes recorded before this existed get the commit worked out from the hotfix data they already hold.

**Where the files come from**, best first:

1. **A worktree of a Liferay repository you have**: `$LIFERAY_PORTAL_SRC`, `~/dev/projects/liferay-portal-ee` (preferred: it has every fix, including EE-only ones), or `~/dev/projects/liferay-portal`. The skill asks once before using it, since it adds a worktree entry and a `refs/lpp/portal/<label>` ref to that repository's `.git`, and fetches the build into it when missing (a few MB). It never touches your working tree or branches. Takes seconds, no clone.
2. **A worktree of a clone the skill made earlier** that already holds the build: automatic.
3. **A shallow clone** of the build from `liferay/liferay-portal-ee` into `qa/source/<label>`: about 2 GB and a minute or so. Later builds can be worktrees of it.
4. **No source:** the scripts are written against long-standing APIs only, unchecked, and there is no fix analysis or reveal. Reports say so.

The choice is recorded in `SOURCE.json`. When the portal gets another hotfix, the next run makes that build's folder; scripts that already exist are simply run again.

**Keeping it out of your project's tools.** A build's source is about 112,000 files. The skill:

- adds `source/` to `qa/.gitignore` (creating the file), so `git status` and commits leave it out;
- adds `qa/**` to `source.formatter.excludes` in the project's `source-formatter.properties`, when the project has one and nothing there covers it yet (it does this on every run, source or not). Liferay's source formatter (`./gradlew formatSource`) must leave `qa/` alone: besides Liferay's own code in `qa/source/`, it holds the Jira exports, whose hash tells the skill when an export changed, and the scripts, whose hashes freeze the predictions in scored mode, so a reformat would make them look changed. The skill keeps the list's order and layout.
- in a Liferay Workspace, adds `qa/source/**` to `liferay.workspace.dir.excludes.globs` in `gradle.properties`, when nothing there covers it yet. Otherwise the workspace plugin includes every `build.gradle` in Liferay's source as a Gradle subproject, and `./gradlew` fails in the whole project.

These are changes to your project's files: commit them with your other changes, or revert them if you prefer.

Editors and language servers may still index the folder; exclude `qa/source` in their settings if they slow down.

**What it needs.** SSH access to `git@github.com:liferay/liferay-portal-ee.git` for the clone or the build fetch, and the GitHub CLI signed in (`gh auth status`) to find fix commits.

**What a shallow clone lacks, and how the skill makes up for it.** A worktree of your full repository has the whole history, so the skill can tell whether a fix commit, or a backported copy of it, is in the build. A shallow clone (and a worktree of one) holds the build's code but no history, so:

- before analyzing a fix, the skill finds the fix's commits by ticket key in the public `liferay/liferay-portal` (where master commits keep the same ids) and fetches just those, with their parents. A fix that exists only in EE cannot be found that way: the skill asks you for its commit ids.
- for a reveal (scored mode, after the freeze), it fetches the later commits that touch the fix's files or mention its key, from the public repository's main branch. Commits that exist only on release branches are missed, and the score says so.
- without history it cannot tell whether a fix commit is in the build (a hotfix carries backports with other commit ids; `FIX.md` says `unknown`): whether the portal has the fix comes from its hotfixes and the fingerprints of the running code, as always.

**Which hotfix has which fix.** Each hotfix archive lists the issues it fixes (`fixed-issues` in its `hotfix.json`). The portal does not show that list anywhere, so the skill has the portal read it from its own hotfix archives, through the script console, and records it with every run. `COMPARE` headers show it per portal (`LPD-83318 ✅ listed`). Hotfixes name the fix tickets (LPD), rarely the LPP itself. To check by hand: `python3 -I $S/hotfix.py LPD-83318`.

**Removing a build's source.** `python3 -I $S/source.py remove <label>`: it unregisters a worktree from its repository (and drops its `refs/lpp/portal/<label>` ref), and deletes a clone unless worktrees still use it. Deleting a worktree folder by hand leaves an entry in its repository until `git worktree prune`. The `.gitignore` and formatter entries stay, for the next build.

## Prediction Modes

The skill exists to **predict** what a fix breaks, so it asks how much of the fix's later history it may see:

- **scored** (recommended): write the scripts as if on the day the fix landed, freeze them, then reveal the later history (follow-up commits, later comments and links) and score the predictions as hits, partials and misses.
- **blind**: the same, without the reveal.
- **hindsight**: use everything. Good coverage, but no evidence that the skill can predict.

Each report records its mode and cutoff. Scripts added after a reveal are marked **hindsight** and are never scored. `--more` can add another frozen batch only while nothing has been revealed.

## Learning From Missed LPPs

When a later customer ticket turns out to be something the skill should have found from an earlier ticket's fix (a regression, or a sibling the fix left open), hand it to the skill:

```
/lpp-qa-scenarios --missed <later LPP> --from <earlier LPP>
```

It downloads the later ticket into `qa/scenarios/` like any ticket, and records the pair in `qa/scenarios/MISSED.tsv` (`missed`, `from`, `added`; you can also add a line there yourself, and the next run picks it up). The later ticket then gets its own journey, written before anything is learned from it, and is run, rerun and compared like any other ticket from then on. Then the skill decides whether it was really missed, by running: the later ticket's own reproduction script and the earlier ticket's scripts run on the same portals (one where the bug should show, one where it should not). If one of the earlier scripts fails exactly where the reproduction shows the bug, the tests may have caught it. Since two portals differ in more than one fix, it also has to have failed on the same request, in the same state (who, Publications on, which publication the user works in, the previewed publication's status). The runner records every request and that state in a trace next to each run's output, so this is decided from what the scripts did, not from what they say they test. Otherwise they missed it, and `missed/<later>/DECISION.md` (from `missed.py decide`) ranks the earlier scripts by how close they came, with what was different: the near misses. For a miss, it works out how the ticket relates to the earlier fix and diagnoses why it was missed. Then it folds a general rule into the skill and checks it: a fresh agent that knows nothing of the later ticket reruns the earlier ticket blind and writes its scripts, and one of them must now fail exactly where the later ticket's reproduction shows the bug. Its scripts are evidence only: every ticket stays its own journey. The post-mortem is `missed/<later>/MISS.md`. Each lesson is also catalogued in the skill's `references/lessons.md`, which generation never reads. A scored run on a ticket a lesson came from is flagged as contaminated.

## Re-running, Also on Another Version

Every plain run re-runs the scripts that exist. Each run against a portal is recorded under a **label** that names its version and hotfixes, as Control Panel > System Administration shows them (for example `2025.q1.14-hotfix-670`). Results of earlier labels are never overwritten by another version.

### What happens when you install another hotfix and run the skill

Say a ticket has runs on `2025.q1.14-hotfix-661` (without the fix) and `2025.q1.14-hotfix-670` (with it), and you install hotfix-680:

1. Start the portal. The skill never installs hotfixes or restarts the portal for you.
2. Run the skill (all tickets, or the ones you name). The probe names the run `2025.q1.14-hotfix-680`. Every script of the ticket runs again, unchanged, and its results go to `runs/2025.q1.14-hotfix-680/`. The skill asks once what to do with test data.
3. It compares with the **latest earlier label** only, here hotfix-670, and writes `COMPARE-2025.q1.14-hotfix-680.md`. Both portals should have the fix, so it is a **version comparison** (`compare.py --versions`): "did the new hotfix change anything?", not "did the fix work?". `REPORT.md` gets a row in `## Version Runs`; earlier comparisons stay as they are.
4. To see the whole effect of the fix as shipped in the new hotfix, ask for a comparison with the label without the fix as well (hotfix-661 here).

### Reading a comparison

The Before and After columns show each label's verdict: ✅ passed, ❌ bug observed, 🎲 flaky, 👀 needs a manual check, ⚠️ error, — not run under that label. The Outcome column names what changed, in **bold** when it needs a look.

Without the fix → with it (the first comparison):

| Script | Expected | Needs a look |
|---|---|---|
| `reproduce` | `FIXED` | **`NOT_FIXED`**; **`NO_BASELINE`** (did not reproduce without the fix, so it proves nothing) |
| `related-*` | `UNCHANGED` (works in both), `ALSO_FIXED` (the fix covers it too) | **`STILL_OPEN`** (a candidate new bug), **`REGRESSION`** |
| `regression-*` | `OK` | **`REGRESSION`**; `PRE_EXISTING` (broken in both) |

One fixed version → another (`--versions`, e.g. hotfix-670 → hotfix-680):

| Script | Nothing changed | The new version changed it |
|---|---|---|
| `reproduce` | `STILL_FIXED` | **`REGRESSION`**: the bug is back |
| `related-*` still open | **`STILL_OPEN`** | `ALSO_FIXED`: the new version fixed that variant |
| `related-*` working | `UNCHANGED` | **`REGRESSION`** |
| `regression-*` already broken | `PRE_EXISTING` | `CHANGED`: the new version repaired it |
| `regression-*` working | `OK` | **`REGRESSION`**: a new break |

Any kind can also be **`FLAKY`** (repeats disagree), **`MANUAL_CHECK`**, `ERROR`, or `NOT_COMPARED` (run under one label only).

The header shows both portals (⬅️ ➡️) with their hotfixes (🔧), and a 🧬 line on the fix's code:

- without the fix → with it: 🧬 names the changed classes that differ. **⚠️ code identical** means the fix is probably not deployed in the newer portal: the comparison is not trustworthy.
- version comparison: 🧬 says whether the fix's code is identical in both portals (expected) or changed between the versions.

Under the table, per script: 🔁 checks that flipped (`❌→✅`), 🆕 log, console or request errors only after, 🗑️ ones gone after, and ✏️ files of the script that changed between the runs (rerun both labels before trusting that row). Runs recorded before per-file hashes show a softer ✏️ note instead, which can also mean only that helpers were added to the folder.

### Things to know

- **Database resets.** Installing a hotfix sometimes resets the portal's database: settings such as Publications go back to their defaults, and data kept from earlier runs is gone, though `KEPT.tsv` still lists it. The scripts create their own data, so results are not affected.
- **Same version again.** Running again on a version that already has a label replaces that label's results. A label that was recorded on another version is refused (`@@LABEL_MISMATCH`), so versions never mix.
- **Changed APIs.** A script that fails on a new version because an API changed is reported as `ERROR`, a finding about the version. An adapted copy is added as a new script, so the old results stay comparable.

## Commands

The skill runs these itself. They are listed here for a quick look by hand, from the repository root, with `S=~/.claude/skills/lpp-qa-scenarios/scripts`:

```bash
python3 -I $S/probe_portal.py                          # portal version, hotfixes, label, channels
python3 -I $S/hotfix.py LPD-12345                      # is a fix listed in the installed hotfix?
python3 -I $S/source.py locate                         # the Liferay source in use, or hints to choose a tag
python3 -I $S/source.py checkout [--repo <repository>]  # qa/source/<label>: the probed portal's exact build (hotfix included)
python3 -I $S/source.py remove <label>                 # delete a build's folder under qa/source/
python3 -I $S/summarize.py --existing qa/journeys/KEY  # a ticket's scripts, batches, next numbers
python3 -I $S/instance.py ensure KEY                  # a portal instance at KEY.localhost (created when missing); list, delete NAME --yes
python3 -I $S/run.py --label LABEL qa/journeys/KEY     # run a ticket's scripts against the portal
python3 -I $S/run.py --virtual-host KEY qa/journeys/KEY  # ... in the KEY.localhost instance instead of the main one
python3 -I $S/compare.py --before A --after B [--versions] --out qa/journeys/KEY/COMPARE-B.md qa/journeys/KEY
python3 -I $S/serve.py --root qa/journeys              # browse this folder (Caddy, 127.0.0.1); --stop, --status
python3 -I $S/cleanup.py qa/journeys/KEY               # list kept test data; add --yes to delete it
```

The portal defaults to `http://localhost:8080` with `test@liferay.com` / `test`. Set `LIFERAY_URL`, `LIFERAY_USER` and `LIFERAY_PASSWORD` to change that.

Scripts run in the main portal instance, or in a separate one the skill asks about and creates: its host name always ends in `.localhost` (`http://lrhc-164477.localhost:8080`, admin `test@lrhc-164477.localhost` / `test`), which browsers resolve to this machine without an `/etc/hosts` entry. Groovy still runs in the main instance's script console (only its administrators have one) and switches to the other instance's company itself; REST, pages and the browser go to the instance's URL. Set `LIFERAY_VIRTUAL_HOST` to pick an instance without `--virtual-host`.

## Running a Script Without the Skill

The scripts import their runtime from `lib/` (`liferay.py`, `traces.py`, `browser/lr.mjs`), which the skill copies here before every run. So anyone can run one with Python 3 alone, from the repository root:

```bash
python3 -I qa/journeys/KEY/reproduce.py
LIFERAY_VIRTUAL_HOST=lrhc-164477 python3 -I qa/journeys/KEY/related-01-....py
LR_CLEANUP=always python3 -I qa/journeys/KEY/reproduce.py   # delete the test data afterwards
```

Scripts keep the data they create by default, with or without the skill, so you can look at it afterwards; `cleanup.py` removes it later (see "Commands").

If a script prints a line starting with `@@STOP` (exit code 5), the portal wants a person to act before anyone can sign in: change the admin's password, accept the terms of use, set a reminder question or verify an email address. Stop and deal with it yourself (sign in in a browser and complete the screen); whoever runs the script, person or agent, must never change the password or work around the screen. The skill's own runner stops the same way.

> **Hypersonic:** a portal on its embedded Hypersonic database (no database service enabled) often asks the admin to change their password again after a fresh start. Consider an actual database instead: MySQL, PostgreSQL, MariaDB, SQL Server or DB2. In Liferay Environment Composer, enable one in `gradle.properties`, such as `lr.docker.environment.service.enabled[mysql]=true`.

`lib/` also has `instance.py`, `cleanup.py`, `serve.py` and `setup_browser.py`, to create a `.localhost` instance, remove kept test data, and browse this folder with Markdown rendered, without the skill (`python3 -I qa/journeys/lib/instance.py ensure KEY`, `python3 -I qa/journeys/lib/cleanup.py --key KEY`, `python3 -I qa/journeys/lib/serve.py`; it starts a server, often a Docker container, so start it only on request, and stop it with `--stop`). `lib/README.md` lists the environment variables and these commands. Such a run prints the checks and the verdict, but records nothing (no trace, portal log, labelled results or `KEPT.tsv`). Browser parts (`.mjs`) also need Node.js with npm, and nothing installed by hand: the first one to run installs `playwright-core` at the version `lib/package.json` pins into `lib/node_modules/` (not committed) and downloads its Chromium build once per machine, printing `@@SETUP` lines (`python3 -I qa/journeys/lib/setup_browser.py` does it ahead of time; `LR_NO_AUTO_INSTALL=1` turns it off).
