"""Python checks on the repo agent's final answer.

`explain` answers a "what does this do / what is it related to" question.
`report_bug` answers a debugging question. Every claim must match evidence
the tools produced in this run; each rejection says what would be valid.

With checks disabled (the ablation setup), only the answer's shape is checked.
"""

import re

LOCATION = re.compile(r"^\s*([\w./-]+\.py):(\d+)\s*$")

EXPLAIN_FIELDS = {"symbol": str, "summary": str, "citations": list, "related": list}
BUG_FIELDS = {"symbol": str, "summary": str, "bug_location": str, "evidence_test": str,
              "evidence_output": str, "fix": dict, "related": list}


def _squash(text):
    return " ".join(str(text).split())


def parse_location(text):
    match = LOCATION.match(str(text))
    if not match:
        return None
    return match.group(1), int(match.group(2))


def _shape(args, fields):
    missing = [f for f in fields if f not in args]
    if missing:
        return f"REJECTED: missing fields {missing}. Required: {list(fields)}."
    wrong = [f for f, t in fields.items() if not isinstance(args[f], t)]
    if wrong:
        types = {f: fields[f].__name__ for f in wrong}
        return f"REJECTED: wrong types for {types}. citations/related are lists, fix is an object."
    return None


def _symbol_ok(args, state):
    name = args["symbol"].strip()
    index = state.index
    if name not in index.symbols:
        return f"REJECTED: '{name}' is not a symbol in this repo. Use a name from repo_overview/search_code."
    if name not in state.read_symbols:
        return f"REJECTED: you have not read '{name}'. Call read_symbol on it first."
    return None


def _citations_ok(citations, state):
    if not citations:
        return "REJECTED: citations is empty. Cite 1-5 lines as \"file.py:line\" from read_symbol output."
    if len(citations) > 5:
        return "REJECTED: cite at most 5 lines, the most important ones."
    for c in citations:
        loc = parse_location(c)
        if loc is None:
            return f"REJECTED: citation {c!r} is not in the form \"toolz/file.py:123\"."
        if loc not in state.shown_lines:
            return (f"REJECTED: citation {c!r} is not a line you were shown by read_symbol. "
                    f"Symbols read so far: {sorted(state.read_symbols)}.")
    return None


def _related_ok(symbol, related, state):
    index = state.index
    near = index.neighbours(symbol, hops=2)
    for r in related:
        r = str(r).strip()
        if r not in index.symbols:
            return f"REJECTED: related symbol '{r}' does not exist in this repo."
        if r not in near:
            return (f"REJECTED: '{r}' is not connected to '{symbol}' in the call graph (2 steps). "
                    "Use find_callers/find_callees to find code that is really related, or remove it.")
    return None


def check_explain(args, state, checks=True):
    error = _shape(args, EXPLAIN_FIELDS)
    if error:
        return False, error
    if not checks:
        return True, "ACCEPTED (checks disabled)."
    for error in (_symbol_ok(args, state),
                  _citations_ok(args["citations"], state),
                  _related_ok(args["symbol"].strip(), args["related"], state)):
        if error:
            return False, error
    if not args["summary"].strip():
        return False, "REJECTED: summary is empty."
    return True, f"ACCEPTED: explanation of '{args['symbol']}'."


def check_report_bug(args, state, checks=True):
    error = _shape(args, BUG_FIELDS)
    if error:
        return False, error
    if not checks:
        return True, "ACCEPTED (checks disabled)."
    error = _symbol_ok(args, state)
    if error:
        return False, error
    symbol = state.index.symbols[args["symbol"].strip()]

    loc = parse_location(args["bug_location"])
    if loc is None:
        return False, "REJECTED: bug_location must look like \"toolz/file.py:123\"."
    if loc not in state.shown_lines:
        return False, f"REJECTED: bug_location {args['bug_location']!r} is not a line read_symbol showed you."
    if loc[0] != symbol.file or not (symbol.start <= loc[1] <= symbol.end):
        return False, (f"REJECTED: bug_location is not inside '{symbol.name}' "
                       f"({symbol.location()}). Point at the buggy line inside the symbol you name.")

    if not state.tests_ran:
        return False, "REJECTED: run_tests has not been called. Run the tests to get evidence."
    test = args["evidence_test"].strip()
    if not test and not state.test_results:
        # No test fails at all: the bug is a test gap. Allowed, but the answer is
        # then only "suspected" (a passing patch proves no regression, not the fix).
        # (Found by score.py after the evaluation: evidence_output was not checked
        # on this path, and one run invented an error message here.)
        if args["evidence_output"].strip():
            return False, ("REJECTED: no test fails, so there is no test output to cite. "
                           "Set evidence_output to \"\".")
    elif state.test_results.get(test) not in ("FAILED", "ERROR"):
        return False, (f"REJECTED: evidence_test '{test}' is not a failing test in the latest run. "
                       f"Failing tests: {sorted(state.test_results) or 'none (use \"\")'}.")
    else:
        output = _squash(args["evidence_output"])
        if not output or output not in _squash(state.test_output):
            return False, ("REJECTED: evidence_output must be copied exactly from the pytest output, "
                           "for example the line starting with 'E   assert'.")

    fix = args["fix"]
    if fix:
        same = [p for p in state.patches if p["passed"] and p["file"] == str(fix.get("file", "")).strip()
                and p["old"] == fix.get("old") and p["new"] == fix.get("new")]
        if not same:
            return False, ("REJECTED: fix must be exactly a patch that passed apply_patch_and_test. "
                           "Call apply_patch_and_test with it first.")
    elif not state.patches:
        return False, ("REJECTED: fix is empty but you never tried apply_patch_and_test. "
                       "Try a fix first; use {} only if no attempt passes.")

    error = _related_ok(symbol.name, args["related"], state)
    if error:
        return False, error
    if not args["summary"].strip():
        return False, "REJECTED: summary is empty."
    verified = "verified fix" if fix else "no verified fix"
    return True, f"ACCEPTED: bug in '{symbol.name}' ({verified})."


FINAL_CHECKS = {"explain": check_explain, "report_bug": check_report_bug}
