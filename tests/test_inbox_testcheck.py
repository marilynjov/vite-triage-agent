"""inbox.testcheck: a PR's own tests, before and after it, in throwaway worktrees.
Git is real (a temporary repo); `swift test` is faked except in the opt-in RUN_SWIFT test."""
import subprocess

import pytest

from inbox import testcheck as T
from inbox.github import PullRequest


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(repo, files: dict[str, str], msg):
    for path, text in files.items():
        p = repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git("add", "-A", cwd=repo)
    git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
        "commit", "-qm", msg, cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo)


def make_repo(tmp_path, base_files, pr_files):
    repo = tmp_path / "repo"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    base = commit(repo, base_files, "base")
    head = commit(repo, pr_files, "pr")
    return repo, base, head


def pr(base, head, files):
    return PullRequest(number=5, title="t", body="", base_sha=base, head_sha=head,
                       merge_sha=head, merged=True, files=files, diff="", closes=[])


# --- which tests ---

def test_targets_finds_suites_per_package_and_lists_the_rest():
    files = ["Pkgs/Data/Sources/Data/Widget.swift", "Pkgs/Data/Tests/DataTests/WidgetTests.swift",
             "Pkgs/Data/Tests/DataTests/ZipTests.swift", "App/AppTests/ScreenTests.swift",
             "README.md"]
    packages, skipped = T.test_targets(files, has_package=lambda d: d == "Pkgs/Data")
    assert packages == {"Pkgs/Data": ["WidgetTests", "ZipTests"]}
    assert skipped == ["App/AppTests/ScreenTests.swift"]


# --- classify one run, and a pair ---

PASS = "Building...\n✔ Test run with 4 tests in 1 suite passed after 0.001 seconds.\n"
FAIL = "✘ Test run with 3 tests in 1 suite failed after 0.002 seconds with 1 issue.\n"
XC_PASS = "Test Suite 'All tests' passed.\n\t Executed 5 tests, with 0 failures (0 unexpected) in 0.1s\n"
XC_FAIL = "\t Executed 5 tests, with 2 failures (0 unexpected) in 0.1s\n"
BUILD = ("/x/Tests/DataTests/WidgetTests.swift:9:16: error: cannot find 'escape' in scope\n"
         "error: fatalError\n")
NONE_RAN = "✔ Test run with 0 tests passed after 0.001 seconds.\n"


@pytest.mark.parametrize("code,out,timed_out,status", [
    (0, PASS, False, "pass"),
    (1, FAIL, False, "fail"),
    (0, XC_PASS, False, "pass"),
    (1, XC_FAIL, False, "fail"),
    (1, BUILD, False, "build_error"),
    (0, NONE_RAN, False, "infra"),
    (124, "", True, "timeout"),
    (1, "", False, "infra"),
])
def test_classify(code, out, timed_out, status):
    assert T.classify(code, out, timed_out) == status


@pytest.mark.parametrize("before,after,v", [
    ("fail", "pass", "fixes"), ("build_error", "pass", "fixes"),
    ("pass", "pass", "no_change"),
    ("pass", "fail", "breaks"), ("fail", "fail", "breaks"), ("pass", "build_error", "breaks"),
    ("timeout", "pass", "inconclusive"), ("fail", "infra", "inconclusive"),
])
def test_verdict_table(before, after, v):
    assert T.verdict(before, after) == v


# --- the worktrees ---

PKG = {"Pkgs/Data/Package.swift": "// swift-tools-version:6.0\n",
       "Pkgs/Data/Sources/Data/Widget.swift": "let v = 1\n"}
PR_FILES = {"Pkgs/Data/Sources/Data/Widget.swift": "let v = 2\n",
            "Pkgs/Data/Tests/DataTests/WidgetTests.swift": "// test\n"}


def test_run_check_overlays_the_prs_tests_on_the_base_and_cleans_up(tmp_path):
    repo, base, head = make_repo(tmp_path, PKG, PR_FILES)
    seen = []

    def runner(package_dir, suites, timeout):
        src = (package_dir / "Sources/Data/Widget.swift").read_text()
        test_there = (package_dir / "Tests/DataTests/WidgetTests.swift").exists()
        seen.append((src, test_there, suites))
        return (1, FAIL, False) if src == "let v = 1\n" else (0, PASS, False)

    work = tmp_path / "work"
    check = T.run_check(repo, pr(base, head, list(PR_FILES)), work_dir=work, runner=runner)
    assert seen == [("let v = 1\n", True, ["WidgetTests"]), ("let v = 2\n", True, ["WidgetTests"])]
    assert (check.verdict, check.before, check.after) == ("fixes", "fail", "pass")
    assert check.packages == {"Pkgs/Data": ["WidgetTests"]}
    assert list(work.iterdir()) == []
    assert len(git("worktree", "list", cwd=repo).splitlines()) == 1


