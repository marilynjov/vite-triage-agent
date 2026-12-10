# README for skimmers (design, short)

**Why.** Recruiters and a client's interviewers will skim the repo for a couple of
minutes. Today's README is accurate but dense, has no screenshots, and its
mermaid diagram uses dark default colours that disappear on GitHub's dark theme.

**Goals.** A short README that shows the app and the result at a glance; a
diagram in pastel fills with dark text, readable on dark and light themes; three
real screenshots with one-line captions.

**Non-goals.** No new features, no changes to numbers, `ARCHITECTURE.md` or
`MEASUREMENTS.md`.

**Anti-goals.** Losing technical content (it moves, it isn't deleted); any
private-repo detail in the public repo; spending more than one live run (~$0.002).

**Approaches.**
- *Trim in place, delete the rest:* shortest, but loses the build guide a
  technical interviewer may want.
- *Short README + `docs/how-it-was-built.md` (chosen):* skimmers get the short
  page, the technical reader gets one link.
- *Two READMEs (short/long):* duplicates content that would drift.

**Design.**
- README order: two-sentence pitch, Triage screenshot, results table, Runs and
  Eval screenshots, pastel diagram with plain-word labels, "How it works" in four
  steps, short "Run it", links to the docs.
- Moved verbatim to `docs/how-it-was-built.md`: run details and budgets, triage
  your own repo, measuring commands, nightly eval, another repo, the phase
  table, the Phase 00 mining guide.
- Screenshots in `docs/images/` (`triage.png`, `runs.png`, `eval.png`), taken
  with the installed Playwright Chromium against the local app; the Triage one
  from one live agent run on a public Vite val issue the agent got right.

**Builder's calls.** Which issue to show; exact captions; viewport size.
