# Phase 09 Review a Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Judge how well a pull request fixes the issue it closes, two ways, only when asked: run the PR's own tests before and after it (free, objective), and ask Claude for a structured review (about $0.005, a judgement). Record both, plus Marilyn's own rating, so the judge itself can be measured.

**Architecture:** This adds `python -m inbox review <PR#>`, built on the inbox's pieces (`Repo`, `GitHubError`, the app identity, `record`-style JSONL, the ask-first session).
- `inbox/github.py` gains `pull(n)`. It returns the PR's base, head and merge SHAs, changed files, unified diff and body, and the issues it closes, found with the miner's `CLOSES` regex.
- `inbox/testcheck.py` finds the Swift test suites the PR added or changed. It runs them in a throwaway `git worktree` at the base commit (with the PR's test files laid over it) and again at the PR's commit, then classifies the pair: fail→pass, pass→pass, …→fail, or no tests.
- `inbox/judge.py` sends the issue, the diff and the test verdict to `providers.complete_structured` and validates a `FixReview`.
- The session asks before each step that costs time or money, and before posting the review on the PR (as the GitHub App when configured).

**Tech Stack:** Python 3.12, git worktrees, the Swift 6.4 toolchain (`swift test`, Swift Testing output), the Anthropic provider (Haiku 5.5), pytest.

**Spec:** none. Agreed in conversation on 2026-11-27: tests first because they can't be argued with, LLM review for PRs without tests, same ask-first rules, and measure the judge against her ratings. A spike on 2026-11-27 ran one test suite of the private repo's Swift package at a merged PR's commit in a temp worktree: built and passed in 15 s.

### Decisions

| Decision | Choice |
|---|---|
| Command | `python -m inbox review <PR#> [--max-dollars 0.02]`. No batch mode, no schedule. |
| Questions (defaults No) | (1) "Run the PR's tests before and after? (free, about a minute per package) [y/N]". (2) "Ask Claude to review the fix (about $X, cap $Y)? [y/N]". (3) "Your own rating 1–5 (Enter to skip)". (4) "Post this review on `owner/repo` PR #N? [y/N]". |
| Which tests | Changed files matching `<package>/Tests/<target>/<Name>.swift`, where `<package>` is a directory with a `Package.swift`. Suites are the file stems, run as `swift test --filter <Stem>` per package, one call with every stem joined by `\|`. Test files outside a Swift package (app or Xcode targets) are listed as "not run: not in a Swift package". |
| Before and after | **Before:** a worktree at the PR's base SHA, with the PR's test files checked out from its head (`git checkout <head> -- <files>`). **After:** a worktree at the merge SHA (merged) or the head SHA (open). Worktrees go under `<DATA_DIR>/review-work/` and are always removed, in a `finally`. Each run has a timeout (`REVIEW_TEST_TIMEOUT`, default 600 s). |
| Classifying a run | Exit 0 and a `Test run with … passed` line is **pass**. A `Test run with … failed` line is **fail**. `error:` from the compiler with no test-run line is **build_error**, which counts as failing before (new tests for new code don't compile before the PR). A timeout is **timeout**. Anything else is **infra**. |
| Verdict | `fixes` (before fail or build_error, after pass), `no_change` (pass→pass: the tests don't show the change), `breaks` (after fail or build_error), `no_tests`, `inconclusive` (timeout or infra on either side). |
| Judge | One `complete_structured` call. **System:** a code reviewer checking a PR against the issue it claims to close. **User:** issue title and body (at most 4,000 chars each issue, all closed issues), PR title and body, the diff (at most 30,000 chars, cut at a file boundary, noting it was cut), and the test verdict with its two summaries. **Output** `FixReview`, Pydantic, `extra="forbid"`: `reasoning: str` (first, so it is written before the verdict), `addresses: Literal["yes","partly","no"]`, `rating: int` (1–5), `missing: list[str]` (≤5), `risks: list[str]` (≤5). The cost estimate is shown before asking; the cost is computed with `api.cost.compute_cost`. `--max-dollars` refuses to call if the estimate (input chars/4 × input rate + 2,000 output tokens) exceeds it. |
| Comment | The verdict, both run summaries and the rating, "addresses", missing and risks, then "_Automated review; may be wrong._" and `<!-- vite-triage-agent:review -->`. Posted with `Repo.post_comment` (a PR is an issue), as the app when configured. Model text is escaped: `<!--` becomes `&lt;!--`, and `@` becomes `@​` (with a zero-width space). |
| Record | `<DATA_DIR>/live/reviews.jsonl`: PR, closed issues, SHAs, test verdict and summaries, the review (or null), cost, her rating (or null), posted URL (or null), time. |
| Measuring the judge | `python -m inbox score` adds: reviews that have both ratings, exact agreement, agreement within 1, and the mean difference. The judge isn't trusted until about 10 reviews agree within 1 most of the time; the README says so. |
| Privacy | As in Phase 08: no private names, paths or text in code, tests or docs (tests use `acme/widgets`). Run records stay under the gitignored `DATA_DIR`. The issue, PR body and diff go to Anthropic's API only after question (2). |

## Global Constraints

- Free by default. The only paid step is question (2), capped by `--max-dollars` (default $0.02).
- No new dependencies. No network or Swift toolchain calls in the default test suite; `swift` is faked. One opt-in test (`RUN_SWIFT=1`) runs a tiny generated Swift package for real.
- Never touch the user's clone's working tree or branches. All checkouts are separate worktrees, removed afterwards (`git worktree prune` as well).
- Commits carry no Co-Authored-By or other attribution lines.
- Use `.venv/bin/python` / `.venv/bin/pytest`.

## Review Focus

- A worktree must be removed after an exception, a timeout or Ctrl-C mid-build; no stray `.build` folders (2–3 GB worst case) are left behind (Task 2 test).
- New test files that reference code the PR adds don't compile at the base commit. That is `build_error` before, which counts as failing, not `infra` (Task 2 test, with real Swift Testing output).
- A PR whose body closes no issue: the judge still runs on the PR alone and says so; nothing crashes (Task 3 test).
- A diff over 30,000 chars is cut at a file boundary and the prompt says it was cut (Task 3 test).
- Model text containing `<!--` or `@user` can't hide the disclaimer or ping anyone (Task 4 test).

---

### Task 1: Fetch a pull request

**Files:** Modify `inbox/github.py`. Test `tests/test_inbox_github.py`.

**Interfaces:**
- Produces:
  - `PullRequest` (frozen): `number`, `title`, `body`, `base_sha`, `head_sha`, `merge_sha: str | None`, `merged: bool`, `files: list[str]`, `diff: str`, `closes: list[int]`
  - `Repo.pull(n) -> PullRequest`: files are paginated; the diff comes from `GET /pulls/{n}` with `Accept: application/vnd.github.diff`; `closes` comes from `mining.build.CLOSES` over the body.
  - `Repo.issue(n) -> Issue`

- [ ] Step 1: Write the failing tests: `test_pull_reads_shas_files_diff_and_closing_refs`, `test_pull_of_an_open_pr_has_no_merge_sha`, `test_issue_reads_one_issue`.
- [ ] Step 2: Run `.venv/bin/pytest tests/test_inbox_github.py -q`. Expected: FAIL.
- [ ] Step 3: Implement.
- [ ] Step 4: Run the tests. Expected: PASS.
- [ ] Step 5: Commit. `git commit -m "Inbox: read a pull request, its diff and the issues it closes"`

### Task 2: Run the PR's tests before and after

**Files:** Create `inbox/testcheck.py`, `tests/test_inbox_testcheck.py`.

**Interfaces:**
- Produces:
  - `test_targets(files: list[str], has_package: Callable[[str], bool]) -> tuple[dict[str, list[str]], list[str]]`: package directory → suite stems, plus test files that aren't in a package.
  - `classify(exit_code: int, output: str, timed_out: bool) -> str`
  - `verdict(before: str, after: str) -> str`
  - `TestCheck` (dataclass): `verdict`, `before`, `after`, `packages: dict[str, list[str]]`, `skipped: list[str]`, `before_tail`, `after_tail`, `seconds`
  - `run_check(repo_path: Path, pr: PullRequest, *, work_dir: Path, runner=_swift_test, timeout=600) -> TestCheck`
  - `_swift_test(package_dir: Path, suites: list[str], timeout: int) -> tuple[int, str, bool]`

- [ ] Step 1: Write the failing tests:
  - `test_targets_finds_suites_per_package_and_lists_the_rest`
  - `test_classify`, parametrized over real Swift Testing lines: `✔ Test run with 4 tests in 1 suite passed`, `✘ Test run with 3 tests in 1 suite failed`, a compiler `error:` with no run line, a timeout, and an empty output.
  - `test_verdict_table`: every before × after pair to its verdict.
  - `test_run_check_overlays_the_prs_tests_on_the_base_and_cleans_up`: a real temp git repo with a fake `Package.swift`, a base commit and a PR commit that adds a test file. Use a fake runner that records which files exist in each worktree. Assert the base worktree has the PR's test file, and that `work_dir` is empty afterwards.
  - `test_worktrees_are_removed_when_the_runner_raises`
  - `test_no_test_files_is_no_tests_and_runs_nothing`
  - Opt-in (`@pytest.mark.swift`, skipped unless `RUN_SWIFT=1`): `test_a_real_swift_package_fails_before_and_passes_after`, using a two-commit generated package with one Swift Testing suite. Register the `swift` marker in `tests/conftest.py`, next to `docker`.
- [ ] Step 2: Run them. Expected: FAIL.
- [ ] Step 3: Implement. Worktrees are created with `git worktree add --detach`. Removal is `git worktree remove --force`, then `prune`, in `finally`. The runner uses `subprocess.run(["swift", "test", "--filter", "|".join(suites)], cwd=package_dir, timeout=…)` and keeps the last 3,000 chars of output.
- [ ] Step 4: Run the tests, then `RUN_SWIFT=1 .venv/bin/pytest -m swift tests/test_inbox_testcheck.py -q`. Expected: PASS, and the real one in under 2 minutes.
- [ ] Step 5: Commit. `git commit -m "Inbox: run a PR's tests before and after it in throwaway worktrees"`

### Task 3: The judge

**Files:** Create `inbox/judge.py`, `tests/test_inbox_judge.py`.

**Interfaces:**
- Produces:
  - `FixReview`: the Pydantic model from the Decisions table.
  - `build_prompt(issues: list[Issue], pr: PullRequest, check: TestCheck | None) -> str`
  - `estimate(prompt: str) -> float`
  - `judge(issues, pr, check, *, complete=providers.complete_structured) -> tuple[FixReview, float]`, where the float is the cost.
  - `SYSTEM`: the system prompt.

- [ ] Step 1: Write the failing tests:
  - `test_prompt_has_issue_pr_diff_and_verdict`
  - `test_a_long_diff_is_cut_at_a_file_boundary_and_says_so`
  - `test_no_closing_issue_says_the_pr_is_judged_alone`
  - `test_judge_validates_and_costs`: a fake completion returning JSON plus token counts; the cost equals `compute_cost`.
  - `test_an_invalid_review_raises_a_clear_error`: rating 7.
- [ ] Step 2: Run them. Expected: FAIL.
- [ ] Step 3: Implement.
- [ ] Step 4: Run them. Expected: PASS.
- [ ] Step 5: Commit. `git commit -m "Inbox: a structured review of a fix against its issue"`

### Task 4: The review session, its record, and the judge's agreement

**Files:** Create `inbox/review.py`, `tests/test_inbox_review.py`. Modify `inbox/session.py` (`main`: the `review N` command), `inbox/score.py` (agreement).

**Interfaces:**
- Produces:
  - `review_session(n: int, *, repo, repo_path, ask=input, out=print, max_dollars=0.02, check_fn=run_check, judge_fn=judge, work_dir, reviews_path) -> dict`
  - `render_review(pr, check, review, cost) -> str`
  - `REVIEWS = M.DATA / "live" / "reviews.jsonl"`
  - `score.agreement(reviews: list[dict]) -> dict`, with `n`, `exact`, `within_1`, `mean_diff`.

- [ ] Step 1: Write the failing tests:
  - `test_every_question_defaults_to_no` (over "", n, EOF): no tests run, no model call, no post, but a record is still written when anything ran.
  - `test_tests_only_review_costs_nothing`
  - `test_the_judge_is_refused_over_the_cap`
  - `test_her_rating_is_recorded_and_bad_input_is_skipped` ("6" and "x" give null).
  - `test_the_review_comment_escapes_model_text_and_ends_with_the_marker`
  - `test_a_failed_post_keeps_the_record`
  - `test_agreement_counts_exact_and_within_one`
- [ ] Step 2: Run them. Expected: FAIL.
- [ ] Step 3: Implement. The session prints the PR, the issues it closes and whether it's merged before question (1), and prints the test verdict and the review before asking for her rating.
- [ ] Step 4: Run `.venv/bin/pytest -q`. Expected: the whole suite passes.
- [ ] Step 5: Commit. `git commit -m "Inbox: review a PR on demand, record it, and measure the judge against your ratings"`

### Task 5: A richer triage comment

Added on 2026-12-03 at Marilyn's request. A triage answer should say more than which files: where in them, why, how to fix it, what to test, and what similar issue was fixed before.

**Files:**
- Modify: `inbox/triage.py` (`Outcome`, `triage`, `render`), `inbox/session.py` (the preview)
- Create: `inbox/insight.py`
- Test: `tests/test_inbox_insight.py`, `tests/test_inbox_triage.py`

**Interfaces:**
- Produces in `inbox/insight.py`:
  - `TriageInsight(GroundedTriageResult)`, which adds:
    - `fault: Fault`: the most likely location, with a mechanism of at most 300 chars
    - `approach: list[str]`: at most 3 steps, each at most 200 chars
  - `check_insight(result) -> None`: `tools.check_in_scope`, then `fault.path` must be one of `suspected_files`, then `1 <= start_line <= end_line <= tools.file_length(path)`. Any failure raises `ValueError`, which the loop turns into a rejected run.
  - `similar_issues(issue: Issue, rows: list[dict], *, k: int = 3, embed=embed.embed_documents, cache: Path) -> list[dict]`:
    - Each result is `{issue, title, prs, files, score}`.
    - It uses cosine similarity of `title\n\nbody` against the mined dataset rows, excluding the issue itself.
    - Embeddings are cached in `cache` (JSONL keyed by issue number and a hash of its text), so only new rows are embedded.
    - It is free: local Ollama embeddings.
  - `test_counterparts(files: list[str], tracked: Iterable[str]) -> list[str]`: tracked test files whose basename starts with a suspected file's stem and that sit under a `Tests/`, `tests/` or `__tests__/` directory, or are named `*.test.*`/`*.spec.*`. Sorted, at most 5.
- `Outcome` gains:
  - `severity: str | None`
  - `components: list[str]`
  - `repro: list[str]`
  - `fault: dict | None`
  - `approach: list[str]`
  - `similar: list[dict]`
  - `tests: list[str]`
- `triage` runs the agent with `output_model=TriageInsight, check=check_insight`, then fills `similar` (from `M.DATASET_JSONL`) and `tests` (from the tracked files at `sha`). A failure in either is logged and leaves it empty, never failing the run.
- `render` adds, in this order:
  - **Likely fault:** the line-linked `path#L<start>-L<end>` and its mechanism
  - **Suggested approach:** numbered
  - **Severity**, and the components
  - **Reproduction**, at most 5 steps
  - **Tests to update**
  - **Similar past issues**, as `#N title, fixed by #PR (files)`

  All model text goes through the same escaping as review comments (`<!--`, `@`).

- [ ] **Step 1: Write the failing tests:**
  - `test_check_insight_rejects_a_fault_outside_the_suspected_files`
  - `test_check_insight_rejects_lines_past_the_end_of_the_file`
  - `test_similar_issues_ranks_by_cosine_excludes_itself_and_caches`: a fake `embed` that counts calls; a second call embeds only new rows.
  - `test_test_counterparts_matches_by_stem_under_a_tests_folder`
  - `test_triage_fills_the_insight_and_survives_a_similar_issues_failure`
  - `test_render_shows_fault_lines_approach_severity_repro_tests_and_similar`
  - `test_render_escapes_model_text`
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Field descriptions on `TriageInsight` tell the model what each field is for, because the schema is all the guidance it gets. The agent's system prompt is unchanged, so the eval arms aren't affected.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: the whole suite passes.
- [ ] **Step 5: Commit.** `git commit -m "Inbox: richer triage, with fault lines, approach, severity, tests to touch, similar past fixes"`

### Task 6: Docs, and her first review

**Files:** Modify `README.md` ("Triage your own repo" gains "Review a fix"), `ARCHITECTURE.md` (the `inbox/` row, and a phase table row for 09).

- [ ] Step 1: Write the docs. Cover the command, the four questions, what each verdict means, that the tests are Swift-package only and run locally, the cost, and "the judge is unmeasured until about 10 of your ratings agree with it".
- [ ] Step 2: Run `.venv/bin/pytest -q && npm --prefix web test`, check that `git status` shows nothing under `data/`, then commit with `git commit -m "Inbox: docs for reviewing a fix"`.
- [ ] Step 3: STOP. Marilyn runs the first review (and a richer triage with `--again N`) herself, on a recently merged PR of her repo.

  `ENV_FILE=.env.bowling PROVIDER=anthropic .venv/bin/python -m inbox review <PR#>`
