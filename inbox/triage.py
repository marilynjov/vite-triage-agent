"""Triage one issue at a chosen commit, render the suggestion as a comment, record the run.

The same pieces the Agent button uses: retrieval's top candidates, then the
tool-using agent, with the tools reading `sha` (the branch head the session
synced to) and git_log cut off at the issue's creation. A failed run is an
outcome with its error and cost, never an exception, so one bad issue can't end
a session.
"""
from __future__ import annotations

import dataclasses
import json
import logging
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from agent import loop, tools
from api import config as C
from mining import config as M
from retrieval import config as R, search

from .github import Issue
from .insight import TriageInsight, check_insight, similar_issues, test_counterparts
from .text import safe

log = logging.getLogger(__name__)
VECTORS = M.DATA / "live" / "issue_vectors.jsonl"

MARKER = "<!-- vite-triage-agent -->"
RUNS = M.DATA / "live" / "runs.jsonl"
NOT_CODE = frozenset({"enhancement", "documentation", "question"})
MIN_CONFIDENCE = 0.5
REASONING_CHARS = 1500


@dataclass
class Outcome:
    issue: int
    sha: str
    files: list[str]
    issue_type: str | None
    confidence: float | None
    reasoning: str
    turns: int
    tools: dict[str, int]
    cost_usd: float
    error: str | None
    severity: str | None = None
    components: list[str] = field(default_factory=list)
    repro: list[str] = field(default_factory=list)
    fault: dict | None = None
    approach: list[str] = field(default_factory=list)
    similar: list[dict] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)


def _from_run(issue: Issue, sha: str, run: loop.Run, error: str | None) -> Outcome:
    r = run.result if error is None else None
    fault = getattr(r, "fault", None)
    return Outcome(issue=issue.number, sha=sha, files=list(r.suspected_files) if r else [],
                   issue_type=r.issue_type if r else None, confidence=r.confidence if r else None,
                   reasoning=r.reasoning if r else "", turns=len(run.turns),
                   tools=dict(Counter(c.name for c in run.trace)),
                   cost_usd=float(run.cost_usd), error=error,
                   severity=getattr(r, "severity", None),
                   components=list(getattr(r, "suspected_components", None) or []),
                   repro=list(getattr(r, "reproduction_steps", None) or []),
                   fault=fault.model_dump() if fault else None,
                   approach=list(getattr(r, "approach", None) or []))


def _similar(issue: Issue) -> list[dict]:
    rows = ([json.loads(l) for l in M.DATASET_JSONL.read_text().splitlines() if l.strip()]
            if M.DATASET_JSONL.exists() else [])
    return similar_issues(issue, rows, cache=VECTORS) if rows else []


def _tracked(sha: str) -> list[str]:
    return sorted(tools._tracked_at(sha))


def triage(issue: Issue, sha: str, *, max_dollars: float | None = None,
           search_fn=search.search_ranked, run_fn=loop.run, similar_fn=_similar,
           tracked_fn=_tracked) -> Outcome:
    """`max_dollars` is what the session has left: the run's dollar budget is the lower of
    that and AGENT_MAX_DOLLARS, so a session can't pass its cap by more than one call."""
    budget = loop.Budget.from_config()
    if max_dollars is not None and max_dollars < budget.max_dollars:
        budget = dataclasses.replace(budget, max_dollars=max_dollars)
    candidates = search_fn(f"{issue.title}\n\n{issue.body}", strategy=R.DEFAULT_STRATEGY,
                           k=C.GROUNDED_K, corpus=R.CORPUS)
    with tools.at_rev(sha):
        try:
            run = run_fn(issue.title, issue.body, candidates, issue.created_at, budget=budget,
                         output_model=TriageInsight, check=check_insight)
        except loop.RunError as exc:
            return _from_run(issue, sha, exc.run, str(exc))
    o = _from_run(issue, sha, run, None)
    try:  # free extras: a failure leaves them empty, never fails the run
        o.similar = similar_fn(issue)
    except Exception as exc:
        log.warning("similar issues for #%s failed: %s", issue.number, exc)
    try:
        o.tests = test_counterparts(o.files, tracked_fn(sha))
    except Exception as exc:
        log.warning("test files for #%s failed: %s", issue.number, exc)
    return o


def recommend(o: Outcome) -> bool:
    """Worth posting: a valid answer, about a code fix, with some confidence."""
    return (o.error is None and o.issue_type not in NOT_CODE
            and (o.confidence or 0.0) >= MIN_CONFIDENCE)


def render(o: Outcome, issue: Issue, owner: str, name: str) -> str:
    blob = f"https://github.com/{owner}/{name}/blob/{o.sha}"
    files = "\n".join(f"{i}. [`{f}`]({blob}/{f})" for i, f in enumerate(o.files, 1))
    used = ", ".join(f"{n}×{t}" for t, n in sorted(o.tools.items())) or "no tools"
    parts = [f"**Where the fix probably goes** (at `{o.sha[:7]}`)", files]
    if o.fault:
        f = o.fault
        parts.append(f"**Likely fault:** [`{f['path']}` lines {f['start_line']}–{f['end_line']}]"
                     f"({blob}/{f['path']}#L{f['start_line']}-L{f['end_line']}): {safe(f['mechanism'])}")
    if o.approach:
        parts.append("**Suggested approach**\n" + "\n".join(f"{i}. {safe(a)}" for i, a in enumerate(o.approach, 1)))
    parts.append(safe(o.reasoning[:REASONING_CHARS]))
    meta = f"Type: {o.issue_type}" + (f" · severity {o.severity}" if o.severity else "")
    if o.components:
        meta += " · " + ", ".join(safe(c) for c in o.components)
    parts.append(meta)
    if o.repro:
        parts.append("**Reproduction**\n" + "\n".join(f"{i}. {safe(r)}" for i, r in enumerate(o.repro[:5], 1)))
    if o.tests:
        parts.append("**Tests to update:** " + ", ".join(f"[`{t.rsplit('/', 1)[-1]}`]({blob}/{t})" for t in o.tests))
    if o.similar:
        parts.append("**Similar past issues**\n" + "\n".join(
            f"- #{s['issue']} {safe(s['title'])}"
            + (f", fixed by {', '.join(f'#{p}' for p in s['prs'])}" if s["prs"] else "")
            + (f" ({', '.join(f'`{x.rsplit(chr(47), 1)[-1]}`' for x in s['files'][:3])})" if s["files"] else "")
            for s in o.similar))
    parts.append(f"confidence {o.confidence:.2f} · {o.turns} turns · {used} · ${o.cost_usd:.4f}")
    parts.append(f"_Automated suggestion; may be wrong._\n\n{MARKER}")
    return "\n\n".join(parts) + "\n"


def record(o: Outcome, posted_url: str | None, path: Path = RUNS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {**asdict(o), "posted_url": posted_url,
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with path.open("a") as f:
        f.write(json.dumps(rec) + "\n")
