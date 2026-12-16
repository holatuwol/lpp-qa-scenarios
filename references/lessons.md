# Missed LPPs: Catalog

Each entry records a later ticket (an LPP raised after a fix shipped, which regular regression testing did not catch) that the skill should have been able to derive from an earlier ticket and its fix. It records why the skill missed it, the rule that was folded into `SKILL.md` because of it, and whether a blind re-derivation confirmed that the rule now finds it: a script written blind under the rule that fails where the later ticket's reproduction shows the bug, and passes where it does not. See "Learning From a Missed LPP" in `SKILL.md`.

**Never read this file while generating scripts.** It names later tickets and what went wrong after fixes. The Blind Rules forbid opening it. The rules themselves live in `SKILL.md`, phrased so that they name no ticket here.

**Contamination.** A rule folded in from an entry was written with knowledge of that entry's later history. A `scored` run on a `from` ticket, or on any ticket that shares its `fix`, therefore cannot count as a prediction for the behavior the rule targets. `hindsight.py freeze` reads the `- from:` lines below and records any match in `PREDICTIONS.json` as `contaminated_by`. Keep the format of those lines exactly.

Entry format (copy for each new entry, numbering from `L-001`):

```markdown
## L-NNN: <the pattern, in a few words, with no ticket keys>

- from: <ORIGINAL-LPP> (fix <LPD-...>[, <LPD-...>])
- missed: <MISSED-LPP> (fix <LPD-... or "none yet">)
- recorded: <YYYY-MM-DD>
- relation: regression | incomplete fix | pre-existing in the fixed path
- miss type: ranking | check | source | method gap | tooling | not derivable
- what happened: <one or two sentences: the behavior the missed LPP reports, and the path it goes through>
- why it was missed: <which step and source should have produced the hypothesis, and why it did not; or what was not knowable at the cutoff>
- decision: <MISSED | CAUGHT by coverage only> (missed.py decide), and the labels it rests on: where the later ticket's reproduction showed the bug, and the contrast
- closest scripts: <the original ticket's scripts that aimed at the same path, if any, and why they did not track the bug>
- rule: <SKILL.md section and bullet changed, and the exact text added or changed; or the script changed, for tooling; "none" for not derivable>
- validation: <passed | ranking | check | failed>, attempt <n>, <date>: <the attempt script that tracked the later ticket's reproduction (missed.py decide said CAUGHT), with the labels; or what the subagent produced instead>
```

<!-- Entries start below this line, newest last. -->

## L-001: a remedy carried by a builder that omits it for some data

- from: LPP-63230 (fix LPD-83318)
- missed: LPP-65874 (fix LPD-109668)
- recorded: 2026-12-16
- relation: incomplete fix
- miss type: source (step 5.1 asked whether a caller supplies the remedy, not for which data it does not), with a check gap (presence instead of version)
- what happened: an image published in production, embedded in web content in a Publication (its URL built without `previewCTCollectionId`, because the builder adds it only for versions made in a Publication), then replaced in the Publication. After Work on Production, Review Changes shows the production version: the plain friendly URL resolves in the reviewer's context.
- why it was missed: the suite had the trigger (related-01: reviewer in production, but an image uploaded in the Publication, whose URL carries the parameter, and a check that only an image loads) and the data (related-05: replaced image, version check, but only the scheduling trigger and the image selector's `imagePreview=1` URL form) in separate scripts. Nothing asked for which data the URL builder leaves out the parameter the fix reads, across every trigger.
- decision: MISSED (missed.py decide): bug shown under 2025.q1.14-hotfix-857 (3/3), contrast 2025.q1.14-hotfix-922 (0/3), the fix replacing the request with a `previewCTCollectionId` URL
- closest scripts: related-05-image-replaced-in-publication.py (same endpoint, other query: `imagePreview=1`, and scheduled instead of Work on Production; it fails on 857 and passes on 922); related-01-reviewer-on-production-unscheduled.py (same trigger, data the fix covers, presence check)
- rule: SKILL.md step 5, source 1: "and whether a caller already supplies the remedy, and for which data it does not. A builder that adds the remedy only under a condition (a parameter it appends only for some versions, types, flags or contexts) leaves it out for everything else, and a value stored once keeps the form it was built in when the data changes afterwards (made under one condition, changed under another). Script the bug's trigger with the data the builder gives no remedy, for every trigger the other hypotheses name, not only the reported one." SKILL.md step 4, check bullet: "When what is shown can exist in more than one version (production and a Publication, an old and a new revision, two locales), make the versions differ in something a check can read (dimensions, a checksum, a text), and check which one is served, not only that something loads: the wrong version answers 200 as well." Also replaced the original fix's worked examples in steps 5.1, 6.2 and 6.3 with abstract ones.
- validation: passed on paper, attempt 1, 2026-12-16: blind HYPOTHESES.md ranked R08 (production image without the parameter, replaced in the Publication, viewer in production, dimensions checked) 8th of 12 scripted; it observes through the page preview rather than Review Changes, and no scripts were run (user's decision), so missed.py decide was not applied

## L-002: a context default that serves the other version with a 200

- from: LPP-63230 (fix LPD-83318)
- missed: LPP-65365 (fix LPD-104359)
- recorded: 2026-12-16
- relation: regression
- miss type: check (the exposure was scripted with data whose wrong answer is a 404; the case where the wrong answer is the other version, with a 200, came only in a later batch)
- what happened: the fix's new default for an absent request parameter forced document lookups to production. A user working in a Publication, whose content embeds a plain friendly URL to an image replaced in that Publication, sees the production version.
- why it was missed: the suite was written in hindsight, so nothing in it was a prediction. Its first batch paired the new default with "user works in a Publication" (regression-01), but only for a document that exists only in the Publication (a presence check). The replaced-version case (regression-05) was added in batch 2. Step 4 asked for no check that tells versions apart.
- decision: CAUGHT by coverage only (missed.py decide): regression-05-updated-in-publication-plain-url.py fails under 2025.q1.14-hotfix-922 (bug 3/3) and passes under 2025.q1.14-hotfix-857 (0/3); it also passed on hotfix-661, before the original fix
- closest scripts: regression-01-working-in-publication-plain-url.py (same request and state, data only in the Publication, fails on 922 with a 404: tracks the regression's mechanism, but not LPP-65365's content discriminator)
- rule: none new; covered by L-001's SKILL.md step 4 check bullet ("check which version is served, not only that something loads") and the abstract exposure in step 6.2 ("the user works inside the feature's context rather than viewing it from outside")
- validation: passed on paper, L-001's attempt 1, 2026-12-16: blind HYPOTHESES.md regression pair G02 (rank 2 of 14 scripted: replaced image, viewer working in the Publication, plain URL, checksum check) matches the request, state and data; no scripts were run (user's decision), so missed.py decide was not applied
