"""Run the final evaluation: 3 setups x (8 bugs + 5 questions) x N runs.

Setups (all use qwen3:8b):
  direct    the model gets the question + the pasted source file, no tools
  nochecks  the repo agent with tools, but any well-formed final answer is accepted
  agent     the full repo agent: tools + Python checks on the final answer

Traces go to traces/<setup>/<task>_<run>.json. Existing traces are
skipped, so the run can be stopped and resumed. Score with score.py.

  python evaluate_final.py --runs 3
  python evaluate_final.py --setups agent --tasks B1,Q2 --runs 1
  python evaluate_final.py --improved --setups agent,nochecks --tasks B2 --runs 3
"""

import argparse
import time
from pathlib import Path

from baseline_direct import direct_bug, direct_qa
from repo_agent import DEFAULT_REPO, run_agent
from repo_index import RepoIndex
from tasks import BUG_QUESTION, BUGS, QA, QA_QUESTION, make_buggy_copy

HERE = Path(__file__).resolve().parent
TRACES = HERE / "traces"
WORK = HERE / "work"


def run_one(setup, task, run, traces=TRACES, improved=False):
    path = traces / setup / f"{task['id']}_{run}.json"
    if path.exists():
        return "skip"
    is_bug = task["id"].startswith("B")
    repo = (make_buggy_copy(task, WORK / f"{setup}_{task['id']}{'_v2' if improved else ''}")
            if is_bug else DEFAULT_REPO)
    if setup == "direct":
        if is_bug:
            direct_bug(task, repo, path)
        else:
            file = RepoIndex(DEFAULT_REPO).symbols[task["symbol"]].file
            direct_qa(task, repo, file, path)
    else:
        question = (BUG_QUESTION.format(report=task["report"]) if is_bug
                    else QA_QUESTION.format(question=task["question"]))
        run_agent(question, repo, checks=(setup == "agent"), trace_path=path, verbose=False,
                  improved=improved)
    return "ran"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--setups", default="direct,agent,nochecks")
    parser.add_argument("--tasks", default="")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--improved", action="store_true",
                        help="v2 fixes on; traces go to traces_v2/")
    a = parser.parse_args()
    tasks = BUGS + QA
    if a.tasks:
        wanted = set(a.tasks.split(","))
        tasks = [t for t in tasks if t["id"] in wanted]
    setups = a.setups.split(",")
    # Direct first (different context size), then the agents interleaved by run
    # so a partial run still gives balanced numbers.
    order = []
    if "direct" in setups:
        order += [("direct", t, r) for r in range(1, a.runs + 1) for t in tasks]
    for r in range(1, a.runs + 1):
        for t in tasks:
            for s in setups:
                if s != "direct":
                    order.append((s, t, r))
    for i, (setup, task, run) in enumerate(order, start=1):
        started = time.time()
        try:
            what = run_one(setup, task, run, HERE / "traces_v2" if a.improved else TRACES, a.improved)
        except Exception as exc:          # keep going; the missing trace shows up in scoring
            what = f"error: {exc!r}"
        print(f"[{i}/{len(order)}] {setup:8} {task['id']} run {run}: {what} "
              f"({time.time() - started:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
