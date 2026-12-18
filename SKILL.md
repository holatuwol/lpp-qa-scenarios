---
name: lpp-qa-scenarios
description: Turn the customer tickets in a repository's qa/scenarios/*.json (raw Jira exports) into scripts that reproduce each ticket against a running local Liferay portal (Groovy through the script console, headless REST / JSON-WS calls from Python, and Playwright browser checks from Node, mixed as the ticket needs), plus scripts that probe related, unreported variants of the same bug (found by sweeping the source for the pattern the fix changed) and regression scripts for the code paths the fix reaches; run them, compare runs with and without the fix, and write per-ticket reports. Use when the user asks to reproduce qa/scenarios tickets, generate repro scripts (Groovy or otherwise), check a ticket, fix or hotfix against the local portal, look for regressions or related bugs from a fix, or rerun the scenario reproduction in a repository, including rerunning existing scripts on a new portal version or hotfix.
---

# Ticket Reproduction Against a Local Portal

Turn every ticket in `qa/scenarios/` into scripts that run against a local Liferay portal: one that reproduces the reported steps, up to `--related` (default 20) that probe related failure modes the ticket did not report, and up to `--regression` (default 20) that guard the code paths the fix reaches against regressions. Run them, compare the results with and without the fix when both portals exist, and record what happened.

Scripts use whichever channel fits each step: Groovy in the script console, headless REST or JSON-WS from Python, or a real browser (Playwright, from Node). One runner executes all of them with the same verdict protocol and records the portal log while each runs.

The skill is meant to be rerun: in the same repository after new tickets arrive, and in other repositories that have a `qa/scenarios/` folder. That repository need not be a Liferay source checkout: step 1.4 then asks for one, or makes a shallow clone of a release tag.

`SKILL_DIR` below is the folder that holds this file (`~/.claude/skills/lpp-qa-scenarios`).

## Arguments

Everything is optional. Read them from the user's request.

- Ticket keys (`LPP-12345 LPP-67890`): process only these. Keys with no file in `qa/scenarios/` are downloaded first, through the user's browser (step 1).
- A bug described in words instead of a ticket: write it as a `PLACEHOLDER-N` ticket first (see "Describing a Bug Without a Ticket"), then process that key.
- `--force`: regenerate the scripts of tickets that already have them, from scratch, instead of only running them.
- `--more`: add scripts to tickets that already have them, keeping every existing script (see "Adding Scripts"). `--related N` and `--regression N` then count the scripts to add (default 20 each). Combine with ticket keys to choose the tickets; without keys, every ticket that has scripts.
- `--missed LATER --from ORIGINAL`: learn from a miss. `LATER` is an LPP raised after `ORIGINAL`'s fix shipped, which the skill should have derived from `ORIGINAL` and its fix. `LATER` is downloaded into `qa/scenarios/` like any ticket, the pair is recorded in `qa/scenarios/MISSED.tsv`, and `LATER` gets its own journey as a normal ticket. Then the skill diagnoses why it missed `LATER`, folds a general rule into this file, and checks that rule by a blind re-derivation (see "Learning From a Missed LPP"). Repeat `--missed` for several later tickets of one original. Other tickets are left alone.
- `--no-run`: write scripts only; do not contact a portal. Tickets that already have scripts are then left alone.
- `--channels groovy,rest,browser`: restrict the channels (default: all that `probe_portal.py` reports as working).
- `--source DIR`: a liferay-portal(-ee) repository of the user's to make the source from: a worktree of it at the portal's build goes in `qa/source/` (step 1.4); recorded for later runs.
- `--tag TAG`: check out this release tag (such as `2025.q1.14`) instead of the probed portal's build (step 1.4).
- `--url`, `--user`, `--password`: the portal to run against, and its default instance's administrator (whose script console runs the Groovy). Defaults: `LIFERAY_URL`, `LIFERAY_USER`, `LIFERAY_PASSWORD`, then `http://localhost:8080`, `test@liferay.com`, `test`.
- `--virtual-host NAME`: the portal instance to reproduce in. `localhost` means the main (default) instance; any other name is a separate instance whose virtual host is `NAME`, with `.localhost` appended when missing (`LRHC-164477` becomes `lrhc-164477.localhost`). When not given, ask (step 1.3).
- `--related N`: the number of related-issue scripts per ticket (default 20, at most 100).
- `--regression N`: the number of regression scripts per ticket (default 20, at most 100; 0 when the ticket names no fix).
- `--before-url`, `--after-url`: a portal without the fix and one with it; runs both and compares (step 8). With only `--url`, the skill labels the run by whether that portal has the fix, and offers the other half.
- `--cleanup always|on-pass|keep`: what scripts do with the data they create. `always` deletes it; `on-pass` keeps it when a script finds a bug or errors, so you can inspect it; `keep` never deletes. Default `keep`, with or without the skill (`LR_CLEANUP` overrides it); do not ask. `MANUAL_CHECK` scripts always keep their data.
- `--repeat N`: run every script N times per portal (default 1; 3 when the ticket calls reproduction inconsistent).
- `--mode blind|scored|hindsight`: how much the skill may know about what happened after the fix (see "Prediction Modes"). When not given, ask (step 1).
- `--cutoff ISO`: the blind cutoff, instead of the moment the fix landed (step 2).
- `--no-serve`: do not start the Caddy server that serves `qa/journeys/` for browsing (step 2).

## What a Run Does by Default

A plain run goes over **every ticket** in `qa/scenarios/` (or only the keys named) and sorts each one by its folder `qa/journeys/<KEY>/`:

- **No scripts yet** (no `reproduce.*`, `related-*` or `regression-*` file): **generate and run.** Steps 2–7, then 8 and 9.
- **Scripts present:** **run them, all of them, unchanged.** Do not extract the ticket again, analyze the fix again or write scripts; go to step 7 as described in "Running Existing Scripts", which also compares with the earlier runs, then step 9.

Every ticket's scripts run on every plain run, so the latest results always match the portal that is up. Only these change the default: `--force` (regenerate, then run), `--more` (add scripts, run only those), `--missed` (add a missed LPP and learn from it; other tickets are left alone), `--no-run` (generate only; tickets with scripts are skipped), and ticket keys (limit the run to them).

A ticket listed in `qa/scenarios/MISSED.tsv` is a normal ticket as well: it is generated or run like the others. When its post-mortem has not been done yet (no `qa/journeys/<from>/missed/<KEY>/MISS.md`), it follows in the same run, after the ticket's own journey ("Learning From a Missed LPP"). Adding a line to `MISSED.tsv` by hand therefore works like `--missed`.

Before you start, tell the user which tickets will be generated, which will only be run, and which missed LPPs will get a post-mortem. When a ticket with scripts has a changed export (`extract_tickets.py --dry-run` prints a sha that differs from `source_sha` in its `REPORT.md`), still only run it, and tell the user they can pass `--force` to regenerate it from the new export. A folder with scripts but no `REPORT.md` (an interrupted run) is run like any other, then gets its report in step 9.

## Prediction Modes

The point of the related and regression scripts is to **predict** what a fix will break before anyone finds out. Everything after the fix is hindsight: later comments on the ticket, links to tickets filed later (often the regressions themselves), follow-up commits under the same key, later commits to the same files, and branches the fix was later carried to with adjustments. A script written after seeing any of that is not a prediction, even when nobody meant to cheat, so its success says nothing about whether the skill can predict.

- **`scored`** (recommended): work blind, freeze the scripts, then reveal what actually happened after the cutoff and score the frozen predictions against it. This is the only mode that measures the skill.
- **`blind`**: work blind and stop. The predictions are honest, but unscored.
- **`hindsight`**: use everything, including the later history. Useful for the best possible test coverage of a known fix, but every report says `mode: hindsight` and its results are not evidence that the skill can predict.

The cutoff is the moment the fix landed (`analyze_fix.py --print-cutoff`), unless the user gives `--cutoff`. When a ticket names no fix, there is nothing to predict against: there is no cutoff, and the mode only changes what the report says.

### Blind Rules

In `blind` and `scored` mode, until the freeze in step 8a, you and every subagent:

- read the ticket only through the blind `ticket.md` (step 2). Never open `qa/scenarios/*.json`, `HINDSIGHT.md`, or another ticket's folder.
- never open `SKILL_DIR/references/lessons.md`, `qa/scenarios/MISSED.tsv` or any `missed/` folder: they name later tickets and what went wrong after fixes. The rules learned from them are already in this file.
- fetch no linked ticket other than the fix ticket (step 1), and extract that one with the same `--cutoff`.
- read source only as of the cutoff: `git show <at>:<path>`, `git grep -e <pattern> <at> -- <paths>`, and `git log <at>`. Never search the working tree, `git log --all`, `git branch --contains`, or anything dated after the cutoff; the checked-out branch may be later than the fix. To check an API signature against the version the portal runs, you may read that one file at the portal's tag, and nothing else there.
- do not search the web, Jira, GitHub or Slack for the fix key, its files or its symptom. The only GitHub access allowed is `source.py fetch-fix` (its output is a count); `source.py history` is for the reveal.
- write down nothing you know from outside these sources about how the fix turned out. If you recognize the fix's later history anyway, tell the user, and record the run as `hindsight`.

Hand subagents these rules word for word, with the `at` revision and the cutoff.

## Output Layout

