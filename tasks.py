"""Evaluation tasks on the toolz repo.

BUGS: each one changes ONE line of a pristine toolz copy so that existing toolz
tests fail. The question is written like a user bug report: it names the public
function the user called, which is often NOT where the bug is.

QA: "what does this do / what is related" questions with hand-written references.
`facts` is a list of groups; the summary must contain one phrase from every group.
"""

import shutil
from pathlib import Path

from repo_agent import DEFAULT_REPO

BUGS = [
    {   # cross-module: user calls recipes.countby, bug is in itertoolz.frequencies
        "id": "B1", "kind": "callee, other file",
        "file": "toolz/itertoolz.py", "line": 548,
        "old": "        d[item] += 1", "new": "        d[item] = 1",
        "truth_symbol": "frequencies",
        "called": "countby", "called_file": "toolz/recipes.py",
        "repro": "from toolz import countby; assert countby(len, ['cat', 'mouse', 'dog']) == {3: 2, 5: 1}",
        "report": "countby(len, ['cat', 'mouse', 'dog']) returns {3: 1, 5: 1} but should return {3: 2, 5: 1}.",
    },
    {   # callee: user calls merge, bug is in the helper _get_factory
        "id": "B2", "kind": "callee, same file",
        "file": "toolz/dicttoolz.py", "line": 12,
        "old": "    factory = kwargs.pop('factory', dict)", "new": "    factory = kwargs.get('factory', dict)",
        "truth_symbol": "_get_factory",
        "called": "merge", "called_file": "toolz/dicttoolz.py",
        "repro": "from collections import OrderedDict; from toolz import merge; assert isinstance(merge({1: 2}, {3: 4}, factory=OrderedDict), OrderedDict)",
        "report": "merge({1: 2}, {3: 4}, factory=OrderedDict) raises TypeError: merge() got an unexpected keyword argument 'factory'.",
    },
    {   # callee via class: user calls compose, bug is in Compose.__init__
        "id": "B3", "kind": "callee, class method",
        "file": "toolz/functoolz.py", "line": 499,
        "old": "        funcs = tuple(reversed(funcs))", "new": "        funcs = tuple(funcs)",
        "truth_symbol": "Compose.__init__",
        "called": "compose", "called_file": "toolz/functoolz.py",
        "repro": "from toolz import compose; assert compose(str, lambda x: x + 1)(3) == '4'",
        "report": "compose(str, inc)(3) should return '4' but raises TypeError (it looks like the functions run in the wrong order).",
    },
    {   # callee: user calls assoc_in, bug is in update_in
        "id": "B4", "kind": "callee, same file",
        "file": "toolz/dicttoolz.py", "line": 297,
        "old": "        inner[k] = func(d[k])", "new": "        inner[k] = d[k]",
        "truth_symbol": "update_in",
        "called": "assoc_in", "called_file": "toolz/dicttoolz.py",
        "repro": "from toolz import assoc_in; assert assoc_in({'a': {'b': 1}}, ['a', 'b'], 2) == {'a': {'b': 2}}",
        "report": "assoc_in({'a': {'b': 1}}, ['a', 'b'], 2) returns {'a': {'b': 1}}; the existing value is never replaced.",
    },
    {   # local, and NO existing test fails (a test gap): only the report shows the bug
        "id": "B5", "kind": "local, no failing test",
        "file": "toolz/dicttoolz.py", "line": 336,
        "old": "    except (KeyError, IndexError, TypeError):", "new": "    except (KeyError, TypeError):",
        "truth_symbol": "get_in",
        "called": "get_in", "called_file": "toolz/dicttoolz.py",
        "repro": "from toolz import get_in; assert get_in([0, 5], [[1, 2]], default='x') == 'x'",
        "report": "get_in([0, 5], [[1, 2]], default='x') raises IndexError instead of returning 'x'.",
    },
    {   # local, one character
        "id": "B6", "kind": "local",
        "file": "toolz/itertoolz.py", "line": 360,
        "old": "    return itertools.islice(seq, 0, None, n)", "new": "    return itertools.islice(seq, 1, None, n)",
        "truth_symbol": "take_nth",
        "called": "take_nth", "called_file": "toolz/itertoolz.py",
        "repro": "from toolz import take_nth; assert list(take_nth(2, [10, 20, 30, 40, 50])) == [10, 30, 50]",
        "report": "list(take_nth(2, [10, 20, 30, 40, 50])) returns [20, 40] but should return [10, 30, 50].",
    },
    {   # local, subtle generator expression
        "id": "B7", "kind": "local, subtle",
        "file": "toolz/itertoolz.py", "line": 675,
        "old": "    return zip(*(collections.deque(itertools.islice(it, i), 0) or it",
        "new": "    return zip(*(collections.deque(itertools.islice(it, i + 1), 0) or it",
        "truth_symbol": "sliding_window",
        "called": "sliding_window", "called_file": "toolz/itertoolz.py",
        "repro": "from toolz import sliding_window; assert list(sliding_window(2, [1, 2, 3, 4])) == [(1, 2), (2, 3), (3, 4)]",
        "report": "list(sliding_window(2, [1, 2, 3, 4])) returns [(2, 3), (3, 4)] but should return [(1, 2), (2, 3), (3, 4)].",
    },
    {   # local, deep inside a long function
        "id": "B8", "kind": "local, long function",
        "file": "toolz/itertoolz.py", "line": 734,
        "old": "            end = len(seq) % n", "new": "            end = len(seq) // n",
        "truth_symbol": "partition_all",
        "called": "partition_all", "called_file": "toolz/itertoolz.py",
        "repro": "from toolz import partition_all; assert list(partition_all(2, [1, 2, 3, 4, 5])) == [(1, 2), (3, 4), (5,)]",
        "report": "list(partition_all(2, [1, 2, 3, 4, 5])) raises LookupError about an invalid length instead of returning [(1, 2), (3, 4), (5,)].",
    },
]

