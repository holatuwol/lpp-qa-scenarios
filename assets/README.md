# QA Journeys

This folder is written by the **lpp-qa-scenarios** skill for Claude Code (`~/.claude/skills/lpp-qa-scenarios`). It turns the Jira exports in `qa/scenarios/*.json` into scripts that reproduce each ticket against a local Liferay portal. It also writes scripts that predict related bugs and regressions of the fix, runs them, and reports what happened.

The skill copies this file here on every run: edit the copy in the skill (`assets/README.md`), not this one.

## Resuming in a New Claude Session

Start Claude Code in the repository (the folder that holds `qa/`) and say what you want in plain words. Mention the skill so it is loaded, for example:

| You want to | Say |
|---|---|
| See where things stand | "Use lpp-qa-scenarios: summarize the state of qa/journeys and what is left to do." |
| Process new tickets | Save the Jira JSON in `qa/scenarios/`, then: "Use lpp-qa-scenarios on the new tickets." (Or name keys that have no file yet: it opens them in your browser to save.) |
| Re-run the tests on a new version or hotfix | Start that portal, then: "Use lpp-qa-scenarios to rerun LPP-12345 on the portal at localhost:8080 and compare with the last run." |
| Add more scripts | "Use lpp-qa-scenarios --more on LPP-12345" (optionally `--related 10 --regression 10`). |
| Start a ticket over | "Use lpp-qa-scenarios --force on LPP-12345" (regenerates every script). |
| Score the predictions | "Use lpp-qa-scenarios to freeze and reveal LPP-12345 and score the predictions." |
| Browse the results | "Start the qa/journeys results server." |
| Remove the test data the scripts kept | "Use lpp-qa-scenarios to clean up the data kept for LPP-12345." |

The skill reads the state from the files below, so a new session needs no other context. Before it changes anything it asks the questions that matter: the prediction mode, what to do with test data, and whether to run against a portal that is not local.

## Where Things Are

```
qa/scenarios/<KEY>.json          the Jira exports (input; never edited)
qa/journeys/
  README.md                      this file
  ENV.json                       the last probe: portal URL, version and hotfixes, channels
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
    runs/<label>/                results per portal version: ENV.json (version, hotfixes) and verdicts
    COMPARE.md                   one label compared with another
    PREDICTIONS.json             frozen predictions (scored mode); HINDSIGHT.md: what happened later
    KEPT.tsv                     test data left in the portal, for cleanup
```

## Prediction Modes

The skill exists to **predict** what a fix breaks, so it asks how much of the fix's later history it may see:

- **scored** (recommended): write the scripts as if on the day the fix landed, freeze them, then reveal the later history (follow-up commits, later comments and links) and score the predictions as hits, partials and misses.
- **blind**: the same, without the reveal.
- **hindsight**: use everything. Good coverage, but no evidence that the skill can predict.

Each report records its mode and cutoff. Scripts added after a reveal are marked **hindsight** and are never scored. `--more` can add another frozen batch only while nothing has been revealed.

## Re-running on Another Version

Each run against a portal is recorded under a **label** that names its version and hotfixes, as Control Panel > System Administration shows them (for example `2025.q1.14-hotfix-661`). To test a new version or hotfix:

1. Start the portal. The skill never installs hotfixes or restarts the portal for you.
2. Ask the skill to rerun the ticket. It probes the portal, picks the label from its version, runs the same scripts unchanged, and compares with an earlier label:
   - **without the fix → with it**: did the fix work, and what else changed (`FIXED`, `STILL_OPEN`, `REGRESSION`)?
   - **one fixed version → another** (`compare.py --versions`): did an upgrade or a new hotfix break it again (`STILL_FIXED`, `REGRESSION`)?
3. Read `COMPARE.md` and the updated `REPORT.md`.

## Commands

The skill runs these itself. They are listed here for a quick look by hand, from the repository root, with `S=~/.claude/skills/lpp-qa-scenarios/scripts`:

```bash
python3 -I $S/probe_portal.py                          # portal version, hotfixes, label, channels
python3 -I $S/summarize.py --existing qa/journeys/KEY  # a ticket's scripts, batches, next numbers
python3 -I $S/run.py --label LABEL qa/journeys/KEY     # run a ticket's scripts against the portal
python3 -I $S/compare.py --before A --after B [--versions] --out qa/journeys/KEY/COMPARE.md qa/journeys/KEY
python3 -I $S/serve.py --root qa/journeys              # browse this folder (Caddy, 127.0.0.1); --stop, --status
python3 -I $S/cleanup.py qa/journeys/KEY               # list kept test data; add --yes to delete it
```

The portal defaults to `http://localhost:8080` with `test@liferay.com` / `test`. Set `LIFERAY_URL`, `LIFERAY_USER` and `LIFERAY_PASSWORD` to change that.