```
qa/scenarios/
  <KEY>.json                    the Jira exports: the input, missed LPPs included
  MISSED.tsv                    missed<TAB>from<TAB>added: the earlier ticket each missed LPP was missed from
qa/.gitignore                   lists source/ (added by source.py checkout)
qa/source/
  <label>/                      the Liferay source at the portal's build (such as 2025.q1.14-hotfix-922): a worktree
                                of a repository the user has, or a shallow clone (source.py checkout)
qa/journeys/
  ENV.json                      probe_portal.py output for the last run, including system_admin (generated)
  SOURCE.json                   the Liferay source to read: its qa/source folder, build, and the repository it is a worktree of (source.py checkout)
  README.md                     how to resume, rerun and extend this work (copied from assets/README.md)
  lib/                          the runtime the scripts import (liferay.py, traces.py, browser/lr.mjs), and instance.py,
                                cleanup.py, serve.py (with caddy/) and setup_browser.py, copied by run.py before every
                                run, so scripts run, instances and kept data are managed, and the folder is browsed,
                                without the skill. package.json pins playwright-core and .gitignore keeps node_modules/
                                out of git: commit both. A clone sets itself up on the first browser part (see step 2)
  SUMMARY.md                    one row per script, across all tickets
  SCENARIOS.md                  every scenario under test, across all tickets, with the run each result is from (generated)
  <KEY>/
    ticket.md                   readable extract of the Jira JSON; blind modes: as of the cutoff (generated)
    CUTOFF.json                 analyze_fix.py --print-cutoff output: cutoff, at, fix commits (blind modes; generated)
    PREDICTIONS.json            hashes and hypotheses of the frozen scripts (scored mode; generated)
    HINDSIGHT.md                what happened after the cutoff, for scoring (scored mode; generated)
    FIX.md, FIX.json            analyze_fix.py output: changes, blast radius, sibling candidates (generated)
    reproduce.<groovy|py|mjs>   the reported scenario
    related-01-<slug>.<ext>     one hypothesis per script
    regression-01-<slug>.<ext>  one code path the fix reaches, on its normal path
    <name>.part.<groovy|mjs>    helpers a .py scenario runs (never run alone)
    diagnostics/                Groovy (and SQL) for a customer to find or fix affected data on their own portal;
                                every Groovy one loops over CompanyLocalServiceUtil.forEachCompanyId (see "Writing Scripts")
    REPORT.md                   analysis, hypotheses, run results
    SCENARIOS.md                what each script tests, in plain words (generated from script headers)
    *.out.txt                   full output of the last run (generated)
    KEPT.tsv                    test data scripts kept, by run id, for cleanup.py (generated)
    *.portal-log.txt            ERROR/WARN entries logged during the run (generated)
    *.fetch/, *.artifacts/      pages saved by @@FETCH, screenshots and HTML (generated)
    runs/<label>/               labelled runs (before, after) for compare.py, each with its trace (generated)
    COMPARE.md                  compare.py output (generated); COMPARE-<label>.md for version reruns
    missed/<LATER>/             the post-mortem of a later LPP this ticket missed (never read while generating);
                                LATER's own journey is qa/journeys/<LATER>/, like any ticket's
      ticket.md                 LATER's full extract, for the post-mortem (its journey may have a blind one)
      FIX.md, FIX.json          analyze_fix.py output for its fix, when it has one (generated)
      DECISION.md               missed.py decide: whether ORIGINAL's scripts tracked LATER's reproduction
      MISS.md                   the post-mortem: decision, relation, diagnosis, rule, validation
      validation/attempt-N/     the blind subagent's ticket.md, analysis, ranked hypotheses and scripts,
                                their runs/, and DECISION.md (evidence only, never a journey)
```

## Workflow

### 1. Orient

1. Make sure every ticket to process has a `qa/scenarios/<KEY>.json`. Ignore other files, such as `*:Zone.Identifier`. When the user named keys that have no file, or there is no `qa/scenarios/` at all, download them with the Jira session of the user's Firefox, which is already signed in to Jira (never ask for a password, API token or cookie), without asking:

   ```bash
   python3 -I SKILL_DIR/scripts/request_tickets.py fetch KEY [...]
   ```

   It reads the `tenant.session.token` cookie that Firefox keeps for the Jira host (`scripts/firefox_cookies.py`: Windows Firefox through WSL, then Linux Firefox; `FIREFOX_PROFILE` picks one profile; it never writes to the profile), requests each missing key from the Jira REST API, and writes the same JSON a saved page would hold to `qa/scenarios/<KEY>.json`. `SAVED` and `ALREADY` mean the file is there. `NOT_FOUND` means Jira has no such ticket, or this session cannot see it: tell the user. When it exits with 2 (`LOGIN`: Firefox has no Jira session, or it expired), open the Jira site in Firefox (`wslbrowser https://liferay.atlassian.net` under WSL, `xdg-open` elsewhere, in the background), ask the user (with the question tool when you have one) to sign in there and wait about 15 seconds so Firefox writes its session to disk, then run `fetch` again, once; do not loop. It only reads from Jira.

   Only when the user does not use Firefox, or `fetch` still cannot sign in, fall back to having the browser save each page:

   ```bash
   python3 -I SKILL_DIR/scripts/request_tickets.py urls --open KEY [...]
   ```

   It prints the Jira REST URL for each missing key and opens it in the user's default browser (from WSL, the Windows browser). Ask the user to save each page that opens (Ctrl+S, keeping the `.json` name), then to tell you when they are done. List the URLs in your message too, in case a tab did not open. Then collect the files from the download folders:

   ```bash
   python3 -I SKILL_DIR/scripts/request_tickets.py collect KEY [...]
   ```

   `SAVED` copied the file to `qa/scenarios/`. `LOGIN` means the browser saved a sign-in or error page: ask the user to sign in to Jira, then save it again. `MISSING` means no new file was found: ask where the browser saved it, and pass that folder with `--downloads`. Continue with the tickets you have, and say which ones are still missing.

   After step 2, look at each ticket's **Links** for the fix ticket (`is fixed by LPD-...`) and closely related tickets (`relates`). In `blind` and `scored` mode the blind `ticket.md` shows only the fix link: offer to fetch only the fix ticket (`request_tickets.py fetch`, with `--scenarios` as below), and extract it with the same `--cutoff`. In `hindsight` mode, offer to fetch any of them the same way: their descriptions and comments often explain the root cause, and they feed steps 3 and 5. Save them as `qa/scenarios/<KEY>.json` only when the user wants them processed as tickets too; otherwise collect them into `qa/journeys/<ticket>/linked/` with `--scenarios`, and read them with `extract_tickets.py --scenarios qa/journeys/<ticket>/linked --out qa/journeys/<ticket>/linked`.
2. **Ask how to proceed**, unless the user passed `--mode` or no ticket will have scripts generated in this run (tickets that already have scripts keep the mode recorded in their `REPORT.md`). Ask once per run, before anything is extracted, with one question (use the question tool when you have one). Say what was found: which tickets name a fix (`extract_tickets.py --fixes` prints `KEY<TAB>fix keys`; it reads only the links), and that the source holds the fix's later history. Offer:
   - **Blind, then score (recommended):** scripts are written from what was known when the fix landed, frozen, then compared with what actually broke later. Measures whether the skill predicts regressions.
   - **Blind only:** the same, without looking at the later history at all.
   - **Use everything (hindsight):** reads later commits, comments and linked tickets too. Best coverage of a known fix, but it cannot show that the skill predicts anything.

   When no ticket names a fix, do not ask: use `blind` and say that there was no later history to hide. Record the mode in every report.
