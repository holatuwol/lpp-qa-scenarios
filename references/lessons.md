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
