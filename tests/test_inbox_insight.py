"""The richer triage: where in the file and why, how to fix it, what to test, what was fixed before."""
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from agent import tools
from agent.loop import Run
from api.schema import Fault
from inbox import insight as I
from inbox import triage as T
from inbox.github import Issue

ISSUE = Issue(7, "Widget: guard against unsafe names", "names starting with = misbehave",
              "2026-10-17T00:00:00Z", "u")


def _insight(**kw):
    base = dict(reasoning="save() only checks the length", issue_type="bug", severity="high",
                suspected_components=["export"], reproduction_steps=["save a widget named =1+1"],
                confidence=0.8, suspected_files=["Pkg/WidgetTable.swift", "Pkg/WidgetExport.swift"],
                fault=I.InsightFault(path="Pkg/WidgetTable.swift", start_line=21, end_line=27,
                                     mechanism="save() checks only the length"),
                approach=["reject names that start with = + - @", "add a test per prefix"])
    return I.TriageInsight(**{**base, **kw})


def test_check_insight_rejects_a_fault_outside_the_suspected_files(monkeypatch):
    monkeypatch.setattr(tools, "check_in_scope", lambda r: None)
    monkeypatch.setattr(tools, "file_length", lambda p: 100)
    bad = _insight(fault=I.InsightFault(path="Other.swift", start_line=1, end_line=2, mechanism="m"))
    I.check_insight(bad)
    assert bad.fault is None
    good = _insight()
    I.check_insight(good)
    assert good.fault is not None


@pytest.mark.parametrize("start,end", [(0, 5), (30, 20), (90, 120)])
def test_check_insight_rejects_lines_past_the_end_of_the_file(monkeypatch, start, end):
    monkeypatch.setattr(tools, "check_in_scope", lambda r: None)
    monkeypatch.setattr(tools, "file_length", lambda p: 100)
    bad = _insight(fault=I.InsightFault(path="Pkg/WidgetTable.swift", start_line=start, end_line=end,
                                        mechanism="m"))
    I.check_insight(bad)
    assert bad.fault is None


def test_similar_issues_ranks_by_cosine_excludes_itself_and_caches(tmp_path):
    rows = [{"issue": 7, "title": "x", "body": "", "linked_prs": [], "gold_files": []},
            {"issue": 3, "title": "Widget export", "body": "", "linked_prs": [5], "gold_files": ["Widget.swift"]},
            {"issue": 12, "title": "Pin deck", "body": "", "linked_prs": [20], "gold_files": ["Pins.swift"]}]
    vecs = {"Widget: guard": [1.0, 0.0], "Widget export": [0.9, 0.1], "Pin deck": [0.0, 1.0], "x": [0.5, 0.5]}
    calls = []

    def embed(texts):
        calls.append(len(texts))
        return [next(v for k, v in vecs.items() if t.startswith(k)) for t in texts]

    cache = tmp_path / "vectors.jsonl"
    got = I.similar_issues(ISSUE, rows, k=2, embed=embed, cache=cache)
    assert [g["issue"] for g in got] == [3, 12]
    assert got[0]["prs"] == [5] and got[0]["files"] == ["Widget.swift"] and got[0]["title"] == "Widget export"
    I.similar_issues(ISSUE, rows, k=2, embed=embed, cache=cache)
    assert calls == [2, 1, 1]  # the other rows once (then cached), the query each time


def test_test_counterparts_matches_by_stem_under_a_tests_folder():
    tracked = ["Pkg/Sources/WidgetTable.swift", "Pkg/Tests/DataTests/WidgetTableTests.swift",
               "Pkg/Tests/DataTests/WidgetExportTests.swift", "web/src/widget.test.ts",
               "Docs/WidgetTable.md", "App/AppTests/OtherTests.swift"]
    assert I.test_counterparts(["Pkg/Sources/WidgetTable.swift", "web/src/widget.ts"], tracked) == \
        ["Pkg/Tests/DataTests/WidgetTableTests.swift", "web/src/widget.test.ts"]


