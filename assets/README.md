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
| Use a Liferay source you already have | "Use lpp-qa-scenarios with the source at ~/dev/projects/liferay-portal-ee" (or pass `--source <path>`). |
| Clone the source for a release | "Use lpp-qa-scenarios with a clone of tag 2025.q1.15" (or pass `--tag 2025.q1.15`). |
| See which source is in use | "Which Liferay source is lpp-qa-scenarios using?" |
| Remove the test data the scripts kept | "Use lpp-qa-scenarios to clean up the data kept for LPP-12345." |

The skill reads the state from the files below, so a new session needs no other context. Before it changes anything it asks the questions that matter: the prediction mode, what to do with test data, whether to run against a portal that is not local, and, the first time outside a Liferay source checkout, where the source is (see "Liferay Source").

## Where Things Are

```
qa/scenarios/<KEY>.json          the Jira exports (input; never edited)
qa/scenarios/MISSED.tsv          which earlier ticket each missed LPP was missed from (you may edit it)
qa/journeys/
  README.md                      this file
  ENV.json                       the last probe: portal URL, version and hotfixes, channels
  SOURCE.json                    the Liferay source the skill reads (a checkout, or a shallow clone of a tag)
  SUMMARY.md                     one row per script across tickets; regressions and new bugs first
  SCENARIOS.md                   every scenario under test, in plain words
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

**Where it comes from.** The first source found wins:

1. the current directory, when it is a liferay-portal checkout (it has `portal-kernel/` and `modules/apps/`): the code you are working on always wins;
2. the source recorded in `qa/journeys/SOURCE.json` by an earlier run;
3. the folder in `$LIFERAY_PORTAL_SRC`;
4. `~/dev/projects/liferay-portal-ee` (preferred of the two usual checkouts: it has every fix, including EE-only ones);
5. `~/dev/projects/liferay-portal`.

Keep your checkouts at those two paths so the skill finds them without asking when it runs outside one.

The skill never checks out, switches, pulls or edits a checkout it did not clone. When yours is on another version than the portal, it reads the portal's version from its release tag (`git show 2025.q1.14:<path>`) without touching your working tree, or offers a shallow clone of that tag when your checkout does not have it. When your checkout lacks a fix's commits, it asks you to fetch them, or to let it add them under `refs/lpp/`.

When none of these exists, the skill asks you to choose:

- **A checkout you already have:** give its path. Best on the version the portal runs.
- **A shallow clone of a release tag** (recommended when you have none): it suggests the tag of the version the portal runs (from Control Panel > System Administration, such as `2025.q1.14`) or of your Liferay workspace's product. It clones only that tag of `liferay/liferay-portal-ee` (about 2 GB, a minute or two) into `~/.cache/lpp-qa-scenarios/liferay-portal-ee-<tag>`, unless you name another folder.
- **No source:** the scripts are written against long-standing APIs only, unchecked, and there is no fix analysis or reveal. Reports say so.

The choice is recorded in `SOURCE.json` and reused by every later run and session outside a checkout. To use another source while running inside a checkout, name it for that run ("… with the source at <path>"). One clone serves every ticket on that version. When the portal moves to another quarterly release, ask for a clone of the new tag if new scripts should be written against it; scripts that already exist are simply run again.

**What it needs.** SSH access to `git@github.com:liferay/liferay-portal-ee.git` for the clone, and the GitHub CLI signed in (`gh auth status`) to find fix commits.

**What a shallow clone lacks, and how the skill makes up for it.** It holds the tag's code but no history, so:

- before analyzing a fix, the skill finds the fix's commits by ticket key in the public `liferay/liferay-portal` (where master commits keep the same ids) and fetches just those, with their parents. A fix that exists only in EE cannot be found that way: the skill asks you for its commit ids.
- for a reveal (scored mode, after the freeze), it fetches the later commits that touch the fix's files or mention its key, from the public repository's main branch. Commits that exist only on release branches are missed, and the score says so.
- the tag says nothing about hotfixes: whether the portal has the fix comes from its hotfixes and the fingerprints of the running code, as always.

**Which hotfix has which fix.** Each hotfix archive lists the issues it fixes (`fixed-issues` in its `hotfix.json`). The portal does not show that list anywhere, so the skill has the portal read it from its own hotfix archives, through the script console, and records it with every run. `COMPARE` headers show it per portal (`LPD-83318 ✅ listed`). Hotfixes name the fix tickets (LPD), rarely the LPP itself. To check by hand: `python3 -I $S/hotfix.py LPD-83318`.

**Removing a clone.** Delete its folder, and `qa/journeys/SOURCE.json` if it points there; the next run asks again.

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
python3 -I $S/summarize.py --existing qa/journeys/KEY  # a ticket's scripts, batches, next numbers
python3 -I $S/run.py --label LABEL qa/journeys/KEY     # run a ticket's scripts against the portal
python3 -I $S/compare.py --before A --after B [--versions] --out qa/journeys/KEY/COMPARE-B.md qa/journeys/KEY
python3 -I $S/serve.py --root qa/journeys              # browse this folder (Caddy, 127.0.0.1); --stop, --status
python3 -I $S/cleanup.py qa/journeys/KEY               # list kept test data; add --yes to delete it
```

The portal defaults to `http://localhost:8080` with `test@liferay.com` / `test`. Set `LIFERAY_URL`, `LIFERAY_USER` and `LIFERAY_PASSWORD` to change that.
