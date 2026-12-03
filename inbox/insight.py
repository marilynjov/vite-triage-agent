"""The richer triage answer: where in the file and why, how to fix it, what to test, what was fixed before.

`TriageInsight` is the agent's usual answer plus a `fault` (file, lines,
mechanism) and up to three `approach` steps; `check_insight` holds the model to
them (the fault in one of its own files, on lines that exist). The other two are
free: similar past issues from the mined labels, embedded locally and cached,
and the test files that sit next to the suspected ones.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from pathlib import Path
from typing import Iterable

from pydantic import Field, field_validator

from agent import tools
from api.schema import Fault, GroundedTriageResult

from .github import Issue

log = logging.getLogger(__name__)
TEST_DIRS = {"Tests", "tests", "__tests__", "test"}
MECHANISM_CHARS, STEP_CHARS, MAX_STEPS = 300, 200, 3
MAX_TESTS = 5


class InsightFault(Fault):
    path: str = Field(description="Must be one of suspected_files, ideally one you opened with read_file.")
    start_line: int = Field(description="First line at fault, a line number you saw in that file.")
    end_line: int = Field(description="Last line at fault (inclusive), inside the file.")
    mechanism: str = Field(description="One or two sentences: why this code produces the reported behaviour.")

    @field_validator("mechanism")
    @classmethod
    def _cut(cls, v: str) -> str:  # long text is cut, never a reason to throw a paid answer away
        return v[:MECHANISM_CHARS]


class TriageInsight(GroundedTriageResult):
    fault: InsightFault | None = Field(
        default=None, description="The single most likely place: a file from suspected_files, the line "
                                  "range at fault, and the mechanism.")
    approach: list[str] = Field(default_factory=list,
                                description="Up to three concrete steps to fix it, most important first.")

    @field_validator("approach")
    @classmethod
    def _steps(cls, v: list[str]) -> list[str]:
        return [s[:STEP_CHARS] for s in v[:MAX_STEPS]]


def check_insight(result: TriageInsight) -> None:
    """The files must be in scope (as for every triage). A fault that isn't in one of them, or
    whose lines aren't in the file, is dropped rather than failing the run: the files are the
    answer that was paid for, the fault is a bonus."""
    tools.check_in_scope(result)
    f = result.fault
    if f is None:
        return
    n = tools.file_length(f.path) if f.path in result.suspected_files else None
    if n is None or not 1 <= f.start_line <= f.end_line <= n:
        log.info("dropping fault %s:%s-%s (file has %s lines, in suspected_files: %s)",
                 f.path, f.start_line, f.end_line, n, f.path in result.suspected_files)
        result.fault = None


def _text(title: str, body: str) -> str:
    return f"{title}\n\n{body}"


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def similar_issues(issue: Issue, rows: list[dict], *, k: int = 3, embed=None,
                   cache: Path) -> list[dict]:
    """The k mined issues most like this one, with the PRs and files that fixed them."""
    if embed is None:
        from retrieval.embed import embed_documents as embed
    others = [r for r in rows if r["issue"] != issue.number]
    stored: dict[int, dict] = {}
    if cache.exists():
        for line in cache.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                stored[rec["issue"]] = rec
    keyed = {r["issue"]: hashlib.sha1(_text(r["title"], r["body"]).encode()).hexdigest() for r in others}
    todo = [r for r in others if stored.get(r["issue"], {}).get("hash") != keyed[r["issue"]]]
    if todo:
        vectors = embed([_text(r["title"], r["body"]) for r in todo])
        cache.parent.mkdir(parents=True, exist_ok=True)
        with cache.open("a") as f:
            for r, v in zip(todo, vectors):
                rec = {"issue": r["issue"], "hash": keyed[r["issue"]], "vec": v}
                stored[r["issue"]] = rec
                f.write(json.dumps(rec) + "\n")
    (query,) = embed([_text(issue.title, issue.body)])
    scored = sorted(((_cosine(query, stored[r["issue"]]["vec"]), r) for r in others),
                    key=lambda t: -t[0])[:k]
    return [{"issue": r["issue"], "title": r["title"], "prs": list(r.get("linked_prs") or []),
             "files": list(r.get("gold_files") or []), "score": round(s, 3)} for s, r in scored]


def _is_test(path: str) -> bool:
    parts = path.split("/")
    name = parts[-1]
    return (any(p in TEST_DIRS or p.endswith("Tests") for p in parts[:-1])
            or ".test." in name or ".spec." in name)


def test_counterparts(files: list[str], tracked: Iterable[str]) -> list[str]:
    """Test files whose name starts with a suspected file's stem (WidgetTable -> WidgetTableTests)."""
    tracked = list(tracked)
    stems = {Path(f).stem.lower() for f in files}
    def follows(name: str, stem: str) -> bool:  # WidgetTable -> WidgetTableTests, not WidgetExportTests for csv
        rest = name[len(stem):]
        return name.startswith(stem) and (rest[:1] in (".", "_", "-") or rest.startswith(("test", "spec")))

    hits = {t for t in tracked if t not in files and _is_test(t)
            and any(follows(Path(t).name.lower(), s) for s in stems)}
    return sorted(hits)[:MAX_TESTS]
