"""Tools the repo agent can call. Each returns plain text and records what it
showed in `state`, so repo_checks.py can compare the final answer to evidence.
"""

import difflib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from repo_index import RepoIndex, is_test_file, source_files

TEST_TIMEOUT = 60
MAX_OUTPUT = 2500
MAX_SYMBOL_LINES = 90
MAX_SEARCH_HITS = 15


class RepoState:
    """Everything the tools have actually shown during one run."""

    def __init__(self, repo_dir):
        self.repo_dir = Path(repo_dir)
        self.index = RepoIndex(repo_dir)
        self.shown_lines = set()     # (file, line) pairs shown by read_symbol
        self.read_symbols = set()
        self.saw_overview = False
        self.tests_ran = False
        self.test_output = ""
        self.test_results = {}       # short test name -> "FAILED"/"ERROR" (failures only)
        self.patches = []            # dicts: file, old, new, passed, summary
        self.hints = False           # v2 improvement: show the closest real line on a bad patch


# ---------------- pytest helpers ----------------
def run_pytest(repo_dir, selector=""):
    """Run the target repo's tests. Returns (output, failed_dict, counts_line)."""
    command = [sys.executable, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider",
               "toolz/tests"]
    if selector:
        command += ["-k", selector]
    try:
        done = subprocess.run(command, cwd=repo_dir, capture_output=True, text=True,
                              timeout=TEST_TIMEOUT)
    except subprocess.TimeoutExpired:
        return f"ERROR: tests did not finish within {TEST_TIMEOUT} seconds.", {"<timeout>": "ERROR"}, "timeout"
    output = done.stdout + done.stderr
    failed = {}
    for status, test in re.findall(r"^(FAILED|ERROR) \S+::(\w+)", output, re.MULTILINE):
        failed[test] = status
    counts = output.strip().splitlines()[-1] if output.strip() else ""
    return output, failed, counts


def _short_output(output, failed, counts):
    """Counts and failing names first, then the start of the failure details."""
    head = f"Result: {counts}\nFailing tests: {sorted(failed) or 'none'}\n"
    detail = output
    marker = output.find("= FAILURES =")
    if marker != -1:
        detail = output[marker:]
    if len(detail) > MAX_OUTPUT:
        detail = detail[:MAX_OUTPUT] + "\n...[output cut]"
    return head + "--- details ---\n" + detail


# ---------------- tools ----------------
def repo_overview(state, args):
    state.saw_overview = True
    by_file = {}
    for s in state.index.symbols.values():
        if s.kind != "method":
            by_file.setdefault(s.file, []).append(s.name)
    lines = ["Source files and their top-level functions/classes "
             "(methods are named Class.method; tests live in toolz/tests/):"]
    for rel in source_files(state.repo_dir):
        names = by_file.get(rel, [])
        if names:
            lines.append(f"- {rel}: {', '.join(names)}")
    return "\n".join(lines)


def search_code(state, args):
    query = str(args.get("query", "")).strip()
    if not query:
        return 'ERROR: search_code needs args {"query": "<text>"}.'
    hits = []
    for rel in source_files(state.repo_dir):
        for n, text in enumerate(state.index.lines[rel], start=1):
            if query.lower() in text.lower():
                symbol = state.index.symbol_at(rel, n) or "-"
                hits.append(f"{rel}:{n} [{symbol}] {text.strip()}")
    names = [n for n in state.index.symbols if query.lower() in n.lower()]
    out = [f"Symbols whose name contains '{query}': {names[:20] or 'none'}",
           f"Lines containing '{query}' ({len(hits)} found, showing {min(len(hits), MAX_SEARCH_HITS)}):"]
    out += hits[:MAX_SEARCH_HITS]
    return "\n".join(out)


def _unknown_symbol(state, name):
    close = difflib.get_close_matches(name, list(state.index.symbols), n=5, cutoff=0.5)
    return (f"ERROR: no symbol named '{name}'. Close matches: {close or 'none'}. "
            "Use repo_overview or search_code to find real names.")


def normalize_name(state, name):
    """v2: accept 'toolz/itertoolz.py:partition_all' or 'toolz.itertoolz.partition_all'."""
    name = name.strip()
    if not state.hints or name in state.index.symbols:
        return name
    name = name.split(":")[-1].removesuffix("()")
    parts = name.split(".")
    for i in range(len(parts)):
        if ".".join(parts[i:]) in state.index.symbols:
            return ".".join(parts[i:])
    return name