BUG_QUESTION = (
    "Bug report from a user: {report}\n"
    "Find where the bug is in the repository (it may not be in the function the user called), "
    "explain it, and give a fix proven by apply_patch_and_test. Finish with report_bug."
)

QA = [
    {
        "id": "Q1", "symbol": "countby",
        "question": "What does countby do, and which other code in the repo does it rely on?",
        "related": {"frequencies", "getter"},
        "facts": [["frequencies"]],
    },
    {
        "id": "Q2", "symbol": "compose",
        "question": "What does compose do? Which code actually runs when the composed function is called?",
        "related": {"Compose", "Compose.__init__", "Compose.__call__"},
        "facts": [["right to left", "right-to-left", "reverse", "last function first", "last one first"]],
    },
    {
        "id": "Q3", "symbol": "_get_factory",
        "question": "What is _get_factory for, and which functions use it?",
        "related": {"merge", "merge_with", "dissoc"},
        "facts": [["factory"], ["kwargs", "keyword"]],
    },
    {
        "id": "Q4", "symbol": "assoc_in",
        "question": "How does assoc_in work, and what core code does it depend on?",
        "related": {"update_in"},
        "facts": [["update_in"]],
    },
    {
        "id": "Q5", "symbol": "merge_sorted",
        "question": "What does merge_sorted do, and which helper functions implement it?",
        "related": {"_merge_sorted_binary", "_merge_sorted_binary_key"},
        "facts": [["sorted"], ["key"]],
    },
]

QA_QUESTION = "{question} Finish with explain."


def make_buggy_copy(bug, dest):
    """Copy the pristine repo to `dest` and apply the bug's one-line change."""
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(DEFAULT_REPO, dest, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    path = dest / bug["file"]
    lines = path.read_text().splitlines(keepends=True)
    assert lines[bug["line"] - 1].rstrip("\n") == bug["old"], (bug["id"], lines[bug["line"] - 1])
    lines[bug["line"] - 1] = bug["new"] + "\n"
    path.write_text("".join(lines))
    return dest
