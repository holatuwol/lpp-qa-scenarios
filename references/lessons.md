# Missed LPPs: Catalog

Each entry records a later ticket (an LPP raised after a fix shipped, which regular regression testing did not catch) that the skill should have been able to derive from an earlier ticket and its fix. It records why the skill missed it, the rule that was folded into `SKILL.md` because of it, and whether a blind re-derivation confirmed that the rule now finds it. See "Learning From a Missed LPP" in `SKILL.md`.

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
- existing scripts: <the closest scripts of the original ticket, and hit / partial / miss for each that came close>
- rule: <SKILL.md section and bullet changed, and the exact text added or changed; or the script changed, for tooling; "none" for not derivable>
- validation: <passed | failed | not run>, attempt <n>, <date>: <the hypothesis the blind subagent produced that covers the miss, its rank, and whether it fell within the default counts>
- hindsight script: <qa/journeys/<FROM>/<script> and its verdict per label, or "none">
```

<!-- Entries start below this line, newest last. -->
