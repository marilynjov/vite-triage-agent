"""inbox.judge: a structured review of a PR against the issues it closes. The model is faked."""
import json
from decimal import Decimal

import pytest

from api.cost import compute_cost
from api.providers.base import Completion
from inbox import judge as J
from inbox.github import Issue, PullRequest
from inbox.testcheck import TestCheck

ISSUE = Issue(3, "Export every widget", "Users want their widgets out.", "2026-10-01T00:00:00Z", "u")


def _pr(diff="diff --git a/Widget.swift b/Widget.swift\n+let x = 1\n", closes=(3,)):
    return PullRequest(number=5, title="Widget export", body="Closes #3", base_sha="b", head_sha="h",
                       merge_sha="m", merged=True, files=["Widget.swift"], diff=diff, closes=list(closes))


CHECK = TestCheck("fixes", "build_error", "pass", {"Pkg": ["WidgetTests"]}, [],
                  "error: cannot find", "Test run with 4 tests passed")
REVIEW = {"reasoning": "It adds the export.", "addresses": "yes", "rating": 4,
          "missing": ["no name check"], "risks": ["main thread"]}


def test_prompt_has_issue_pr_diff_and_verdict():
    p = J.build_prompt([ISSUE], _pr(), CHECK)
    for s in ("#3", "Export every widget", "Users want their widgets out.", "PR #5",
              "Widget export", "+let x = 1", "fixes", "build_error", "pass"):
        assert s in p


def test_a_long_diff_is_cut_at_a_file_boundary_and_says_so():
    files = [f"diff --git a/f{i}.swift b/f{i}.swift\n" + "+x\n" * 4000 for i in range(5)]
    p = J.build_prompt([ISSUE], _pr(diff="".join(files)), None)
    assert "diff cut" in p
    body = p[p.index("diff --git"):]
    assert body.count("diff --git") < 5
    for chunk in body.split("diff --git")[1:-1]:  # every kept file is whole
        assert chunk.count("+x") == 4000


def test_no_closing_issue_says_the_pr_is_judged_alone():
    p = J.build_prompt([], _pr(closes=()), None)
    assert "closes no issue" in p and "not run" in p


def _fake(review):
    def complete(system, user, model, **kw):
        assert system == J.SYSTEM and model is J.FixReview
        return Completion(text=json.dumps(review), model="claude-haiku-5-5", provider="anthropic",
                          input_tokens=3000, output_tokens=400)
    return complete


def test_judge_validates_and_costs():
    review, cost = J.judge([ISSUE], _pr(), CHECK, complete=_fake(REVIEW))
    assert review.rating == 4 and review.addresses == "yes" and review.missing == ["no name check"]
    expected = compute_cost(Completion(text="", model="claude-haiku-5-5", provider="anthropic",
                                       input_tokens=3000, output_tokens=400))
    assert Decimal(str(cost)) == pytest.approx(expected)


def test_an_invalid_review_raises_a_clear_error():
    with pytest.raises(ValueError, match="review"):
        J.judge([ISSUE], _pr(), CHECK, complete=_fake({**REVIEW, "rating": 7}))


def test_estimate_grows_with_the_prompt_and_is_small():
    small, big = J.estimate("x" * 1000), J.estimate("x" * 100_000)
    assert 0 < small < big < 0.02


def test_one_oversized_file_is_skipped_and_named_not_the_whole_diff():
    big = "diff --git a/Big.swift b/Big.swift\n" + "+x\n" * 20_000
    small = "diff --git a/Small.swift b/Small.swift\n+y\n"
    p = J.build_prompt([ISSUE], _pr(diff=big + small), None)
    assert "Small.swift" in p and "+y" in p and "Big.swift" in p and "omitted" in p
    assert "+x\n+x\n+x" not in p
