"""Review a pull request on demand: its own tests before and after, a structured review, your rating.

    ENV_FILE=.env.<name> PROVIDER=anthropic python -m inbox review <PR#>

Each step asks first and defaults to no: running the tests (free, local), the
model's review (shown with its estimated cost, refused over --max-dollars), your
own 1-5 rating, and posting the review on the PR. Whatever ran is recorded in
<DATA_DIR>/live/reviews.jsonl; `inbox score` compares your ratings with the judge's.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

from mining import config as M

from .github import GitHubError
from .judge import build_prompt, estimate, judge
from .testcheck import run_check
from .text import safe

MARKER = "<!-- vite-triage-agent:review -->"
REVIEWS = M.DATA / "live" / "reviews.jsonl"
WORK = M.DATA / "review-work"

MEANING = {
    "fixes": "the PR's own tests fail (or don't build) before it and pass after",
    "no_change": "the tests pass before and after, so they don't show the change",
    "breaks": "the PR's tests fail after it",
    "no_tests": "the PR changes no tests in a Swift package",
    "inconclusive": "a run timed out or couldn't start",
}


def _yes(a: str) -> bool:
    return a.strip().lower() in ("y", "yes")


def render_review(pr, check, review, cost: float) -> str:
    out = [f"**Review of #{pr.number}**" + (f" (closes {', '.join(f'#{i}' for i in pr.closes)})"
                                            if pr.closes else "")]
    if check is not None:
        suites = "; ".join(f"{p}: {', '.join(s)}" for p, s in check.packages.items())
        out.append(f"**Tests:** `{check.verdict}`: {MEANING[check.verdict]}"
                   + (f" (before: {check.before}, after: {check.after}; {suites})" if check.before else ""))
    if review is not None:
        out.append(f"**Addresses the issue:** {review.addresses} · rating {review.rating}/5")
        out.append(safe(review.reasoning))
        if review.missing:
            out.append("**Missing**\n" + "\n".join(f"- {safe(m)}" for m in review.missing))
        if review.risks:
            out.append("**Risks**\n" + "\n".join(f"- {safe(r)}" for r in review.risks))
    out.append(f"_Automated review; may be wrong._ (${cost:.4f})")
    out.append(MARKER)
    return "\n\n".join(out) + "\n"


def _rating(answer: str) -> int | None:
    a = answer.strip()
    return int(a) if a.isdigit() and 1 <= int(a) <= 5 else None


def review_session(number: int, *, repo, repo_path: Path, ask=input, out=print,
                   max_dollars: float = 0.02, check_fn=run_check, judge_fn=judge,
                   work_dir: Path = WORK, reviews_path: Path = REVIEWS) -> dict:
    def q(prompt: str) -> str:
        try:
            return ask(prompt)
        except EOFError:
            return ""

    where = f"{repo.owner}/{repo.name}"
    pr = repo.pull(number)
    issues = []
    for n in pr.closes:
        try:
            issues.append(repo.issue(n))
        except GitHubError as exc:
            out(f"  (could not read issue #{n}: {exc})")
    out(f"{where} PR #{pr.number}: {pr.title} · {'merged' if pr.merged else 'open'} · "
        + (f"closes {', '.join(f'#{i.number} {i.title}' for i in issues)}" if issues else "closes no issue"))

    check = None
    if _yes(q("Run the PR's tests before and after? (free, about a minute per package) [y/N] ")):
        try:
            check = check_fn(repo_path, pr, work_dir=work_dir)
            out(f"Tests: {check.verdict} ({MEANING[check.verdict]})"
                + (f"; before {check.before}, after {check.after}" if check.before else "")
                + (f"; not run: {', '.join(check.skipped)}" if check.skipped else ""))
        except Exception as exc:  # git, disk or toolchain trouble: report it and go on
            out(f"Tests failed to run: {exc}")

    review, cost = None, 0.0
    est = estimate(build_prompt(issues, pr, check))
    if est > max_dollars:
        out(f"Review skipped: estimated ${est:.4f} is over the ${max_dollars:.2f} cap (--max-dollars).")
    elif _yes(q(f"Ask Claude to review the fix (about ${est:.4f}, cap ${max_dollars:.2f})? [y/N] ")):
        try:
            review, cost = judge_fn(issues, pr, check)
            out(f"Review: addresses {review.addresses} · rating {review.rating}/5 · ${cost:.4f}\n"
                f"  {review.reasoning}"
                + "".join(f"\n  missing: {m}" for m in review.missing)
                + "".join(f"\n  risk: {r}" for r in review.risks))
        except Exception as exc:  # a failed call is reported, the session goes on
            out(f"Review failed: {exc}")

    result = {"cost": cost, "verdict": check.verdict if check else None,
              "rating": review.rating if review else None, "posted": None}
    if check is None and review is None:
        return result
    mine = _rating(q("Your own rating 1-5 (Enter to skip): "))
    url = None
    if _yes(q(f"Post this review on {where} PR #{pr.number}? [y/N] ")):
        try:
            url = repo.post_comment(pr.number, render_review(pr, check, review, cost))
            out(f"  posted {url}")
        except (GitHubError, httpx.HTTPError) as exc:
            out(f"  could not post to #{pr.number}: {exc}")
    result["posted"] = url
    reviews_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {"pr": pr.number, "closes": pr.closes, "base_sha": pr.base_sha, "head_sha": pr.head_sha,
           "merge_sha": pr.merge_sha, "verdict": check.verdict if check else None,
           "before": check.before if check else None, "after": check.after if check else None,
           "review": review.model_dump() if review else None, "cost_usd": cost,
           "my_rating": mine, "posted_url": url,
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with reviews_path.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    return result
