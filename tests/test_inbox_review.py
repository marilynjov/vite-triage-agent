"""inbox.review: review a PR on demand. Every step defaults to no; GitHub, tests and model faked."""
import json

import pytest

from inbox import review as R
from inbox import score
from inbox.github import GitHubError, Issue, PullRequest
from inbox.judge import FixReview
from inbox.testcheck import TestCheck
from inbox.text import safe

PR = PullRequest(number=5, title="Widget export", body="Closes #3", base_sha="b", head_sha="h",
                 merge_sha="m", merged=True, files=["Widget.swift"], diff="diff --git a b\n+x\n",
                 closes=[3])
CHECK = TestCheck("fixes", "build_error", "pass", {"Pkg": ["WidgetTests"]}, [], "e", "p", 12.0)
REVIEW = FixReview(reasoning="Adds the export. <!-- hidden --> @santi", addresses="partly",
                   rating=3, missing=["no name check"], risks=["main thread"])


class FakeRepo:
    owner, name = "acme", "widgets"

    def __init__(self):
        self.posted = []

    def pull(self, n):
        assert n == 5
        return PR

    def issue(self, n):
        return Issue(n, "Export widgets", "please", "2026-01-01T00:00:00Z", "u")

    def post_comment(self, n, body):
        self.posted.append((n, body))
        return f"https://x/{n}#c"


class H:
    def __init__(self, tmp_path, answers):
        self.answers, self.prompts, self.said = list(answers), [], []
        self.repo, self.checks, self.judged = FakeRepo(), [], []
        self.path = tmp_path / "live" / "reviews.jsonl"
        self.tmp = tmp_path

    def ask(self, p):
        self.prompts.append(p)
        a = self.answers.pop(0) if self.answers else pytest.fail(f"unexpected question: {p}")
        if a is EOFError:
            raise EOFError
        return a

    def check(self, repo_path, pr, *, work_dir):
        self.checks.append(pr.number)
        return CHECK

    def judge(self, issues, pr, check):
        self.judged.append((tuple(i.number for i in issues), check))
        return REVIEW, 0.004

    def go(self, **kw):
        return R.review_session(5, repo=self.repo, repo_path=self.tmp, ask=self.ask,
                                out=lambda *a: self.said.append(" ".join(map(str, a))),
                                check_fn=self.check, judge_fn=self.judge,
                                work_dir=self.tmp / "work", reviews_path=self.path, **kw)

    def records(self):
        return [json.loads(l) for l in self.path.read_text().splitlines()] if self.path.exists() else []


@pytest.mark.parametrize("no", ["", "n", EOFError])
def test_every_question_defaults_to_no(tmp_path, no):
    h = H(tmp_path, [no, no])
    out = h.go()
    assert h.checks == [] and h.judged == [] and h.repo.posted == [] and out["cost"] == 0
    assert h.records() == []  # nothing ran, nothing recorded
    h2 = H(tmp_path, ["y", no, no, no])  # tests ran, the rest declined
    h2.go()
    assert h2.checks == [5] and h2.judged == [] and h2.repo.posted == []
    (rec,) = h2.records()
    assert rec["verdict"] == "fixes" and rec["review"] is None and rec["my_rating"] is None


def test_tests_only_review_costs_nothing(tmp_path):
    h = H(tmp_path, ["y", "n", "", "n"])
    assert h.go()["cost"] == 0.0


def test_the_judge_is_refused_over_the_cap(tmp_path):
    h = H(tmp_path, ["n"])
    out = h.go(max_dollars=0.0000001)
    assert h.judged == [] and any("over the" in s for s in h.said) and out["cost"] == 0


@pytest.mark.parametrize("answer,stored", [("4", 4), ("6", None), ("x", None), ("", None)])
def test_her_rating_is_recorded_and_bad_input_is_skipped(tmp_path, answer, stored):
    h = H(tmp_path, ["n", "y", answer, "n"])
    h.go()
    (rec,) = h.records()
    assert rec["my_rating"] == stored and rec["review"]["rating"] == 3 and rec["cost_usd"] == 0.004


def test_the_review_comment_escapes_model_text_and_ends_with_the_marker(tmp_path):
    h = H(tmp_path, ["y", "y", "4", "y"])
    h.go()
    (n, body), = h.repo.posted
    assert n == 5 and "<!-- hidden" not in body and "&lt;!-- hidden" in body
    assert "@santi" not in body and body.rstrip().endswith(R.MARKER)
    assert "fixes" in body and "3/5" in body and "no name check" in body and "may be wrong" in body
    assert any("acme/widgets" in p and "#5" in p for p in h.prompts if "Post" in p)


def test_a_failed_post_keeps_the_record(tmp_path):
    h = H(tmp_path, ["n", "y", "", "y"])

    def refuse(n, body):
        raise GitHubError("GitHub refused /x (403)")

    h.repo.post_comment = refuse
    h.go()
    (rec,) = h.records()
    assert rec["posted_url"] is None and any("could not post" in s for s in h.said)


def test_safe_escapes_comments_and_mentions():
    assert safe("a <!-- b --> @c") == "a &lt;!-- b --> @​c"


def test_agreement_counts_exact_and_within_one():
    recs = [{"review": {"rating": 4}, "my_rating": 4}, {"review": {"rating": 2}, "my_rating": 3},
            {"review": {"rating": 5}, "my_rating": 2}, {"review": None, "my_rating": 3},
            {"review": {"rating": 3}, "my_rating": None}]
    a = score.agreement(recs)
    assert a["n"] == 3 and a["exact"] == pytest.approx(1 / 3) and a["within_1"] == pytest.approx(2 / 3)
    assert a["mean_diff"] == pytest.approx((0 - 1 + 3) / 3)
    assert score.agreement([]) == {"n": 0, "exact": 0.0, "within_1": 0.0, "mean_diff": 0.0}


def test_a_test_run_that_cannot_start_is_reported_and_the_review_goes_on(tmp_path):
    h = H(tmp_path, ["y", "y", "", "n"])

    def broken(*a, **k):
        raise RuntimeError("git worktree add failed: no space left on device")

    h.check = broken
    h.go()
    assert any("Tests failed to run" in s for s in h.said) and h.judged