def _run(result):
    turn = NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0,
              cache_creation_input_tokens=0, cost_usd=Decimal("0.002"))
    return Run(result=result, turns=[turn], trace=[])


def test_triage_fills_the_insight_and_survives_a_similar_issues_failure():
    seen = {}

    def run_fn(*a, output_model=None, check=None, **k):
        seen.update(model=output_model, check=check)
        return _run(_insight())

    def boom(issue):
        raise RuntimeError("ollama down")

    o = T.triage(ISSUE, "abc", search_fn=lambda q, **k: [], run_fn=run_fn, similar_fn=boom,
                 tracked_fn=lambda sha: ["Pkg/Tests/T/WidgetTableTests.swift"])
    assert seen == {"model": I.TriageInsight, "check": I.check_insight}
    assert o.fault["start_line"] == 21 and o.approach[0].startswith("reject")
    assert o.severity == "high" and o.repro == ["save a widget named =1+1"]
    assert o.similar == [] and o.tests == ["Pkg/Tests/T/WidgetTableTests.swift"]


def _outcome():
    return T.Outcome(issue=7, sha="abc", files=["Pkg/WidgetTable.swift"], issue_type="bug",
                     confidence=0.8, reasoning="r", turns=1, tools={}, cost_usd=0.002, error=None,
                     severity="high", components=["export"], repro=["save =1+1"],
                     fault={"path": "Pkg/WidgetTable.swift", "start_line": 21, "end_line": 27,
                            "mechanism": "checks only the length <!-- x --> @santi"},
                     approach=["reject risky names"], tests=["Pkg/Tests/WidgetTableTests.swift"],
                     similar=[{"issue": 3, "title": "Widget export", "prs": [5],
                               "files": ["Widget.swift"], "score": 0.9}])


def test_render_shows_fault_lines_approach_severity_repro_tests_and_similar():
    text = T.render(_outcome(), ISSUE, "acme", "widgets")
    assert "https://github.com/acme/widgets/blob/abc/Pkg/WidgetTable.swift#L21-L27" in text
    for s in ("Likely fault", "Suggested approach", "1. reject risky names", "high",
              "Reproduction", "save =1+1", "Tests to update", "WidgetTableTests.swift",
              "Similar past issues", "#3", "#5"):
        assert s in text, s


def test_render_escapes_model_text():
    text = T.render(_outcome(), ISSUE, "acme", "widgets")
    assert "<!-- x" not in text and "@santi" not in text and text.rstrip().endswith(T.MARKER)


def test_test_counterparts_needs_the_stem_at_the_start():
    assert I.test_counterparts(["src/ab.swift"], ["Tests/T/xytests.swift", "Tests/T/abTests.swift"]) == \
        ["Tests/T/abTests.swift"]


# --- review fixes: a bad fault is dropped, not fatal ---

def test_a_bad_fault_is_dropped_and_the_answer_kept(monkeypatch):
    monkeypatch.setattr(tools, "check_in_scope", lambda r: None)
    monkeypatch.setattr(tools, "file_length", lambda p: 100)
    r = _insight(fault=I.InsightFault(path="Other.swift", start_line=1, end_line=2, mechanism="m"))
    I.check_insight(r)  # no raise
    assert r.fault is None and r.suspected_files  # the files survive
    r2 = _insight(fault=I.InsightFault(path="Pkg/WidgetTable.swift", start_line=90, end_line=120, mechanism="m"))
    I.check_insight(r2)
    assert r2.fault is None


def test_long_model_text_is_cut_not_rejected():
    r = _insight(approach=["x" * 500], fault=I.InsightFault(path="Pkg/WidgetTable.swift", start_line=1,
                                                             end_line=2, mechanism="y" * 900))
    assert len(r.approach[0]) == 200 and len(r.fault.mechanism) == 300


def test_the_fault_path_rule_reaches_the_model_schema():
    import anthropic
    schema = anthropic.transform_schema(I.TriageInsight)
    text = str(schema)
    assert "suspected_files" in text and "line" in text
