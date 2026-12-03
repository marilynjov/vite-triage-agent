"""Run a pull request's own tests before and after it, in throwaway worktrees.

Before: a worktree at the PR's base commit, with the PR's test files laid over
it. After: a worktree at the PR's merge commit (or its head while open). The
same Swift test suites run in both, so the pair shows what the PR changed:
tests that fail (or don't even build) before and pass after are evidence the PR
fixes what they check. Worktrees live under `work_dir` and are always removed,
so the user's clone and its branches are never touched.

Only tests inside a Swift package (a directory with Package.swift, tests under
its Tests/ folder) can run from the command line; app or Xcode test targets are
listed as skipped.
"""
from __future__ import annotations

import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .github import PullRequest

TAIL_CHARS = 3000
_SWIFT_TESTING = re.compile(r"Test run with (\d+) tests?(?: in \d+ suites?)? (passed|failed)")
_XCTEST = re.compile(r"Executed (\d+) tests?, with (\d+) failures?")
_BUILD_ERROR = re.compile(r"(^|\s)error:", re.M)
_BAD = ("timeout", "infra")


@dataclass
class TestCheck:
    __test__ = False  # not a pytest class
    verdict: str  # fixes | no_change | breaks | no_tests | inconclusive
    before: str | None
    after: str | None
    packages: dict[str, list[str]] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    before_tail: str = ""
    after_tail: str = ""
    seconds: float = 0.0


def _is_test_file(path: str) -> bool:
    parts = path.split("/")
    return path.endswith(".swift") and any(p == "Tests" or p.endswith("Tests") for p in parts[:-1])


def test_targets(files: list[str], has_package) -> tuple[dict[str, list[str]], list[str]]:
    """Package directory -> suite names (file stems) of its changed tests, and the test
    files that aren't in a Swift package."""
    packages: dict[str, list[str]] = {}
    skipped: list[str] = []
    for f in files:
        if not _is_test_file(f):
            continue
        parts = f.split("/")
        pkg = "/".join(parts[:parts.index("Tests")]) if "Tests" in parts[:-1] else None
        pkg = pkg if pkg else ("." if pkg == "" else None)
        if pkg is not None and has_package(pkg):
            stem = parts[-1][: -len(".swift")]
            packages.setdefault(pkg, [])
            if stem not in packages[pkg]:
                packages[pkg].append(stem)
        else:
            skipped.append(f)
    return {k: sorted(v) for k, v in packages.items()}, skipped


def classify(exit_code: int, output: str, timed_out: bool) -> str:
    if timed_out:
        return "timeout"
    ran, failed = 0, False
    for n, result in _SWIFT_TESTING.findall(output):
        ran += int(n)
        failed |= result == "failed"
    for n, failures in _XCTEST.findall(output):
        ran += int(n)
        failed |= int(failures) > 0
    if failed:
        return "fail"
    if ran > 0 and exit_code == 0:
        return "pass"
    if _BUILD_ERROR.search(output):
        return "build_error"
    return "infra"


def verdict(before: str, after: str) -> str:
    if before in _BAD or after in _BAD:
        return "inconclusive"
    if after in ("fail", "build_error"):
        return "breaks"
    if after == "pass" and before in ("fail", "build_error"):
        return "fixes"
    return "no_change"


def _combine(statuses: list[str]) -> str:
    for worst in ("timeout", "infra", "build_error", "fail"):
        if worst in statuses:
            return worst
    return "pass"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _swift_test(package_dir: Path, suites: list[str], timeout: int) -> tuple[int, str, bool]:
    pattern = "|".join(re.escape(s) for s in suites)  # --filter is a regex: Foo+Bar must stay literal
    try:
        r = subprocess.run(["swift", "test", "--filter", pattern], cwd=package_dir,
                           capture_output=True, text=True, timeout=timeout)
    except OSError as exc:  # no toolchain, or the package folder is missing
        return -1, f"could not run swift test: {exc}", False
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
        return -1, out, True
    return r.returncode, (r.stdout or "") + (r.stderr or ""), False


