"""A structured review of a pull request against the issue it closes.

One schema-constrained call: the issue, the PR and its diff, and what its own
tests did before and after it. The answer is a judgement, not a measurement,
which is why the session also asks for the user's rating and `inbox score`
reports how often the two agree.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from api import config as C
from api import providers
from api.cost import MILLION, PER_MTOK, compute_cost

from .github import Issue, PullRequest
from .testcheck import TestCheck

ISSUE_CHARS = 4000
DIFF_CHARS = 30_000
EST_OUTPUT_TOKENS = 2000

SYSTEM = """You review a pull request against the GitHub issue it claims to close.
Judge whether the change does what the issue asks: read the issue, then the diff.
Use the test result as evidence: tests that fail or don't build before the PR and
pass after it show the PR changes what they check; tests that pass both times
show nothing; failing after means the PR breaks its own tests.
Be concrete: name files, functions and cases. Say what is missing for the issue
as written, not general advice. Write `reasoning` first, then the verdict."""


class FixReview(BaseModel):
    model_config = {"extra": "forbid"}

    reasoning: str = Field(max_length=2000, description="How the diff does or doesn't do what the issue asks.")
    addresses: Literal["yes", "partly", "no"] = Field(description="Does the PR do what the issue asks?")
    rating: int = Field(ge=1, le=5, description="1 = doesn't fix it, 5 = complete and well tested.")
    missing: list[str] = Field(max_length=5, description="What the issue asks that the PR doesn't do.")
    risks: list[str] = Field(max_length=5, description="Ways the change could break something.")


def _path(file_diff: str) -> str:
    head = file_diff.split("\n", 1)[0]
    return head.rsplit(" b/", 1)[-1] if " b/" in head else head


def _cut_diff(diff: str) -> tuple[str, list[str]]:
    """Whole files only, up to DIFF_CHARS; a file that doesn't fit is skipped (and named), so
    one huge new file can't push every other file out."""
    if len(diff) <= DIFF_CHARS:
        return diff, []
    files = ["diff --git" + f for f in diff.split("diff --git") if f]
    kept, omitted, size = [], [], 0
    for f in files:
        if size + len(f) > DIFF_CHARS:
            omitted.append(_path(f))
            continue
        kept.append(f)
        size += len(f)
    return "".join(kept), omitted


def build_prompt(issues: list[Issue], pr: PullRequest, check: TestCheck | None) -> str:
    out = []
    if issues:
        for i in issues:
            out.append(f"## Issue #{i.number}: {i.title}\n\n{i.body[:ISSUE_CHARS]}")
    else:
        out.append("## Issue\n\nThe PR closes no issue: judge it against its own description.")
    out.append(f"## PR #{pr.number}: {pr.title}\n\n{pr.body[:ISSUE_CHARS]}")
    if check is None:
        out.append("## Tests\n\nnot run")
    else:
        suites = "; ".join(f"{p}: {', '.join(s)}" for p, s in check.packages.items()) or "none"
        out.append(f"## Tests\n\nverdict: {check.verdict}\nbefore the PR: {check.before}\n"
                   f"after the PR: {check.after}\nsuites: {suites}"
                   + (f"\nnot run (not in a Swift package): {', '.join(check.skipped)}" if check.skipped else ""))
    diff, omitted = _cut_diff(pr.diff)
    out.append("## Diff" + (f" (diff cut at file boundaries; omitted as too large: {', '.join(omitted)})"
                            if omitted else "") + f"\n\n{diff}")
    return "\n\n".join(out)


def estimate(prompt: str) -> float:
    rates = PER_MTOK[C.ANTHROPIC_MODEL]
    tokens_in = (len(SYSTEM) + len(prompt)) / 4
    million = float(MILLION)
    return tokens_in / million * float(rates["input"]) + EST_OUTPUT_TOKENS / million * float(rates["output"])


def judge(issues: list[Issue], pr: PullRequest, check: TestCheck | None, *,
          complete=providers.complete_structured) -> tuple[FixReview, float]:
    completion = complete(SYSTEM, build_prompt(issues, pr, check), FixReview)
    try:
        review = FixReview.model_validate_json(completion.text)
    except ValidationError as exc:
        raise ValueError(f"the model's review did not validate: {exc.errors()[0]['msg']}") from exc
    return review, float(compute_cost(completion))