3. **Choose the portal instance, then probe the portal** (skip both with `--no-run`). Unless the user passed `--virtual-host`, ask once per run, before the probe, with one question (use the question tool when you have one): reproduce in
   - **the main portal instance** (`localhost`), as the scripts always did; or
   - **a separate portal instance** (recommended): a company of its own, so nothing the scripts create or change, such as instance settings, Publications, users, roles and sites, touches the main instance, and a bug that depends on the company (the default company id, its guest site, its settings) shows up too. Its host name always ends in `.localhost`: the user types only the name, and `.localhost` is appended. Suggest the ticket key in lower case (`lrhc-164477.localhost`) when the run covers one ticket; with several, one instance for the run, named by the user.

   When an earlier run recorded an instance (`virtual_host` in `qa/journeys/ENV.json` or in a ticket's `runs/<label>/ENV.json`), offer that one first. For a separate instance, create it, or find it when it exists already:

   ```bash
   python3 -I SKILL_DIR/scripts/instance.py --url "$URL" ensure <name>
   ```

   It prints `@@INSTANCE <host> companyId=<id> url=<url> admin=<email> created|existing`. It creates the instance through the headless API as the main instance's administrator: web id, virtual host and mail domain are all the host name, and the portal adds its default admin `test@<host>` with password `test`. Then it signs in at `http://<host>:<port of --url>` to check. `*.localhost` needs no `/etc/hosts` entry: browsers resolve it to this machine, and the skill's Python and Node helpers do the same. Tell the user the instance's URL and admin. Then pass `--virtual-host <host>` to `probe_portal.py`, every `run.py` call of the run, and `cleanup.py`; for the main instance, pass nothing. The script console only runs in the main instance, for its administrators, so Groovy still runs there and switches to the instance's company itself (see "Writing Scripts"); REST, JSON-WS, fetched pages and the browser go to the instance's URL, as its admin. Never delete an instance unless the user asks (`instance.py delete <name> --yes` deletes everything in it).

   ```bash
   mkdir -p qa/journeys && python3 -I SKILL_DIR/scripts/probe_portal.py --url "$URL" [--virtual-host <host>] [--source <liferay source checkout>] > qa/journeys/ENV.json
   ```

   It reports the portal version, the version and hotfixes exactly as **Control Panel > System Administration** shows them (`system_admin`: `releaseInfo`, `patches`; read from that page with the admin session, so it works even when the script console is disabled), the issues each installed hotfix fixes (`hotfixes`: the `fixed-issues` of the `hotfix.json` in each hotfix archive under `<liferay.home>/patching-tool/patches`, read by a Groovy script through the script console, since the portal's API does not expose them; `python3 -I SKILL_DIR/scripts/hotfix.py KEY ...` checks keys directly), the commit the running code was built from (`revision`: the `git-revision` and build `id` from the shown hotfix's `hotfix.json`, else the release tag; `revision.warning` when a hotfix is installed but its metadata could not be read, so the release tag would lack its changes), and which channels work: `groovy` (script console enabled), `headless`, `jsonws` and `browser`. When `browser` is false, run `python3 -I SKILL_DIR/scripts/setup_browser.py` once; it uses a cached `playwright-core` and needs no network. If it still fails, ask the user before running it with `--install`, which downloads. Plan only with the channels that work, and say in each report which ones were missing.
4. **Find the Liferay source**, because every script must use APIs that exist in the version being tested, and the fix analysis reads the fix's commits. Only tickets that get scripts generated, and reveals (step 8a), need it: a run that only runs existing scripts skips this step.

   ```bash
   python3 -I SKILL_DIR/scripts/source.py locate
   ```

   **The source is the code the portal runs, in `qa/source/<label>`.** The probe recorded the build (`hints.portal_revision`: the hotfix's `git-revision`, else the release tag; `hints.portal_label`, such as `2025.q1.14-hotfix-922`; `hints.portal_hotfix`, `hints.portal_build_id`). `locate` prints the source to use, the first at the build of: the current directory when it is a liferay-portal checkout (`portal-kernel/` and `modules/apps/` at the root: the code the user works on), then `qa/source/<portal label>`, then the source recorded in `qa/journeys/SOURCE.json` when it is under `qa/source/`, then a store (below) whose `HEAD` is exactly the build commit (`"how": "store at build"`). `revision_matches` says whether it is at the portal's build: the exact hash, the hotfix's `git-revision`; a release tag the source happens to hold is not the build (`matches_fallback`). Use it, and record its path, label and `revision` (and `worktree_of`) in each report. When the current directory is a checkout that is not at the build (`revision_matches` false), it is not the source: check out the build (below), and read the current directory only to answer questions about the user's own changes.

   **Do what `next` says, and read no other source.** When the source is not at the build, make a worktree at the build (`checkout` below, asking the user first when it writes into their repository); never read the build, a release tag or another revision with `git show <rev>:<path>` or `git grep <rev>` instead of checking it out, even to avoid asking: a tag lacks the hotfix's changes, and the scripts must be written against the code the portal runs. `git show` and `git grep` on a revision are only for the Blind Rules' reads at `at` inside the checked-out source, and for history (fix diffs, `git log`). Never read the working tree of a checkout `locate` did not return as `found`: a checkout at another commit (an older master, a release tag without the hotfix) explains code the portal does not run. `"build": {"known": false}` (each store's `has_build` is then `null`, not `false`) means the probe has not recorded the build, usually because it failed: fix the probe and run `locate` again before you read any source. A store's `has_build` is true only when it holds the exact build commit; `has_fallback` names a fallback it holds instead (such as `release-tag`), which `checkout` uses only when it cannot fetch the exact commit.

   When it prints `"found": false` (exit code 2), or the found source is not at the build (a new hotfix since the last run), make it:

   ```bash
   python3 -I SKILL_DIR/scripts/source.py checkout [--repo <repository>] [--tag <tag> | --revision <commit>]
   ```

   It checks out the probed build (or `--tag`, `--revision`) into `qa/source/<label>`, adds `source/` to `qa/.gitignore`, excludes `qa/**` from the project's source formatter and, in a Liferay Workspace, `qa/source/**` from its Gradle build (`source.py exclude`, step 2), records it in `SOURCE.json`, and reuses the folder when it is already there. When no `--tag` or `--revision` is given, it takes the hotfix's `git-revision` when the repository has it, else fetches it, else falls back to its `fix-pack-fix-<build id>` tag, then the release tag, each fallback printed as a `note:`; a fallback taken from what the repository already holds, because the fetch failed, prints a `warning:`, and `SOURCE.json` records the kind used (`revision_kind`). With any `revision_kind` other than `git-revision` on a hotfix portal, say in each report that the source lacks the hotfix's changes. With `hints.portal_revision_warning`, tell the user the source would be the release tag without the hotfix's changes. On `@@EDITED`, tell the user what it added to their `source-formatter.properties` or `gradle.properties` (step 2).

   Where the files come from, in this order:
   - **A worktree of the user's repository** (`--repo`): `locate` lists the candidates in `stores` (`$LIFERAY_PORTAL_SRC`, `~/dev/projects/liferay-portal-ee`, preferred since it has every fix, then `~/dev/projects/liferay-portal`, and the repository recorded earlier), each with `has_build`. **Ask the user once** before using one, naming it and what it writes: a worktree entry and a `refs/lpp/portal/<label>` ref in its `.git`, and, when `has_build` is false, a fetch of the build from `git@github.com:liferay/liferay-portal-ee.git` (a few MB into a full repository). It never touches the repository's working tree or branches. A few seconds and about 1.5 GB of files, no clone. With `--source DIR` from the user, use `--repo DIR` without asking. The skill is shared: keep this order, and do not add paths of your own machine.
   - **A worktree of a clone the skill made** (automatic without `--repo`): a clone under `qa/source/`, or a legacy one in `~/.cache/lpp-qa-scenarios`, that already holds the build.
   - **A shallow clone into `qa/source/<label>`** (without `--repo`, when no clone holds the build): depth 1 from `liferay/liferay-portal-ee`, about 2 GB and a minute or so, with the user's GitHub access. Ask before the first one, unless the user passed `--tag`; later builds can be worktrees of it (`--repo qa/source/<label>`, a small fetch).
   - **No source**, when the user declines: write against the ticket's **Affects Versions**, use only long-standing portal-kernel APIs, check each one on the running portal (the script console, `/o/openapi/openapi.json`), say in each report that the APIs were not checked against source, and skip the fix analysis (`FIX.md`) and the reveal. Do not read a checkout at another commit instead.

   Read and search the source as files in `qa/source/<label>`; it is the skill's own folder. In blind mode the Blind Rules still apply: it is the portal's build, after the cutoff, so read the source at `at` with `git -C qa/source/<label> show <at>:<path>` and `analyze_fix.py --at <at>`, never its files. `source.py remove <label>` deletes a build's folder (a worktree is unregistered from its repository; a clone is kept while worktrees use it).

   **The user's repository stays theirs**: never check out, switch, reset, pull or edit it, and ask before `source.py fetch-fix` or `history` writes refs into it (for a worktree, `--repo qa/source/<label>` writes into the repository it belongs to). When a full repository lacks the fix commits (`analyze_fix.py` finds none), ask the user to fetch (`git fetch <remote>`), or to let `source.py fetch-fix` add them under `refs/lpp/`.

   **A shallow source has no history** (`"shallow": true`: a clone, or a worktree of one): the fix commits are not in it. Before each `analyze_fix.py` call for a fix key (steps 2 and 3), fetch them; it prints only how many it fetched, so it is safe in blind mode:

   ```bash
   python3 -I SKILL_DIR/scripts/source.py fetch-fix --repo <source> --key <FIX-KEY>
   ```

   It finds them with GitHub commit search in the public `liferay/liferay-portal` (needs `gh` signed in), where master commits keep their ids, and fetches each with its parent. When it finds none (an EE-only fix), ask the user for the commit ids and pass them with `--commit`. In a shallow source, `HEAD` is the tag or the hotfix build: whether the portal has the fix comes from its hotfixes and the fingerprints, not from `HEAD` (`FIX.md` says `unknown` for it).

   Compare the source with the running portal (`portal.releaseInfo` in the probe against the checkout's branch and commit date). When they differ, the portal is what the scripts run against: check signatures against the portal's version (its tag or branch, when you can find it), and use the running portal's `/o/openapi/openapi.json` for REST.
5. Read `SKILL_DIR/references/channels.md` and `SKILL_DIR/references/groovy-patterns.md` once per run. The first covers when to use which channel and the REST and browser patterns; the second covers how the console runs a script (Groovy 2.4, `out`, the class loader), the verdict protocol, and the patterns for users, sites, Publications, async work and API discovery.

### 2. Extract the Tickets

In `hindsight` mode, or for a ticket that names no fix:

```bash
python3 -I SKILL_DIR/scripts/extract_tickets.py --scenarios qa/scenarios --out qa/journeys [KEYS...]
```

In `blind` and `scored` mode, for each ticket that names a fix, find when the fix landed, then extract the ticket as it stood then:

```bash
mkdir -p qa/journeys/<KEY> && python3 -I SKILL_DIR/scripts/analyze_fix.py --print-cutoff --repo <source> --key <FIX-KEY> > qa/journeys/<KEY>/CUTOFF.json
python3 -I SKILL_DIR/scripts/extract_tickets.py --scenarios qa/scenarios --out qa/journeys --cutoff <cutoff> <KEY>
```

`CUTOFF.json` holds `cutoff` (when the fix landed), `at` (the commit that holds every fix commit: read the source there) and the fix commits. It names no later commit. With `--cutoff` from the user, still take `at` from it, and pass the user's date to `extract_tickets.py`. The blind `ticket.md` leaves out later comments and pull requests, the resolution, and every link but the fix; fields without dates (description, steps) are shown as they are now.

Then copy the guide for people who resume this work in a later session, replacing any older copy:

```bash
cp SKILL_DIR/assets/README.md qa/journeys/README.md
python3 -I SKILL_DIR/scripts/run.py --copy-runtime qa/journeys
python3 -I SKILL_DIR/scripts/source.py exclude
```

`--copy-runtime` copies the runtime the scripts import (`liferay.py`, `traces.py`, `browser/lr.mjs`), plus `instance.py`, `cleanup.py`, `serve.py` with its Caddy config, and `setup_browser.py`, to `qa/journeys/lib/`. It also writes `lib/package.json`, pinning `playwright-core` to the skill's version, and `lib/.gitignore` (`node_modules/`), and copies the skill's `node_modules/playwright-core` into `lib/` when its version changed, so this machine downloads nothing. `node_modules/` is never committed. In a clone, the first browser part (`lr.mjs`) runs `lib/setup_browser.py`, which installs the pinned `playwright-core` with npm and downloads its Chromium build, printing `@@SETUP` lines; Python, Groovy and REST scripts need only Python 3. So when the user, or another agent, runs scripts in a clone, nothing needs installing by hand: run the script, and if a part ends `@@RESULT ERROR the browser could not be set up`, report the `@@SETUP` lines. The setup never runs `install-deps` (root): when Chromium lacks system libraries, ask the user. When the skill itself has no `playwright-core` yet, `setup_browser.py` takes the one a repository's `qa/journeys/lib/node_modules` already installed. with a README on running scripts without the skill. `run.py` also does it before every run, so the copy always matches the skill that last ran the scripts; never edit it.

Do this on every run, including `--more` and reruns. Never edit the copy: change `SKILL_DIR/assets/README.md` when the workflow changes. `exclude` adds `qa/**` to `source.formatter.excludes` in the project's `source-formatter.properties`, when it has one and nothing there covers `qa/` yet, and drops entries it now covers (such as `qa/source/**`). Liferay's source formatter (`./gradlew formatSource`) must not touch anything in `qa/`: reformatting a frozen script changes its hash and unfreezes the prediction (step 8a), reformatting a Jira export changes its `source_sha`, and `qa/source/` is Liferay's own code. On `@@EDITED`, tell the user once that their `source-formatter.properties` changed and why; it is their file to commit or revert. In a Liferay Workspace (`settings.gradle` applies `com.liferay.workspace`), `exclude` also adds `qa/source/**` to `liferay.workspace.dir.excludes.globs` in `gradle.properties`: the workspace plugin otherwise includes every `build.gradle` under `qa/source/` as a subproject, and Liferay's own build files fail to evaluate, breaking every `./gradlew` command in the project. On `@@EDITED gradle.properties`, tell the user the same way.

Then, unless the user passed `--no-serve`, serve the output so it can be browsed while you work:

```bash
python3 -I SKILL_DIR/scripts/serve.py --root qa/journeys
```

It starts Caddy (a local `caddy` binary, otherwise the `caddy:2` Docker image) on `127.0.0.1`, read-only, with Markdown rendered as HTML (front matter as a table, `?raw=1` for the source), and prints `@@SERVE <url>`. It is idempotent: when a server for this folder is already running it prints that URL instead, so call it on every run. Files written later appear without a restart. Tell the user the URL. On `@@SERVE_UNAVAILABLE`, mention the reason once and carry on; serving is a convenience, never a reason to stop.

The extract script prints one line per ticket: `KEY  source-sha  path/to/ticket.md  summary`. Work from `ticket.md`, not the JSON: it holds the summary, components, affected versions, links, steps to reproduce, current and expected behavior, the environments it was reproduced on, the fix PRs, and the human comments.

**Choosing what to process.** Extract only the tickets that get scripts generated in this run (see "What a Run Does by Default"): extracting again would overwrite the `ticket.md` that existing scripts were written from. With `--more`, process the named tickets (or every ticket with scripts) as described in "Adding Scripts". With `--force`, regenerate the named tickets (or all of them); when the chosen mode is blind and a ticket's existing scripts were written in `hindsight` mode, move its folder aside first (ask), since blind scripts cannot be written next to hindsight ones.

When more than one ticket needs work, give each ticket's steps 3–6 to its own subagent (`general-purpose`); at the default counts a ticket has up to 41 scripts, so when `--related` plus `--regression` exceeds 20, split one ticket's scripts across subagents by kind (related, regression), each given the ranked list of hypotheses or risk pairs it owns, so that no two write the same scenario. Give it the ticket path, the mode, the source location and portal version from step 1, in `blind` and `scored` mode the "Blind Rules" word for word with the cutoff and `at` from `CUTOFF.json`, the probe output (`qa/journeys/ENV.json`), the paths to `channels.md`, `groovy-patterns.md` and the three templates in `assets/`, and the rules in "Writing Scripts", and have it write the scripts only. You run every script yourself, one at a time (step 7), because scripts can change portal-wide settings and must not overlap.

### 3. Analyze One Ticket

Before you write code, record the following in the `## Analysis` section of `REPORT.md`:

- **Symptom:** the observable difference between **Current Behavior** and **Expected Behavior**, reduced to something a script can check (a value, a count, a URL that resolves, an exception, a permission result, a rendered HTML fragment).
- **Step map:** every numbered UI step next to the server-side code behind it. In a source repository, find the `*MVCActionCommand`, headless resource or service that the screen calls, and use the same calls. Mark steps that are pure navigation as such.
- **Trigger conditions:** reproduction hints from the steps' notes and the comments (for example "inconsistent", "after rescheduling twice", "only with `/ja/`"). These become loops, locale variants and repeat counts in the script.
- **Fix:** when the links or comments name a fix ticket (`LPD-...`), analyze it in the source checkout that matches the portal:

  ```bash
  python3 -I SKILL_DIR/scripts/analyze_fix.py --repo <source> --key <LPD-KEY> \
      --out qa/journeys/<KEY>/FIX.md --json qa/journeys/<KEY>/FIX.json \
      [--until <cutoff> --at <at>]       # blind and scored modes: values from CUTOFF.json
  ```

  It finds the commits on every branch (cherry-picks counted once) and says whether HEAD contains them; with `--until` and `--at` it ignores later commits and branches, and searches the tree at `at` instead of the working tree. It lists the changed files by layer, the changed methods and the non-private methods that reach them, the entry points (servlet URL patterns, MVC command and portlet names, REST resources, JSP includers), the callers elsewhere in main source (the blast radius), and the sibling candidates (step 5). Then read the diff yourself (`git show <sha>`). The changed code is the faulty code path, and the fix's test, when it has one, shows the exact check that tells fixed from broken. Record whether the portal has the fix. The authority is the installed hotfix: the fix key is in its `fixed-issues` (`hotfixes` in `ENV.json`; a labelled run records it per label as `fix_keys`, `listed` or `not listed`). Hotfixes name fix tickets (LPD), rarely the LPP, so check the fix key. When the hotfixes cannot be read (`unknown`: no script console, or no archive on the portal), say so, and infer it from HEAD or the fingerprints, marked as inferred. A listed fix whose fingerprints did not change between two portals is listed but not deployed: report both facts. That predicts the verdict: `NOT_REPRODUCED` is the right result on a portal that has the fix.
- **Channel plan:** for each mapped step, the channel that builds it and, for the symptom, the channel that observes it, following the rule in `channels.md` (observe through the most faithful channel that can decide it; build through the cheapest that builds it correctly). When the fix diff changed web-layer code, the observing step must go through that layer. Every action in the ticket's steps is performed by the script, through some channel; a person never repeats a step. Plan for `MANUAL_CHECK` only when the end state is reached but no available channel can judge it (for example the check needs a human eye, or the browser channel is unavailable). The script then keeps the data and calls `look(url, correct, broken)` for each end state: what to open, what correct looks like, and what broken looks like. The browser version also takes a screenshot, so often the person need not open the portal at all. When the script cannot even reach the end state, that is a gap to close with another channel, or an `ERROR`, never a list of steps for a person.

### 4. Write the Reproduction Script

Pick the entry file from the channel plan, and copy its template from `SKILL_DIR/assets/`:

- `reproduce.groovy` (`template.groovy`): every step is server-side.
- `reproduce.py` (`template.py`): REST or JSON-WS, or any mix of channels; Groovy and browser steps go in `*.part.groovy` and `*.part.mjs` files next to it.
- `reproduce.mjs` (`template.mjs`): the click path itself is the subject.

The script must:

- Start with the template's header, every field filled in. `summarize.py` builds the scenario summaries from it (step 9), so write `Scenario` in plain words a support engineer or customer would recognize: what a person does and what they should see, with no class or API names. Put the technical detail in `Steps` and `Decided by`. Keep `Hypothesis` to the claim and its evidence (a code pointer, a sibling candidate from `FIX.md`, or a ticket).
- Follow the ticket's steps in order, one `step("...")` per mapped step, with the ticket's step number.
- Create everything it needs (site, user, documents, content), named with `RUN_ID`. Use existing data only when the ticket is about existing data, and then never change it.
- Repeat the trigger conditions from step 3 a fixed number of times when the ticket calls reproduction inconsistent, and check the symptom after each repetition.
- Decide the verdict from explicit `check(...)` calls that compare against the expected behavior, and print exactly one `@@RESULT` line. When what is shown can exist in more than one version (production and a Publication, an old and a new revision, two locales), make the versions differ in something a check can read (dimensions, a checksum, a text), and check which one is served, not only that something loads: the wrong version answers 200 as well.
- Register a cleanup for everything it creates and every setting it changes (for example enabling Publications), and print `@@CHANGED <setting> was=<old value>` after each setting change. Whether the cleanups run is the user's choice (`--cleanup`), so they must also be safe to skip.

### 5. Explore Related Issues

Write up to `--related` scripts (default 20; a larger value is capped at 100) named `related-NN-<slug>.<ext>` (`NN` counts from `01`; the hundredth is `100`), each with its own channel plan. Each one tests one hypothesis about a bug that shares the reported bug's root cause or code path but was not reported. Start from these sources, strongest first:

1. **The sibling candidates in `FIX.md`:** files that make the same calls the fix touched (anchors) but contain none of the identifiers the fix introduced (remedies). Read each one: decide whether it runs under the condition that caused the bug (for a fix that sets the locale from a `languageId` request parameter around a page lookup, any other lookup of a localized page made while a non-default locale is requested), and whether a caller already supplies the remedy, and for which data it does not. A builder that adds the remedy only under a condition (a parameter it appends only for some versions, types, flags or contexts) leaves it out for everything else, and a value stored once keeps the form it was built in when the data changes afterwards (made under one condition, changed under another). Script the bug's trigger with the data the builder gives no remedy: the reported trigger first, then every trigger the other hypotheses name. Reaching the same user context by a shortcut (switching it directly instead of the reported action that moves it) is another state, not a substitute. When the anchors or remedies are too broad or too narrow, rerun `analyze_fix.py` with `--anchor` and `--remedy`. A candidate that passes the reading becomes a script that reaches it through its own entry point; one that does not goes under `## Hypotheses Not Scripted` with the reason. Also consider what the sweep cannot see: other entity types, display contexts, and the remote and local variants of the service.
2. **Linked tickets:** a "relates to" ticket often names the same bug on another entity. Generalize from the pair. (Blind modes: only the fix ticket, as of the cutoff.)
3. **Variations of the scenario:** vary one factor at a time, for example:
   - Entity type: the same feature on another asset (web content, documents, blogs, pages, objects).
   - Locale and URL: non-default locale, localized URLs, right-to-left.
   - Lifecycle: schedule, unschedule, publish, revert, delete, restore from the Recycle Bin, version history.
   - Concurrency and repetition: the same step twice, two Publications editing the same entity, conflicting changes.
   - Permissions: a non-administrator role, guest, a site member without update permission.
   - Scope: an asset library, a child site, a second virtual instance.
   - Data shape: empty or very large values, special characters, many items (pagination limits).
   - Channel: the same action through another entry point (UI vs headless vs batch vs JSON-WS vs staging/export-import); a fix often lands in only one of them.
   - Request shape: the same resource through every URL form and parameter set the portal itself emits for it. Find the URL builders and request handlers the fix's path goes through (the helpers that build the URL, the branches that parse it) and list what they produce and accept: each path form (friendly, by id, by UUID, by title, short), and each optional query parameter (preview, version, download, image preview, thumbnail, mode, locale, cache busters), present, absent, empty or malformed. A fix often handles one form or parameter set and leaves the rest, and a check that only ever sends one shape cannot tell. Vary one at a time, and say in `Decided by` which exact form and parameters the deciding request used, so that runs can be compared request by request. Which form an entity stores (a widget, fragment, field or editor that embeds the resource) is a fact to read in its builder or to print from a script, never to assume: a form that reaches a branch the fix left alone is a hypothesis under the reported trigger, for each entity that emits it.
4. **Comments:** workarounds and "it also happens when..." remarks.

Rank the hypotheses by likelihood times impact and write the top `--related`. With the default of 20 you will usually need every source above; do not pad the count with near-duplicates of one hypothesis (one entry point with trivially different data): when fewer distinct hypotheses survive the reading, write fewer and say why in the report. List the rest in `REPORT.md` under `## Hypotheses Not Scripted`, each with one line on why it was skipped. Cut a hypothesis as covered by another only when both send the same request (form and parameter names) in the same state; when that depends on a builder you did not read, read it, or script the hypothesis. The header of each related script states the hypothesis, why it is plausible (with a pointer to the code or ticket), and what result would confirm it.

### 6. Guard Against Regressions

Skip this step when the ticket names no fix. Write up to `--regression` scripts (default 20; a larger value is capped at 100) named `regression-NN-<slug>.<ext>` (numbered like the related scripts). Each one exercises one path through the changed code that is **not** the bug's path, and checks the behavior that must stay the same after the fix. A failed check means a regression, so the verdict is `REPRODUCED` when the behavior broke and `NOT_REPRODUCED` when it held.

Derive them from `FIX.md`:

1. **What the fix changes for everyone.** Read each hunk and write down how its semantics changed, apart from the bug: a new default when an input is missing (an absent request parameter becomes `0` or blank), a thread local or context that is now set or reset (Publication, company, group, permission checker, locale), a condition that now lets through or stops other cases, an exception or `null` that is now handled differently, new work on a hot path (servlets, filters, rendering loops).
2. **Who is exposed to that change.** Go through the entry points and the callers (blast radius). For each one, ask whether it runs in a state the fix's author did not test: outside the feature (no Publications, a plain site, guest), inside it differently (the user works inside the feature's context rather than viewing it from outside), from another layer (a filter or `PortalImpl` calling a public method of the changed class), or with the input the fix now reads missing.
3. **Pick the riskiest pairs**, one per script, up to `--regression`; as with related scripts, write fewer rather than pad with near-duplicates, and write the normal-path check for each. Treat the request shape as part of who is exposed: when the changed code parses a URL or reads a request parameter, pair the change with each URL form and parameter combination that reaches it (the parameter absent, present, empty, malformed, combined with the other optional parameters the builders emit), not only the one the reported scenario sent. For example, a fix sets the locale from a `languageId` request parameter around a page lookup in a servlet, and that parameter is absent on most requests, where the lookup now falls back to a default instead of the locale the user chose. Regression candidates: the page still resolves for a guest on a site with one locale; it still resolves in the locale a signed-in user chose in their account, with no parameter; a filter that calls the same servlet method before the request reaches it still finds the page under a virtual host; the servlet's other URL forms, which do not go through the lookup, still work.
4. A regression script must pass (`NOT_REPRODUCED`) on the portal without the fix. When it fails there, the script is wrong or the bug predates the fix: fix the script, or report it as pre-existing, before you trust its result on the fixed portal.

List the pairs you did not script under `## Regression Risks Not Scripted`.

### 7. Run the Scripts

Skip this step with `--no-run`.

1. **Cleanup:** scripts keep the data they create (`keep`, the default of `run.py`, of scripts run without the skill, and of Groovy pasted into the console), so the user can inspect it. Do not ask. Use another mode only when the user asks for one (`--cleanup always` or `on-pass`), and then pass it to every `run.py` call of the run, including both labels in step 8. Kept data is listed in `KEPT.tsv`; settings a script changed stay changed (`@@CHANGED`). At the end of the run, name what was kept and offer `cleanup.py` (see "Removing Kept Data").
2. **Safety:** the scripts create and delete data. Run them only against a local or disposable portal. When the URL is not `localhost`, `127.0.0.1`, a `*.localhost` host or a host the user has named as a test environment, ask the user before running anything.
3. Run one script at a time, in the instance chosen in step 1.3 (`--virtual-host`, left out for the main instance):

   ```bash
   python3 -I SKILL_DIR/scripts/run.py --url "$URL" [--virtual-host <host>] qa/journeys/<KEY>/reproduce.py
   python3 -I SKILL_DIR/scripts/run.py --url "$URL" [--virtual-host <host>] qa/journeys/<KEY>      # reproduce.*, related-*, regression-*, in order
   ```

   With a virtual host, the runner prints `@@INSTANCE <host> url=<url> admin=<email>` first, and exits with `2` when it cannot sign in there (run `instance.py ensure` again). Labelled runs record the instance (`virtual_host` in `runs/<label>/ENV.json`); use the same instance for both labels of a comparison.

   Add `--label before` (the portal lacks the fix) or `--label after` (it has it) whenever the ticket names a fix, so that step 8 can compare the runs (`@@LABEL_MISMATCH` means the label was first recorded on another version or hotfix: stop and use a new label, see "Running Existing Scripts"), and `--repeat N` when requested or when the ticket calls reproduction inconsistent. A labelled run also records the portal version and its installed hotfixes as System Administration shows them (`system_admin` in `runs/<label>/ENV.json`), and fingerprints of the running bytes of every class and JSP that `FIX.json` lists. Every run, labelled or not, writes a trace (`<script>[.N].trace.jsonl`, see `scripts/traces.py`): each request the script made through any channel, with its status and who made it, snapshots of the Publications state (on or off, which publication each user works in, each publication's status) after every Groovy call, every Publications POST and around browser parts, and the checks. `missed.py` compares scripts by these traces.

   The runner prints the script's output and ends each script with `@@LOG <n>` (ERROR/WARN entries the portal logged meanwhile) and `@@VERDICT <script> <VERDICT>`. Exit codes: `0` ran, `1` a script raised an error or printed no verdict, `2` the portal is unreachable or sign-in failed, `3` the script console is disabled, `4` the browser could not start, `5` a person has to act on the portal first (`@@STOP`). On `2` or `3`, stop running, tell the user what to fix (start the portal, check the credentials, or enable Script Management), and still finish the reports with the verdicts marked `NOT_RUN`. On `4`, run `setup_browser.py`, then rerun; mark browser scripts `NOT_RUN` if it stays broken. On `5` (`@@STOP`), the portal put a screen between sign-in and everything else that only a person may complete: a password change for the admin, terms of use, a reminder question or email verification (`liferay.BLOCKING_SCREENS`). Stop the whole run and tell the user what the `@@STOP` line says. Never complete that screen, change or reset a password, edit the database or portal properties, or work around it any other way, even when it looks harmless. For a password change, also pass on the warning the `@@STOP` line ends with: it often happens when the portal runs on its embedded Hypersonic database, and the user should consider an actual database (MySQL, PostgreSQL, MariaDB, SQL Server or DB2; in Liferay Environment Composer, `lr.docker.environment.service.enabled[<database>]=true`). Suggest it; never switch the database yourself. Rerun once the user has dealt with it. `instance.py`, `probe_portal.py`, `cleanup.py` and `hotfix.py` stop with `5` and `@@STOP` the same way, and so does a script run without the skill (`qa/journeys/lib/README.md` says so).
4. When the result is a script bug (Groovy `unable to resolve class`, `No signature of method`, `MissingPropertyException`; REST `404` on the endpoint itself or `400` on the request shape; a browser `TimeoutError` waiting for a selector), fix the script and rerun it: check the signature in source, the path in the portal's OpenAPI, or the selector in a saved screenshot or HTML. Stop after three attempts and report `ERROR` with the last message.
5. Never edit a script to change its verdict. When a result looks wrong, examine the check, and report both what you saw and why you think the check is doubtful.
6. Read the evidence a run leaves besides the checks: new portal log entries (`*.portal-log.txt`), browser `@@CONSOLE` and `@@NET` lines, and screenshots (`@@SHOT`; open the one at the deciding step). A `NOT_REPRODUCED` with new exceptions in the log or failing requests is not clean: report it as such.
7. For each `@@FETCH`, read the saved HTML (`@@FETCHED <status> <bytes> <file> <path>`) to decide the checks that depend on it. Where needed, add a follow-up check in the script and run it again.

### 8. Compare With and Without the Fix

Do this when the ticket names a fix and you have, or can get, both portals. The question is not only "is the bug gone?" but "did anything else change?".

1. **Get both runs.** With `--before-url` and `--after-url`, run the whole ticket folder against each, with `--label before` and `--label after`. With one portal, run it with the label that matches whether it has the fix (step 3). Then tell the user what the other half needs: a portal on the same version with the hotfix installed (or the fixed modules deployed), or the same portal before the hotfix was applied. Never install hotfixes, deploy modules or restart the portal yourself unless the user asks you to: it is their environment. Before you compare, make sure the scripts are the same for both runs. When you fix a script after the `before` run, rerun `before`.
2. **Compare:**

   ```bash
   python3 -I SKILL_DIR/scripts/compare.py --before before --after after --out qa/journeys/<KEY>/COMPARE.md qa/journeys/<KEY>
   ```

   `COMPARE.md` shows each label's verdict as an emoji (✅ passed, ❌ bug observed, 🎲 flaky, 👀 manual check, ⚠️ error) and the outcome by name, in bold when it needs a look. Outcomes: `reproduce` should be `FIXED`; `NOT_FIXED` means the fix does not work for this scenario, and `NO_BASELINE` means the before run did not reproduce, so the comparison proves nothing. Related scripts: `STILL_OPEN` is a variant the fix does not cover (a candidate new bug); `ALSO_FIXED` means the fix covers it as well. Regression scripts: `OK`, or `REGRESSION`. `FLAKY` means repeats disagreed: rerun with a higher `--repeat` before drawing conclusions. `MANUAL_CHECK` means a person must judge one side's end state: put its `@@LOOK` lines in the report. The report also lists the checks that flipped, and the portal log entries, browser console errors and failed requests that appear only after the fix. Treat each one as a regression lead even when every verdict is fine.
3. **Trust the comparison only when the code differs.** The header shows, per portal, whether its hotfix lists the fix key (✅ listed, ❌ not listed, ❔ unknown). When the `before` portal lists it, or the `after` portal does not, the labels are the wrong way round or the wrong portals: tell the user. When `compare.py` warns that the fingerprints of the changed code are identical, the fix is not deployed in the `after` portal, even when its hotfix lists it: tell the user, and do not report `NOT_FIXED`.
4. Exit code `1` means a `REGRESSION` or a new side signal: investigate each one (read the after-run output and log under `runs/after/`) before you report it.

### 8a. Freeze, Reveal and Score (`scored` mode)

Do this after the scripts have run (step 7, and step 8 when it ran), once every script bug is fixed: from here on the scripts are the predictions and must not change.

1. **Freeze:**

   ```bash
   python3 -I SKILL_DIR/scripts/hindsight.py freeze qa/journeys/<KEY> --cutoff <cutoff> --at <at>
   ```

   It records a hash and the hypothesis of every script in `PREDICTIONS.json`, and refuses to freeze twice. `@@CONTAMINATED <entry>` means a rule in this file was learned from this ticket or its fix (`references/lessons.md`, "Learning From a Missed LPP"): it still freezes, and records `contaminated_by`, but the score must say that predictions of the behavior that rule targets are not evidence. Do not open the catalog to see which behavior: after the reveal, `MISS.md` names it.
2. **Reveal:** only now may you look past the cutoff.

   ```bash
   python3 -I SKILL_DIR/scripts/source.py history --repo <source> --since <cutoff> --key <FIX-KEY> --fix-json qa/journeys/<KEY>/FIX.json   # shallow source only
   python3 -I SKILL_DIR/scripts/hindsight.py reveal qa/journeys/<KEY> --repo <source>
   ```

   In a shallow source, `source.py history` first fetches the later commits that touch the fix's files (from the public repository's default branch, so commits only on release branches are missed: say so in the score) and those that mention the key. Never run it before the freeze. `reveal` then writes `HINDSIGHT.md`: scripts changed since the freeze (not predictions), what the blind extract withheld (links, later comments), and follow-up commits: new changes under the fix keys, and later commits to the files the fix changed, grouped by ticket key. ⚑ marks revert or regression wording. Read each group (`git show`, and its ticket when the user can fetch it) and classify it: **regression** (repairs something the fix broke), **incomplete fix** (the reported bug or a sibling still happened), or **unrelated**. Linked tickets filed after the fix are classified the same way.
3. **Score** in `REPORT.md` under `## Prediction Score`, per batch and in total (a `--more` run freezes another batch; a lead first hit by batch 2 tells you what batch 1's sources missed): for each regression and incomplete fix, the frozen script that predicted it (its hypothesis names the same behavior through the same path) as **hit**, one that names the right path but the wrong behavior as **partial**, or **miss**; and for each frozen related or regression script that came back `REPRODUCED`, `STILL_OPEN` or `REGRESSION`, whether the later history confirms it. Give the totals (hits, partials, misses, confirmed and unconfirmed alarms). A miss is the most useful result: say which source of hypotheses (step 5 or 6) would have found it, so the skill can improve, and offer to learn from it (`--missed`, "Learning From a Missed LPP") when it was a customer ticket.
4. A script written after the reveal is hindsight. It keeps the usual `related-`/`regression-` name; `PREDICTIONS.json` does not list it, so `SCENARIOS.md` and `HINDSIGHT.md` mark it as hindsight. Start its `Hypothesis` with "Hindsight:", say so in the report, and never count it in the score. When a portal with the fix but without a follow-up exists (the hotfix that shipped the fix alone), offer to run the frozen scripts against it: a frozen script that fails there and passes after the follow-up is the strongest hit.

### 9. Report

Write `qa/journeys/<KEY>/REPORT.md`:

```markdown
---
key: <KEY>
source_sha: <sha from extract_tickets.py>
generated: <YYYY-MM-DD>
source: <repository and commit or product version>
portal: <URL and releaseInfo from system_admin in ENV.json, or "not run">
instance: <the virtual host and company id the scripts ran in, or "main instance">
hotfix: <system_admin patches, comma-separated, or "none"; per label when step 8 ran, e.g. "before: none; after: hotfix-661">
channels: <channels used, and any that were unavailable>
mode: <scored | blind | hindsight>
cutoff: <cutoff and at from CUTOFF.json, or "none">
---

# <KEY>: <summary>

## Results

| Script | Channels | Hypothesis | Verdict | Evidence | Side signals |
|---|---|---|---|---|---|
| reproduce.py | groovy+browser | Reported scenario | REPRODUCED | <the deciding @@CHECK line, screenshot> | <new log entries, console or network errors> |

## Analysis

(symptom, step map, trigger conditions, fix and its blast radius, channel plan)

## Fix Comparison

(when step 8 ran: the two portals and patches, the outcome table from COMPARE.md, and what you concluded about each REGRESSION, STILL_OPEN and new side signal)

## Prediction Score

(scored mode, from step 8a; in blind mode "not scored"; in hindsight mode "hindsight: not a prediction")

## Hypotheses Not Scripted

## Regression Risks Not Scripted

## Kept Test Data

(when `KEPT.tsv` exists: the run ids, which scripts kept them and why, the settings left changed, and the command to remove the data: `python3 -I SKILL_DIR/scripts/cleanup.py --yes qa/journeys/<KEY>`)

## End States to Check by Eye

(for each MANUAL_CHECK script: its @@LOOK lines as a list of URL or screenshot, what correct looks like, what broken looks like; and the run id to clean up afterwards. No steps to perform.)
```

Then summarize the scenarios:

```bash
python3 -I SKILL_DIR/scripts/summarize.py --root qa/journeys
```

It writes `qa/journeys/<KEY>/SCENARIOS.md` (for each script: scenario, hypothesis, setup, steps, expected and broken behavior, how it is decided, channels, latest result) and `qa/journeys/SCENARIOS.md` (one table across every ticket, rebuilt on every call even when keys limit which tickets' files are rewritten, with the run label each result comes from, and a note when the results come from different runs). `run.py` refreshes both after every run (`@@SUMMARIZED`), and `hindsight.py` after freeze and reveal, so the results follow every run; run `summarize.py` yourself after writing or changing script headers, and to list header problems (`@@SUMMARIZED` only counts them). Each `HEADER` line it prints names a script whose header has a missing field or a leftover `{{placeholder}}`: fill it in from what the script actually does, and rerun until there are none. Never edit `SCENARIOS.md` by hand. Link it from the top of `REPORT.md`.

Then rebuild `qa/journeys/SUMMARY.md` from all the `REPORT.md` files: one row per script, with the ticket, script, verdict and a one-line note. Put at the top, in this order: `REGRESSION` outcomes and new side signals from comparisons, then `REPRODUCED` and `STILL_OPEN` related scripts (candidate new bugs).

Finish by telling the user, in a few lines: the URL to browse the results (`serve.py --status --root qa/journeys`, or the one from step 2), the mode and each ticket's cutoff, the prediction score per ticket in `scored` mode (hits, partials, misses), the portal version and hotfixes tested (from `system_admin`), how many tickets were processed and skipped, what is being tested (per ticket, one line each for the reproduction, related and regression scenarios, taken from `SCENARIOS.md`, with a pointer to the file), the verdict counts, every regression found and every related script that came back `REPRODUCED` or `STILL_OPEN` (with its hypothesis), whether the fix was compared (and if not, what is needed for the other half), what test data was kept and which settings were left changed (with the `cleanup.py` command), and anything blocked (portal down, console disabled, APIs not checked against source, fix not deployed).

## Adding Scripts (`--more`)

Use this when a ticket already has scripts and the user wants more of them: other hypotheses, other paths, or a larger total than the first run wrote. The existing scripts, their results and their data stay as they are.

1. **Orient as usual** (step 1), but keep the ticket's mode and cutoff from its `REPORT.md` front matter: do not ask again. Do not rerun `extract_tickets.py` or `analyze_fix.py` unless the ticket export changed; when it did, tell the user that the old scripts were written from the earlier export.
2. **See what exists:**

   ```bash
   python3 -I SKILL_DIR/scripts/summarize.py --existing qa/journeys/<KEY>
   ```

   It prints the next free number per kind (`NEXT related 21`), whether the scripts were frozen and revealed (`FROZEN batches 1 revealed no`), and one `SCRIPT` line per script with its kind, batch and hypothesis.
3. **Decide whether the new scripts can be predictions.** In `scored` mode they can only while nothing has been revealed (`revealed no`): then work under the "Blind Rules" again, and freeze them as the next batch in step 6 below. Once `revealed yes`, or in `hindsight` mode, they are hindsight (step 8a.4): say so to the user before writing them. In `blind` mode with no freeze, they are blind predictions like the first ones.
4. **Write the new scripts** (steps 5 and 6) up to `--related` and `--regression` more, numbered from `NEXT`. Draw first on `## Hypotheses Not Scripted` and `## Regression Risks Not Scripted` in `REPORT.md`, then on the sources that the first run used least. A new script must test a hypothesis or risk pair that no `SCRIPT` line covers: compare with each one, not just the names. When fewer new ones survive, write fewer. Subagents get the `--existing` output so they do not repeat each other or the old scripts.
5. **Run only the new scripts** (step 7), one at a time, giving `run.py` their paths, with the same `--cleanup`, and with each `--label` the ticket was run under before (step 8), so that `compare.py` covers them. Fix script bugs in the new scripts only. Never edit an old script in a `--more` run: in `scored` mode that would break the freeze.
6. **Freeze the batch** (`scored` mode, nothing revealed yet):

   ```bash
   python3 -I SKILL_DIR/scripts/hindsight.py freeze qa/journeys/<KEY> --cutoff <cutoff> --at <at> --append
   ```

   It refuses when anything was revealed, when the cutoff or revision differ, or when a frozen script changed. Then reveal and score as in step 8a, when the user wants the score now.
7. **Update the report** (step 9): add the new scripts to `## Results`, move the hypotheses and risk pairs now scripted out of the "Not Scripted" lists, rerun `summarize.py`, and rebuild `SUMMARY.md`. Tell the user how many scripts were added per kind, from which sources, and their verdicts.

## Learning From a Missed LPP (`--missed`)

Use this when a later LPP turned out to be something the skill should have found: a regression the fix caused, or a sibling the fix left open, that regular regression testing missed. The skill improves by turning each such miss into a general rule in this file, and by proving with a blind re-derivation that the rule finds it. This is a post-mortem, so it reads everything, including history after the fix. Only `LATER`'s own journey (step 2) and the validation (step 8) are blind.

`ORIGINAL` is the ticket the skill processed (or should have), and `LATER` is the missed LPP.

1. **Get the tickets.** `ORIGINAL` needs a `qa/scenarios/ORIGINAL.json`. When it has no scripts yet, no test of it could have caught `LATER`: offer to process it first in `scored` mode (the honest baseline), so that step 5 has scripts to judge. Download `LATER` into `qa/scenarios/` like any ticket (step 1.1), and record the pair in `qa/scenarios/MISSED.tsv`, unless it is there already (a line the user added). Create the file with its header line when it does not exist, and never change or remove lines in it: the user edits it.

   ```bash
   python3 -I SKILL_DIR/scripts/request_tickets.py fetch LATER      # urls --open + collect when it cannot sign in (step 1.1)
   printf 'missed\tfrom\tadded\n' > qa/scenarios/MISSED.tsv        # only when the file does not exist
   printf 'LATER\tORIGINAL\t%s\n' "$(date +%F)" >> qa/scenarios/MISSED.tsv
   ```

2. **Give `LATER` its own journey first.** When `qa/journeys/LATER/` has no scripts, process `LATER` as a normal ticket (steps 2–9, in the mode chosen for the run), before anything below. This keeps its scripts free of what the post-mortem learns: they are written, and in `scored` mode frozen, before the rule exists. Its subagents get the Blind Rules as usual, which keep them out of `MISSED.tsv`, `missed/` folders and the catalog. When `LATER` already has scripts, leave them as they are.
3. **Read `LATER` in full for the post-mortem.** The post-mortem uses hindsight, so extract `LATER` without a cutoff into its own folder, so as not to overwrite the ticket.md its journey was written from:

   ```bash
   python3 -I SKILL_DIR/scripts/extract_tickets.py --scenarios qa/scenarios --out qa/journeys/ORIGINAL/missed LATER
   ```

   Find the Liferay source (step 1.4). When `LATER` names a fix, analyze it like any fix (step 3), into `missed/LATER/FIX.md` and `FIX.json`, unless `LATER`'s journey already has a `FIX.json` from a hindsight run. Also fetch the fix ticket of either one when its description explains the root cause.
4. **Relate it to the original fix.** Compare the two `FIX.json` files and diffs: does `LATER`'s fix change lines or methods that `ORIGINAL`'s fix introduced, revert part of it, or guard a caller in its blast radius? Does `LATER`'s path go through an entry point listed in `ORIGINAL`'s `FIX.md`? Did the behavior exist before `ORIGINAL`'s fix? (Check on a portal without the fix when one is at hand, or from the code at the fix's parent.) Classify it:
   - **regression**: `ORIGINAL`'s fix caused it.
   - **incomplete fix**: the same root cause, on a path or entity the fix did not cover.
   - **pre-existing in the fixed path**: it was there before, in the code the fix touched or reaches.
   - **unrelated**: no link to the fix's code or root cause. Stop here: record it in the catalog as `not derivable` with the reason, and change nothing else.
5. **Decide by running `LATER`'s reproduction whether it was missed.** `LATER`'s own `reproduce.*` (step 2) is the judge, not a reading of hypotheses. Run it, and every script of `ORIGINAL`, on the same portal under the same label (the probe's), with the run's `--cleanup` and `--repeat 3`:

   ```bash
   python3 -I SKILL_DIR/scripts/run.py --label <label> --repeat 3 --cleanup <choice> qa/journeys/LATER/reproduce.<ext>
   python3 -I SKILL_DIR/scripts/run.py --label <label> --repeat 3 --cleanup <choice> qa/journeys/ORIGINAL
   ```

   Two kinds of portal are needed, told apart by `fix_keys` in the probe (step 1.3): one whose hotfix lists `ORIGINAL`'s fix but not `LATER`'s, where the bug should show; and a contrast, where `LATER`'s reproduction should not show it: a hotfix that lists `LATER`'s fix, or, for a regression of `ORIGINAL`'s fix, one that does not list `ORIGINAL`'s fix. Labels recorded earlier count, so each portal needs to be up only once. Then decide:

   ```bash
   python3 -I SKILL_DIR/scripts/missed.py decide --out qa/journeys/ORIGINAL/missed/LATER/DECISION.md ORIGINAL LATER
   ```

   An `ORIGINAL` script tracks the bug when it fails under a label where `LATER`'s reproduction shows the bug and passes under one where it does not. A script that fails under both does not track it. Tracking alone can be a coincidence, since the two portals differ in more than `LATER`'s fix, so the traces decide what counts: the requests of `LATER`'s reproduction that show the bug are the same request in the same state (who, Publications on, which publication the user works in, the previewed publication's status) with another outcome without the bug. A tracking script catches the bug only when it made that request in that state, got the bug's outcome, and one of its checks failed on it. The request must match exactly: same path form and the same set of query parameter names. A request with extra or missing parameters is reported as a near miss ("same endpoint, other query"), even when it failed the same way, because a parameter can send the request down another branch. Otherwise its match is a coincidence. Two more kinds of evidence count. A wrong version of a file answers with the same status and type either way: the traces record a fingerprint of every image body, and the request shows the bug when it serves one stable body where the bug shows and another where it does not. And when the fix works by changing the URL the portal builds (a parameter added), the request that shows the bug never occurs where it is gone: a request in a failing check under the bug counts when a request to the same endpoint, with the user in the same situation (who, Publications on, where the user works) but another query, takes its place there with another outcome or content. For both, an `ORIGINAL` script observes the request only when its own request in that state also changed between the labels the same way, since every script serves its own files. A near miss that differs only in its parameters is a `check` or `method gap` miss about request shapes (step 5, "Request shape"). Runs recorded before traces existed cannot show a catch: `UNDECIDED` then names the scripts to rerun.
   - `CAUGHT`: an `ORIGINAL` script tracks it, so the regression tests did not miss it. When that script is a prediction (frozen, or written in `blind` mode), there is nothing to learn: record it (step 9) and stop. When it is only coverage (`hindsight` mode, or written after a reveal), the tests caught it but the prediction did not: go on.
   - `MISSED`: no `ORIGINAL` script tracks it, or the ones that track it never observed the request that shows the bug. Go on.
   - `UNDECIDED`: do what the reason says: run `ORIGINAL`'s scripts under the label where the bug showed, add a contrast portal, or repeat flaky scripts. When a portal is needed, ask the user to start it, naming what its hotfix must list and not list. Never install hotfixes yourself.
   - `UNCONFIRMED`: `LATER`'s reproduction has not shown the bug under any label. The portals are wrong, or the script is: fix script bugs in `LATER`'s journey as in step 7.4 (never to change a verdict), and run again.

   Go on only with `MISSED`, or `CAUGHT` by coverage only. Then, to explain it, start from `DECISION.md`'s "Closest" table, which ranks every `ORIGINAL` script by how close its requests came to the one that shows the bug (same request and state; same request, other state; same endpoint; same URL family), with the state differences. A script with the same request in another state, or the same endpoint with another URL form, is a near miss: its difference is the diagnosis. Then read those scripts and the "Not Scripted" lists (`summarize.py --existing qa/journeys/ORIGINAL`) to see what kept them from it.
6. **Diagnose.** Name the one miss type that explains it, and be specific about the step:
   - **ranking**: the hypothesis was written down (under "Not Scripted") but cut. What in the ranking undervalued it?
   - **check**: a script made the request, or one close to it (the "Closest" table), but did not track the bug in step 5: another state (name the difference), wrong channel or URL form, or a check too loose or on the wrong layer.
   - **source**: an existing source in step 5 or 6 would have produced it if applied fully. Which one, and why was it not applied?
   - **method gap**: no step asks the question that leads to it. What question would have?
   - **tooling**: `analyze_fix.py` (or another script) failed to surface the caller, entry point or sibling that leads to it.
   - **not derivable**: it depends on something that did not exist or was not knowable at the cutoff (a later feature or change). Change nothing, and say what was missing.
7. **Fold in a rule.** Change this file, or the script for `tooling`, so that a blind run on `ORIGINAL` would produce the hypothesis. The rule must:
   - be general. Phrase it as a question to ask of any fix, or a source to read, placed in the step that failed: step 3 for channel plans, step 5 for sources and variations, step 6 for semantics and exposure, ranking guidance at the end of step 5 or 6, or "Writing Scripts" for checks.
   - never name `LATER`, `ORIGINAL`, their fix keys, or the specific behavior or path of `LATER`. That would hand the answer to the validation in step 8, and it overfits. When an example helps, take it from another ticket, or keep it abstract.
   - prefer sharpening an existing bullet to adding a new one. Merge with a rule that covers the same ground. Keep this file readable, because every run follows all of it.
   - add nothing a run cannot apply. A rule that would need hindsight is `not derivable`.

   Show the user the change as a diff before going on.
8. **Validate blind, on portals.** Validation always runs against portals; without them it waits. Start a fresh subagent (`general-purpose`) for one attempt. It reproduces steps 2–6 for `ORIGINAL` as of the cutoff, in a new folder `qa/journeys/ORIGINAL/missed/LATER/validation/attempt-N/`, including the scripts. Get the cutoff from `ORIGINAL`'s `CUTOFF.json`, or compute it with `analyze_fix.py --print-cutoff` into the attempt folder when the ticket was processed in hindsight mode. Extract the blind ticket into the attempt folder (`extract_tickets.py --cutoff <cutoff> --out <attempt folder> ORIGINAL`). Give the subagent:
   - the path of this file, which it follows, the path of the blind `ticket.md`, the source and `at`, the probe output, and the default counts (`--related 20 --regression 20`);
   - the Blind Rules word for word, with the cutoff and `at`, plus: never open `qa/journeys/ORIGINAL/` outside the attempt folder, `qa/journeys/LATER/`, any other `missed/` folder, or `references/lessons.md`;
   - the task: write `ANALYSIS.md` (step 3), `HYPOTHESES.md`, which ranks every related hypothesis (step 5) and every regression risk pair (step 6) it considered, including those below the cut, each with its source and rank, and the scripts for the ones within the counts, named and written as for any ticket, with `ORIGINAL` as their key;
   - nothing about `LATER`, its behavior, the rule you changed, or why you are asking. The subagent must believe it is an ordinary blind run.

   Run the attempt's scripts yourself, one at a time, under the labels of step 5 (the same portals, brought up again as needed), and judge them with the same judge, the attempt folder standing in for `ORIGINAL`:

   ```bash
   python3 -I SKILL_DIR/scripts/missed.py decide --out <attempt folder>/DECISION.md <attempt folder> LATER
   ```

   **passed** when it says `CAUGHT`: a script the changed skill wrote, blind, tracks the bug `LATER`'s reproduction shows. Otherwise read `HYPOTHESES.md`: **ranking** when the hypothesis is there but below the cut, **check** when a script aimed at it but does not track the bug, **failed** when it is absent. On anything but passed, revise the rule (step 7) and try again with a new subagent and the next attempt folder, at most three attempts. After three, keep the best rule, and record it as `validation: failed`, with what the subagents produced instead. Do not weaken the generality requirements to make it pass.

   The attempt folders are evidence, not journeys: their scripts never move into `ORIGINAL`'s folder or any other. Every ticket is its own journey, and `LATER`'s `reproduce.*` keeps guarding the bug in `LATER`'s journey on every run.
9. **Record.** Write `missed/LATER/MISS.md` (steps 4–8 in full, with `DECISION.md`), and append an entry to `SKILL_DIR/references/lessons.md` in its format. Its `- from:` line names `ORIGINAL` and its fix keys, which marks scored runs on them as contaminated. In `ORIGINAL`'s `REPORT.md`, add a `## Missed LPPs` section with one line per `LATER`: the decision, relation, miss type, the rule's location, and validation. Do not commit the skill's repository: tell the user what changed in it (`git -C SKILL_DIR diff --stat`), so they can review and commit.

Tell the user, per `LATER`: the decision and the labels it rests on, the relation, the miss type, the rule (where, and its text), and the validation result and attempts.

## Describing a Bug Without a Ticket

When the user describes a bug instead of naming a ticket, write it into `qa/scenarios/` as a minimal Jira-shaped file, then process it like any other ticket.

- **Key:** `PLACEHOLDER-N`, where N is one more than the highest `PLACEHOLDER-` number in `qa/scenarios/` (start at 1). Never use a real-looking key, not even the key of the customer case the bug came from: a made-up file under a real key would be mistaken for the Jira export, or overwrite it, or be overwritten by it. `request_tickets.py` refuses `PLACEHOLDER-` keys, since there is nothing to fetch.
- **Content:** `{"key": ..., "fields": {"summary": ..., "description": ..., "components": [{"name": ...}], "versions": [{"name": ...}]}}`. `description` is a plain string holding steps to reproduce, current behavior and expected behavior. Write only what the user said. Mark steps you filled in yourself as assumed. When the trigger is unknown (a customer environment, say), say so and list the candidate conditions, which step 5 can probe. Add `issuelinks` with an `is fixed by` relation only when the user names a fix.
- **Version:** the one the user gives; otherwise the portal or source the run uses, and tell the user it was assumed.
- **Check:** run `extract_tickets.py` on the key into a temporary folder and read the `ticket.md`, then show the user the file path and the assumptions, so they can correct them before scripts are written.

With no fix linked, the run is `blind` with no regression scripts (see "Arguments").

## Running Existing Scripts

This is what a plain run does for every ticket that already has scripts (see "What a Run Does by Default"), on the same portal as before or on another one: a new quarterly release, an update, another hotfix, or the same portal after a change. The scripts stay as they are; only the portal may differ.

1. **Copy the README**, **choose the instance** and **probe the portal** (step 1), once for the whole run. Offer the instance the ticket's earlier runs recorded (`virtual_host` in `runs/<label>/ENV.json`; none means the main instance). Its `label` names the version and hotfixes as System Administration shows them (`2025.q1.14-hotfix-661`). Compare with the ticket's latest earlier label (by the date of its `ENV.json`); ask the user only when it is ambiguous, listing the labels under `runs/` with the version and hotfixes in their `ENV.json`. When the only earlier labels are on the same version and hotfixes, there is nothing to compare: report the verdicts, and any that differ from the last run of that label as possible flakiness.
2. **Do not regenerate or edit scripts.** A script that fails with a script error on the new version (an API that changed) is a finding about the version: report it as `ERROR` with the message, then offer to adapt a copy of it. An adapted script is a new script (`--more`), so the old results stay comparable.
3. **Run** every script of the ticket (step 7) with `--label <label from the probe>`, the run's `--cleanup` (`keep` unless the user chose another), and `--repeat` when earlier runs were `FLAKY`. Running again under an existing label replaces that label's results for the same version; `@@LABEL_MISMATCH` means the label belongs to another version: use a new label.
4. **Compare** with the chosen earlier label:

   ```bash
   python3 -I SKILL_DIR/scripts/compare.py --before <earlier label> --after <new label> [--versions] --out qa/journeys/<KEY>/COMPARE-<new label>.md qa/journeys/<KEY>
   ```

   Pass `--versions` when both portals should have the fix (an upgrade, or a newer hotfix that includes it): then `reproduce` reads `STILL_FIXED` or `REGRESSION` (broken again). Without it, the earlier label is the portal without the fix (step 8). Whether a portal has the fix is in its `ENV.json`: `fix_keys` (the fix key in the installed hotfix's `fixed-issues`) first, then the fingerprints of the changed code, which confirm the fixed code is what runs.
5. **Report:** add a `## Version Runs` section to `REPORT.md` with one row per label (version, hotfixes, date, verdict counts) and what changed between them, and rebuild `SUMMARY.md`. `run.py` has already refreshed both `SCENARIOS.md` files with the new label's results (`@@SUMMARIZED`). Do not touch `## Prediction Score`: a new version is not a new prediction. A regression found only on a later version still counts as a hit for a frozen script that predicted it; note it there with the version.

## Stopping the Results Server

The server keeps running after the skill finishes, so the user can keep browsing. When they ask to stop it:

```bash
python3 -I SKILL_DIR/scripts/serve.py --stop --root qa/journeys
```

## Removing Kept Data

When the user asks to clean up, list first, then delete after they confirm:

```bash
python3 -I SKILL_DIR/scripts/cleanup.py qa/journeys/<KEY>            # list what KEPT.tsv points to
python3 -I SKILL_DIR/scripts/cleanup.py --yes qa/journeys/<KEY>      # delete it, and forget the run ids
python3 -I SKILL_DIR/scripts/cleanup.py --key <KEY>               # also catches runs that crashed before recording
```

It finds data by the run id in names, titles, friendly URLs, screen names and email addresses: Publications, web content, documents, folders, pages, user groups, roles, users and sites. It looks in the instance each run recorded in `KEPT.tsv` (the host of its `url`); for `--run-id` and `--key`, pass `--virtual-host <host>` for data in a separate instance. It does not restore settings: name the `settings left changed` from `KEPT.tsv` and ask the user whether to restore them.

## Writing Scripts

- Groovy: write Groovy 2.4 (no lambdas, method references or try-with-resources), and use `out.println`, never `println`.
- Scenarios run in whichever instance the user chose (step 1.3), so never hard-code a host, port, admin email or company id, and never assume the main instance's names (such as `liferay.com`). Python: paths relative to `portal.url` through `Portal.rest/jsonws/fetch`, and `s.portal.user` for the admin; browser: `lr.URL`, `lr.USER`, `lr.PASSWORD`. Groovy (every reproduction, related and regression script, and every `*.part.groovy`): switch to the instance's company first, as `assets/template.groovy` does: the company from the `VIRTUAL_HOST` binding (`CompanyLocalServiceUtil.getCompanyByVirtualHost`; `""` is the console's company), the user from `INSTANCE_USER`, both set on `CompanyThreadLocal`, `PrincipalThreadLocal` and `PermissionThreadLocal`, and restored in `finally`. Then take the company and user only from `companyId` and `user`, never from `actionRequest` (`PortalUtil.getCompanyId`, `PortalUtil.getUserId`) or a lookup that defaults to the default company. See "Portal Instance" in `references/groovy-patterns.md`.
- Groovy that diagnoses or fixes an issue (anything under `diagnostics/`, or any script meant for a customer's portal rather than the test run) runs its whole body inside `CompanyLocalServiceUtil.forEachCompanyId({ Long companyId -> ... } as UnsafeConsumer)`, and takes the company from that loop, never from `actionRequest` or `CompanyThreadLocal`. It also has an `ONLY_COMPANYID` setting (0 = every company) that the loop checks first, so the person running it can limit it to one virtual instance. Then it covers every virtual instance on a self-hosted portal, and still runs correctly on Liferay SaaS, where the company is locked to the request's and the loop runs once. See "Diagnostic and Fix Scripts" in `references/groovy-patterns.md`.
- Python: standard library only, plus `import liferay` (`scripts/liferay.py`: `Scenario`, `Portal.rest/jsonws/groovy/fetch`). Run under `python3 -I`, so nothing else is importable. Keep the preamble of `assets/template.py` before `import liferay`: it appends `qa/journeys/lib` (found by walking up from the script) to the path, so the script also runs without the skill (`python3 -I qa/journeys/<KEY>/<script>.py`, see `qa/journeys/lib/README.md`), while `run.py`'s own `scripts/` folder, first on the path, wins when the skill runs it. The header's `Run:` line names both commands.
- Node: ES modules; load the helper with `await import(process.env.LR_BROWSER_LIB)`; no other packages.
- Keep every request traceable, so that missed LPPs can be judged by what scripts actually did: from Python, send HTTP only through `urllib` (`liferay.Portal`, `urlopen` or an opener of your own; never `http.client`, sockets or `curl`). In a browser part, use `run()`'s context, or sign in through `login()`; any other context must be passed to `trace(context, email)` (`'guest'` when nobody signs in). Groovy calls, Publications state and checks are recorded without any help. When a script changes state that the Publications probe cannot see, state it: `s.state(key=value)` in Python, `state({...})` in a browser part, or `out.println("@@STATE key=value")` in Groovy.
- Check each method signature against source, and each REST path against the portal's OpenAPI, before you use it. Copy setup sequences from integration tests, but not their test utilities.
- Every script header follows its template (see step 4); `summarize.py` reads it.
- Scripts never hand work to a person. All actions run in the script; the only thing ever left to a person is looking at an end state the script reached (`look`, with `MANUAL_CHECK`).
- One script, one scenario: no shared state between scripts, and each one must pass when run alone, in any order, again.
- Keep customer data out of scripts: use neutral names and generated content, even when the ticket includes the customer's.
- Do not commit or push anything. The user decides what to keep.