def _have(repo: Path, sha: str) -> bool:
    return _git(repo, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def _ensure(repo: Path, pr: PullRequest, shas: list[str]) -> None:
    """Fetch what a PR needs when the clone lacks it (an open PR's head lives at pull/N/head)."""
    if all(_have(repo, s) for s in shas):
        return
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "fetch", "-q", "origin", f"pull/{pr.number}/head")
    missing = [s for s in shas if not _have(repo, s)]
    if missing:
        raise RuntimeError(f"commits not found in the clone: {', '.join(m[:7] for m in missing)}")


def run_check(repo_path: Path, pr: PullRequest, *, work_dir: Path, runner=_swift_test,
              timeout: int = 600) -> TestCheck:
    repo_path, work_dir = Path(repo_path), Path(work_dir)
    after_sha = pr.merge_sha or pr.head_sha
    _ensure(repo_path, pr, [pr.base_sha, after_sha])
    # Before: what the branch looked like just before this PR landed (merge^1), or, while
    # open, where the PR branched off; not the PR's base sha, which can be far behind.
    rev = (_git(repo_path, "rev-parse", f"{after_sha}^1") if pr.merged
           else _git(repo_path, "merge-base", pr.base_sha, after_sha))
    before_sha = rev.stdout.strip() if rev.returncode == 0 and rev.stdout.strip() else pr.base_sha

    def has_package(pkg: str) -> bool:
        return _git(repo_path, "cat-file", "-e", f"{after_sha}:{pkg}/Package.swift"
                    if pkg != "." else f"{after_sha}:Package.swift").returncode == 0

    present = [f for f in pr.files
               if _git(repo_path, "cat-file", "-e", f"{after_sha}:{f}").returncode == 0]
    packages, skipped = test_targets(present, has_package)
    if not packages:
        return TestCheck("no_tests", None, None, packages, skipped)

    work_dir.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex[:8]
    before_wt, after_wt = work_dir / f"pr{pr.number}-before-{tag}", work_dir / f"pr{pr.number}-after-{tag}"
    started = time.monotonic()
    try:
        for wt, sha in ((before_wt, before_sha), (after_wt, after_sha)):
            r = _git(repo_path, "worktree", "add", "-q", "--detach", str(wt), sha)
            if r.returncode != 0:
                raise RuntimeError(f"git worktree add {sha[:7]} failed: {r.stderr.strip()}")
        # The PR's deletions and renames: their old test files must not run (or clash) before.
        gone = _git(repo_path, "diff", "--name-status", "-M", before_sha, after_sha).stdout.splitlines()
        removed = [line.split("\t")[1] for line in gone
                   if line[:1] in ("D", "R") and _is_test_file(line.split("\t")[1])]
        if removed:
            _git(before_wt, "rm", "-q", "--ignore-unmatch", "--", *removed)
        tests_at_head = [f for f in present if _is_test_file(f)]
        if tests_at_head:
            r = _git(before_wt, "checkout", after_sha, "--", *tests_at_head)
            if r.returncode != 0:
                raise RuntimeError(f"could not lay the PR's tests over the base: {r.stderr.strip()}")
        sides = {}
        for side, wt in (("before", before_wt), ("after", after_wt)):
            statuses, tails = [], []
            for pkg, suites in packages.items():
                code, out, timed_out = runner(wt / pkg, suites, timeout)
                statuses.append(classify(code, out, timed_out))
                tails.append(f"[{pkg}] {out[-TAIL_CHARS:]}")
            sides[side] = (_combine(statuses), "\n".join(tails)[-TAIL_CHARS:])
    finally:
        for wt in (before_wt, after_wt):
            _git(repo_path, "worktree", "remove", "--force", str(wt))
        _git(repo_path, "worktree", "prune")
    (before, before_tail), (after, after_tail) = sides["before"], sides["after"]
    return TestCheck(verdict(before, after), before, after, packages, skipped,
                     before_tail, after_tail, time.monotonic() - started)
