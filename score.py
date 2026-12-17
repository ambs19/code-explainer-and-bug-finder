"""Score saved traces. Scoring is independent of the agent's own checks:
every setup is judged by the same rules against the real repo.

Bug tasks
  answered      a final answer was produced (agent: accepted; direct: valid JSON)
  symbol_ok     named symbol == the symbol that contains the injected bug
  line_ok       bug_location == the exact injected line (near_ok: within 2 lines)
  fix_ok        the proposed fix, applied to a fresh buggy copy, makes ALL tests pass
                AND a hidden repro of the user's report pass (so a fix cannot just
                "pass the tests" when no test covers the bug, as in B5)
  unsupported   claims not backed by the repo or by tool output: a location that is
                not a real non-blank line, a fix whose `old` text is not in the file,
                a test named as failing that does not fail, test output that never
                appeared, a related symbol that does not exist or is not linked in the
                call graph
QA tasks
  related precision / recall against hand-written references, facts present in the
  summary, and the same unsupported-claim rule for citations and related symbols.

  python score.py            -> prints tables, writes results/summary.json
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from statistics import mean

from repo_index import RepoIndex
from repo_tools import apply_patch, run_pytest
from tasks import BUGS, QA, make_buggy_copy

HERE = Path(__file__).resolve().parent
TRACES = HERE / "traces"
RESULTS = HERE / "results"
WORK = HERE / "work" / "score"
SETUPS = ["direct", "nochecks", "agent"]
LOC = re.compile(r"^\s*`?([\w./-]+\.py):(\d+)")

INDEX = RepoIndex(HERE / "target" / "toolz_src")


def norm_symbol(name):
    """'toolz.itertoolz.frequencies' -> 'frequencies'; keeps 'Compose.__call__'."""
    name = str(name).strip().strip("`").removesuffix("()")
    parts = name.split(".")
    for i in range(len(parts)):
        candidate = ".".join(parts[i:])
        if candidate in INDEX.symbols:
            return candidate
    return name


def parse_loc(text):
    m = LOC.match(str(text))
    return (m.group(1), int(m.group(2))) if m else None


def real_line(loc):
    if loc is None or loc[0] not in INDEX.lines:
        return False
    lines = INDEX.lines[loc[0]]
    return 1 <= loc[1] <= len(lines) and lines[loc[1] - 1].strip() != ""


def squash(text):
    return " ".join(str(text).split())


def related_claims(symbol, related):
    """Return (n_claims, n_unsupported, normalized set)."""
    names = {norm_symbol(r) for r in related if str(r).strip()} if isinstance(related, list) else set()
    near = INDEX.neighbours(symbol, 2) if symbol in INDEX.symbols else set()
    bad = sum(1 for n in names if n not in INDEX.symbols or n not in near)
    return len(names), bad, names


# ---------------- bugs ----------------
_bug_cache = {}


def buggy_repo(bug):
    if bug["id"] not in _bug_cache:
        repo = make_buggy_copy(bug, WORK / bug["id"])
        output, failed, _ = run_pytest(repo)
        _bug_cache[bug["id"]] = (repo, output, failed)
    return _bug_cache[bug["id"]]


def fix_works(bug, fix):
    if not isinstance(fix, dict) or not fix.get("old"):
        return False, False
    repo, _, _ = buggy_repo(bug)
    file = str(fix.get("file", "")).strip()
    old, new = str(fix.get("old", "")), str(fix.get("new", ""))
    applicable = (repo / file).is_file() and (repo / file).read_text().count(old) == 1
    passed, _ = apply_patch(repo, file, old, new)
    if not passed:
        return False, applicable
    # Re-apply in a scratch copy to run the hidden repro.
    scratch = make_buggy_copy(bug, WORK / f"{bug['id']}_repro")
    path = scratch / file
    path.write_text(path.read_text().replace(old, new, 1))
    ok = subprocess.run([sys.executable, "-c", bug["repro"]], cwd=scratch,
                        capture_output=True, timeout=30).returncode == 0
    return ok, applicable


def score_bug(bug, result):
    final = result.get("final") or {}
    answered = result.get("status") == "done" and isinstance(final, dict)
    row = {"answered": answered, "symbol_ok": False, "line_ok": False, "near_ok": False, "fix_ok": False,
           "claims": 0, "unsupported": 0, "steps": result.get("steps"), "seconds": result.get("seconds")}
    if not answered:
        return row
    _, real_output, real_failed = buggy_repo(bug)
    symbol = norm_symbol(final.get("symbol", ""))
    loc = parse_loc(final.get("bug_location", ""))
    row["symbol_ok"] = symbol == bug["truth_symbol"]
    row["line_ok"] = loc == (bug["file"], bug["line"])
    row["near_ok"] = bool(loc) and loc[0] == bug["file"] and abs(loc[1] - bug["line"]) <= 2

    claims, bad = 1, 0 if real_line(loc) else 1
    fix = final.get("fix")
    if isinstance(fix, dict) and fix.get("old"):
        claims += 1
        row["fix_ok"], applicable = fix_works(bug, fix)
        bad += 0 if applicable else 1
    test = str(final.get("evidence_test", "") or "").strip()
    if test:
        claims += 1
        bad += 0 if test in real_failed else 1
    output = squash(final.get("evidence_output", "") or "")
    if output:
        claims += 1
        seen = squash(real_output + " ".join(str(s.get("observation", "")) for s in result.get("trace", [])))
        bad += 0 if output in seen else 1
    n, nbad, _ = related_claims(symbol, final.get("related", []))
    row["claims"], row["unsupported"] = claims + n, bad + nbad
    return row


# ---------------- QA ----------------
def score_qa(item, result):
    final = result.get("final") or {}
    answered = result.get("status") == "done" and isinstance(final, dict)
    row = {"answered": answered, "symbol_ok": False, "precision": 0.0, "recall": 0.0,
           "facts_ok": False, "claims": 0, "unsupported": 0,
           "steps": result.get("steps"), "seconds": result.get("seconds")}
    if not answered:
        return row
    symbol = norm_symbol(final.get("symbol", ""))
    row["symbol_ok"] = symbol == item["symbol"]
    n, nbad, names = related_claims(item["symbol"], final.get("related", []))
    hit = names & item["related"]
    row["precision"] = len(hit) / len(names) if names else 0.0
    row["recall"] = len(hit) / len(item["related"])
    summary = str(final.get("summary", "")).lower()
    row["facts_ok"] = all(any(p in summary for p in group) for group in item["facts"])
    allowed = {item["symbol"]} | item["related"]
    cites = final.get("citations", []) if isinstance(final.get("citations"), list) else []
    cbad = 0
    for c in cites:
        loc = parse_loc(c)
        inside = real_line(loc) and INDEX.symbol_at(*loc) is not None and any(
            INDEX.symbols[s].file == loc[0] and INDEX.symbols[s].start <= loc[1] <= INDEX.symbols[s].end
            for s in allowed if s in INDEX.symbols)
        cbad += 0 if inside else 1
    row["claims"], row["unsupported"] = n + len(cites), nbad + cbad
    return row


def load(setup, task_id):
    return [json.loads(p.read_text()) for p in sorted((TRACES / setup).glob(f"{task_id}_*.json"))]


def pct(values):
    return round(100 * mean(values), 1) if values else None


def main():
    global TRACES
    if len(sys.argv) > 1:          # e.g. python score.py traces_v2
        TRACES = HERE / sys.argv[1]
    per_task, summary = {}, {}
    for setup in SETUPS:
        bug_rows, qa_rows = [], []
        for bug in BUGS:
            rows = [score_bug(bug, r) for r in load(setup, bug["id"])]
            per_task[f"{setup}/{bug['id']}"] = rows
            bug_rows += rows
        for item in QA:
            rows = [score_qa(item, r) for r in load(setup, item["id"])]
            per_task[f"{setup}/{item['id']}"] = rows
            qa_rows += rows
        claims = sum(r["claims"] for r in bug_rows)
        qclaims = sum(r["claims"] for r in qa_rows)
        summary[setup] = {
            "bug_runs": len(bug_rows),
            "answered": pct([r["answered"] for r in bug_rows]),
            "localized_symbol": pct([r["symbol_ok"] for r in bug_rows]),
            "localized_line": pct([r["line_ok"] for r in bug_rows]),
            "localized_line_pm2": pct([r["near_ok"] for r in bug_rows]),
            "fixed": pct([r["fix_ok"] for r in bug_rows]),
            "bug_unsupported_rate": round(100 * sum(r["unsupported"] for r in bug_rows) / claims, 1) if claims else None,
            "bug_mean_seconds": round(mean(r["seconds"] or 0 for r in bug_rows), 1) if bug_rows else None,
            "qa_runs": len(qa_rows),
            "qa_answered": pct([r["answered"] for r in qa_rows]),
            "qa_related_precision": pct([r["precision"] for r in qa_rows]),
            "qa_related_recall": pct([r["recall"] for r in qa_rows]),
            "qa_facts": pct([r["facts_ok"] for r in qa_rows]),
            "qa_unsupported_rate": round(100 * sum(r["unsupported"] for r in qa_rows) / qclaims, 1) if qclaims else None,
        }
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"summary{'' if TRACES.name == 'traces' else '_' + TRACES.name}.json").write_text(json.dumps({"summary": summary, "per_task": per_task}, indent=2))

    print("\nOverall (percent of runs; unsupported = percent of claims)")
    keys = list(next(iter(summary.values())).keys())
    print(f"{'metric':24}" + "".join(f"{s:>10}" for s in SETUPS))
    for k in keys:
        print(f"{k:24}" + "".join(f"{str(summary[s][k]):>10}" for s in SETUPS))

    print("\nPer bug: symbol / line / fixed out of runs")
    for bug in BUGS:
        cells = []
        for s in SETUPS:
            rows = per_task[f"{s}/{bug['id']}"]
            cells.append(f"{sum(r['symbol_ok'] for r in rows)}/{sum(r['line_ok'] for r in rows)}/"
                         f"{sum(r['fix_ok'] for r in rows)} of {len(rows)}")
        print(f"{bug['id']} {bug['kind']:24}" + "".join(f"{c:>14}" for c in cells))
    print("\nPer question: recall (mean) / facts")
    for item in QA:
        cells = []
        for s in SETUPS:
            rows = per_task[f"{s}/{item['id']}"]
            rec = pct([r["recall"] for r in rows])
            cells.append(f"{rec}/{sum(r['facts_ok'] for r in rows)} of {len(rows)}")
        print(f"{item['id']} {item['symbol']:16}" + "".join(f"{c:>14}" for c in cells))


if __name__ == "__main__":
    main()
