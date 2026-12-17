"""Tests of the repo harness itself (index, tools, checks, bug set). No model calls.

  python -m pytest harness_tests -q
"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repo_agent import DEFAULT_REPO  # noqa: E402
from repo_checks import check_explain, check_report_bug  # noqa: E402
from repo_tools import RepoState, apply_patch, read_symbol, run_pytest, run_tests, apply_patch_and_test  # noqa: E402
from tasks import BUGS, make_buggy_copy  # noqa: E402


@pytest.fixture(scope="module")
def b1_repo(tmp_path_factory):
    return make_buggy_copy(BUGS[0], tmp_path_factory.mktemp("b1") / "repo")


def test_index_links_callers_across_files():
    state = RepoState(DEFAULT_REPO)
    assert "frequencies" in state.index.callees["countby"]
    assert "Compose.__call__" in state.index.neighbours("compose", 2)
    assert {"merge", "merge_with", "dissoc"} <= state.index.callers["_get_factory"]


def test_pristine_repo_tests_pass():
    _, failed, counts = run_pytest(DEFAULT_REPO)
    assert not failed and "passed" in counts


@pytest.mark.parametrize("bug", BUGS, ids=[b["id"] for b in BUGS])
def test_each_bug_is_real_and_reversible(bug, tmp_path):
    repo = make_buggy_copy(bug, tmp_path / "repo")
    _, failed, _ = run_pytest(repo)
    if bug["id"] == "B5":
        assert not failed          # deliberate test gap
    else:
        assert failed
    assert subprocess.run([sys.executable, "-c", bug["repro"]], cwd=repo,
                          capture_output=True).returncode != 0
    passed, _ = apply_patch(repo, bug["file"], bug["new"], bug["old"])
    assert passed


def test_patch_rules(b1_repo):
    assert not apply_patch(b1_repo, "toolz/tests/test_itertoolz.py", "x", "y")[0]
    assert "exactly once" in apply_patch(b1_repo, "toolz/itertoolz.py", "return", "return")[1]


def _good_report(state):
    return {"symbol": "frequencies", "summary": "sets the count to 1 instead of adding 1",
            "bug_location": "toolz/itertoolz.py:548", "evidence_test": "test_frequencies",
            "evidence_output": "", "fix": {"file": "toolz/itertoolz.py", "old": "d[item] = 1",
                                           "new": "d[item] += 1"}, "related": ["countby"]}


def test_report_bug_checks(b1_repo):
    state = RepoState(b1_repo)
    args = _good_report(state)
    assert "not read" in check_report_bug(args, state)[1]
    read_symbol(state, {"name": "frequencies"})
    assert "run_tests" in check_report_bug(args, state)[1]
    run_tests(state, {})
    args["evidence_output"] = "E   assert {'cat': 1} == {'cat': 3}"        # invented
    assert "copied exactly" in check_report_bug(args, state)[1]
    line = next(l for l in state.test_output.splitlines() if l.startswith("E ") and "assert" in l)
    args["evidence_output"] = line
    assert "passed apply_patch_and_test" in check_report_bug(args, state)[1]
    apply_patch_and_test(state, args["fix"])
    args["related"] = ["merge"]                                             # not linked
    assert "not connected" in check_report_bug(args, state)[1]
    args["related"] = ["countby"]
    accepted, message = check_report_bug(args, state)
    assert accepted, message
    assert check_report_bug({**args, "related": ["merge"]}, state, checks=False)[0]


def test_explain_checks():
    state = RepoState(DEFAULT_REPO)
    read_symbol(state, {"name": "countby"})
    args = {"symbol": "countby", "summary": "counts items by key", "citations": ["toolz/recipes.py:23"],
            "related": ["frequencies"]}
    assert check_explain(args, state)[0]
    assert "not a line you were shown" in check_explain({**args, "citations": ["toolz/itertoolz.py:548"]}, state)[1]
    assert "does not exist" in check_explain({**args, "related": ["count_by"]}, state)[1]


def test_no_failing_test_path_rejects_invented_output(tmp_path):
    bug = next(b for b in BUGS if b["id"] == "B5")
    state = RepoState(make_buggy_copy(bug, tmp_path / "repo"))
    read_symbol(state, {"name": "get_in"})
    run_tests(state, {})
    fix = {"file": "toolz/dicttoolz.py", "old": "except (KeyError, TypeError):",
           "new": "except (KeyError, IndexError, TypeError):"}
    apply_patch_and_test(state, fix)
    args = {"symbol": "get_in", "summary": "IndexError is not caught", "bug_location": "toolz/dicttoolz.py:336",
            "evidence_test": "", "evidence_output": "IndexError: list index out of range",
            "fix": fix, "related": []}
    assert "no test output to cite" in check_report_bug(args, state)[1]
    assert check_report_bug({**args, "evidence_output": ""}, state)[0]