def test_worktrees_are_removed_when_the_runner_raises(tmp_path):
    repo, base, head = make_repo(tmp_path, PKG, PR_FILES)

    def boom(*a):
        raise KeyboardInterrupt

    work = tmp_path / "work"
    with pytest.raises(KeyboardInterrupt):
        T.run_check(repo, pr(base, head, list(PR_FILES)), work_dir=work, runner=boom)
    assert list(work.iterdir()) == [] and len(git("worktree", "list", cwd=repo).splitlines()) == 1


def test_no_test_files_is_no_tests_and_runs_nothing(tmp_path):
    repo, base, head = make_repo(tmp_path, PKG, {"Pkgs/Data/Sources/Data/Widget.swift": "let v = 3\n"})
    check = T.run_check(repo, pr(base, head, ["Pkgs/Data/Sources/Data/Widget.swift"]),
                        work_dir=tmp_path / "work",
                        runner=lambda *a: pytest.fail("nothing to run"))
    assert check.verdict == "no_tests" and check.before is None


# --- the real thing, opt-in ---

SWIFT_PKG = '''// swift-tools-version:6.0
import PackageDescription
let package = Package(
    name: "Calc",
    platforms: [.macOS(.v14)],
    targets: [.target(name: "Calc"), .testTarget(name: "CalcTests", dependencies: ["Calc"])]
)
'''


@pytest.mark.swift
def test_a_real_swift_package_fails_before_and_passes_after(tmp_path):
    base_files = {"Package.swift": SWIFT_PKG,
                  "Sources/Calc/Calc.swift": "public func add(_ a: Int, _ b: Int) -> Int { a - b }\n"}
    pr_files = {"Sources/Calc/Calc.swift": "public func add(_ a: Int, _ b: Int) -> Int { a + b }\n",
                "Tests/CalcTests/AddTests.swift":
                    "import Testing\n@testable import Calc\n"
                    "@Test func addsTwoNumbers() { #expect(add(2, 2) == 4) }\n"}
    repo, base, head = make_repo(tmp_path, base_files, pr_files)
    check = T.run_check(repo, pr(base, head, list(pr_files)), work_dir=tmp_path / "work",
                        timeout=600)
    assert check.packages == {".": ["AddTests"]}
    assert (check.before, check.after, check.verdict) == ("fail", "pass", "fixes"), \
        check.before_tail + check.after_tail


# --- review fixes ---

def test_suite_names_are_escaped_for_the_filter_regex(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, PASS, "")

    monkeypatch.setattr(T.subprocess, "run", fake_run)
    T._swift_test(tmp_path, ["Stats+ExtrasTests", "WidgetTests"], 60)
    assert seen["cmd"][-1] == r"Stats\+ExtrasTests|WidgetTests"


def test_a_missing_swift_toolchain_is_infra_not_a_crash(tmp_path, monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("swift")

    monkeypatch.setattr(T.subprocess, "run", missing)
    code, out, timed_out = T._swift_test(tmp_path, ["WidgetTests"], 60)
    assert T.classify(code, out, timed_out) == "infra" and "swift" in out


def test_a_renamed_test_file_is_not_left_behind_in_the_before_tree(tmp_path):
    base_files = {**PKG, "Pkgs/Data/Tests/DataTests/OldTests.swift": "// old\n"}
    repo = tmp_path / "repo"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    base = commit(repo, base_files, "base")
    git("mv", "Pkgs/Data/Tests/DataTests/OldTests.swift", "Pkgs/Data/Tests/DataTests/NewTests.swift", cwd=repo)
    head = commit(repo, {"Pkgs/Data/Sources/Data/Widget.swift": "let v = 2\n"}, "pr")
    seen = []

    def runner(package_dir, suites, timeout):
        seen.append((sorted(p.name for p in (package_dir / "Tests/DataTests").iterdir()), suites))
        return (0, PASS, False)

    files = ["Pkgs/Data/Tests/DataTests/OldTests.swift", "Pkgs/Data/Tests/DataTests/NewTests.swift",
             "Pkgs/Data/Sources/Data/Widget.swift"]
    T.run_check(repo, pr(base, head, files), work_dir=tmp_path / "work", runner=runner)
    assert seen[0] == (["NewTests.swift"], ["NewTests"])  # before: the old file is gone
    assert seen[1] == (["NewTests.swift"], ["NewTests"])


def test_before_is_the_commit_just_before_the_merge(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    base = commit(repo, PKG, "base")
    other = commit(repo, {"Pkgs/Data/Sources/Data/Other.swift": "let o = 1\n"}, "someone else's PR")
    merge = commit(repo, PR_FILES, "this PR, squash-merged")
    seen = []

    def runner(package_dir, suites, timeout):
        seen.append((package_dir / "Sources/Data/Other.swift").exists())
        return (0, PASS, False)

    p = PullRequest(number=5, title="t", body="", base_sha=base, head_sha=merge, merge_sha=merge,
                    merged=True, files=list(PR_FILES), diff="", closes=[])
    T.run_check(repo, p, work_dir=tmp_path / "work", runner=runner)
    assert seen == [True, True]  # before = merge^1 already has the other PR's work
