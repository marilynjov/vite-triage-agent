# README for skimmers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A short README with three real screenshots and a pastel diagram; the technical content moves to `docs/how-it-was-built.md`.

**Architecture:** Docs only. Screenshots come from the local app (API :8000, web :5173) captured by a scratchpad Playwright script, never committed.

**Tech Stack:** Markdown, mermaid, Playwright (installed Chromium 1243), the existing app.

**Spec:** `docs/superpowers/specs/2026-12-10-readme-for-skimmers-design.md`

## Global Constraints

- One live agent run at most (~$0.002), on a public Vite val issue.
- No private-repo identifiers in any committed file; grep the diff before committing.
- No numbers change; copy them from the current README.
- Mermaid: pastel fills (`#c8f7dc` mint, `#e3d7ff` lavender, `#ffe0c7` peach, `#cfe8ff` sky), text `#1f2937`, strokes a darker shade of the fill.
- No attribution trailer on commits.

## Review Focus

- Relative links that moved: every link in both files must resolve from its new location (`docs/` paths lose the `docs/` prefix, root files gain `../`).
- A screenshot showing a run error or empty state: retake or pick another issue.
- A screenshot taken with `data/` from the private corpus: only Vite data on screen.
- Mermaid that GitHub fails to render: check syntax with `npx -y @mermaid-js/mermaid-cli` or the preview.
- Leftover sections duplicated in both files.

---

### Task 1: Screenshots

**Files:** Create `docs/images/triage.png`, `docs/images/runs.png`, `docs/images/eval.png`.

- [ ] Step 1: Start Docker and Ollama, then `.venv/bin/python scripts/dev.py` with `PROVIDER=anthropic`.
- [ ] Step 2: Pick a val issue the agent hit at rank 1 in `data/runs/val-n206-r1.jsonl` with a short, readable title.
- [ ] Step 3: Scratchpad Playwright script, viewport 1280×800, device scale 2: Triage page, paste the issue, click **Agent (live)**, wait for the result, full-page screenshot; then `#/runs` with one passing patch open; then `#/eval`.
- [ ] Step 4: Look at each image. Expected: no errors, no private data, readable text.

### Task 2: Split the README

**Files:** Modify `README.md`; create `docs/how-it-was-built.md`.

- [ ] Step 1: Move verbatim into `docs/how-it-was-built.md`: Run it (details and budgets), Triage your own repo (and its subsections), Measuring, Nightly eval, Another repo, How it was built phase by phase, Mining the ground truth. Fix relative links.
- [ ] Step 2: Rewrite `README.md`: pitch, triage screenshot, results table, runs + eval screenshots, pastel diagram with plain-word labels, How it works (4 steps), short Run it (`scripts/dev.py`), links to `docs/how-it-was-built.md`, `ARCHITECTURE.md`, `MEASUREMENTS.md`.
- [ ] Step 3: Verify: every relative link resolves (script over both files), mermaid renders, `git log -p` grep for private terms is clean, `.venv/bin/pytest -q` still passes.
- [ ] Step 4: Commit `README: short version with screenshots and a pastel diagram; build details move to docs/how-it-was-built.md`.