def read_symbol(state, args):
    name = normalize_name(state, str(args.get("name", "")))
    index = state.index
    if name not in index.symbols:
        return _unknown_symbol(state, name)
    s = index.symbols[name]
    rows = index.symbol_lines(name)
    cut = len(rows) > MAX_SYMBOL_LINES
    rows = rows[:MAX_SYMBOL_LINES]
    state.read_symbols.add(name)
    for n, _ in rows:
        state.shown_lines.add((s.file, n))
    body = "\n".join(f"{s.file}:{n:<4}| {text}" for n, text in rows)
    note = f"\n...[cut at {MAX_SYMBOL_LINES} lines; read a method like {name}.__init__ instead]" if cut else ""
    return f"{s.kind} {name} ({s.location()}):\n{body}{note}"


def _edges(state, name, which):
    index = state.index
    if name not in index.symbols:
        return _unknown_symbol(state, name)
    graph = index.callees if which == "callees" else index.callers
    found = sorted(graph[name])
    if not found:
        return f"No project {which} found for '{name}' (static call graph; builtins not listed)."
    rows = [f"- {n} ({index.symbols[n].location()})" for n in found]
    return f"Project {which} of '{name}':\n" + "\n".join(rows)


def find_callers(state, args):
    return _edges(state, normalize_name(state, str(args.get("name", ""))), "callers")


def find_callees(state, args):
    return _edges(state, normalize_name(state, str(args.get("name", ""))), "callees")


def run_tests(state, args):
    selector = str(args.get("selector", "") or "").strip()
    output, failed, counts = run_pytest(state.repo_dir, selector)
    state.tests_ran = True
    state.test_output = output
    state.test_results = failed
    return _short_output(output, failed, counts)


def apply_patch(repo_dir, file, old, new):
    """Copy the repo to a sandbox, replace `old` with `new` once, run all tests.

    Returns (passed, message). The real repo is never modified.
    """
    if is_test_file(file):
        return False, "REJECTED: patches may not edit test files."
    path = Path(repo_dir) / file
    if file not in source_files(repo_dir) or not path.exists():
        return False, f"REJECTED: '{file}' is not a source file. Valid files: {source_files(repo_dir)}."
    text = path.read_text()
    if not old.strip():
        return False, "REJECTED: 'old' is empty. Copy the exact code to replace."
    found = text.count(old)
    if found != 1:
        return False, (f"REJECTED: 'old' must appear exactly once in {file}, found {found} times. "
                       "Copy the exact line(s) without the 'file:line|' prefix, keeping indentation.")
    with tempfile.TemporaryDirectory() as tmp:
        sandbox = Path(tmp) / "repo"
        shutil.copytree(repo_dir, sandbox, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        (sandbox / file).write_text(text.replace(old, new, 1))
        output, failed, counts = run_pytest(sandbox)
    if failed:
        return False, f"PATCH FAILED: tests still failing: {sorted(failed)}. Result: {counts}"
    if "passed" not in counts:
        return False, f"PATCH FAILED: tests did not run cleanly. Result: {counts}"
    return True, f"PATCH OK: all tests pass in the sandbox. Result: {counts}"


def apply_patch_and_test(state, args):
    file = str(args.get("file", "")).strip()
    old = args.get("old", "")
    new = args.get("new", "")
    if not isinstance(old, str) or not isinstance(new, str):
        return "ERROR: 'old' and 'new' must be strings."
    passed, message = apply_patch(state.repo_dir, file, old, new)
    state.patches.append({"file": file, "old": old, "new": new, "passed": passed})
    if state.hints and "found 0 times" in message:
        message += _closest_lines_hint(state, file, old)
    return message


def _closest_lines_hint(state, file, old):
    """v2: for each line of `old` that is not in the file, show the closest real line."""
    real = state.index.lines.get(file, [])
    stripped = [r.strip() for r in real]
    notes = []
    for line in old.splitlines():
        if line.strip() and line.strip() not in stripped:
            close = difflib.get_close_matches(line.strip(), stripped, n=1, cutoff=0.4)
            if close:
                n = stripped.index(close[0]) + 1
                notes.append(f"  your line:  {line.strip()!r}\n  real line {file}:{n}: {real[n - 1].strip()!r}")
            else:
                notes.append(f"  your line:  {line.strip()!r} (no similar line in {file})")
    if not notes:
        return ""
    return "\nThese lines of 'old' are not in the file:\n" + "\n".join(notes[:3])


TOOLS = {
    "repo_overview": repo_overview,
    "search_code": search_code,
    "read_symbol": read_symbol,
    "find_callers": find_callers,
    "find_callees": find_callees,
    "run_tests": run_tests,
    "apply_patch_and_test": apply_patch_and_test,
}
