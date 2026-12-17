# Code Explainer and Bug Finder: a Repo Agent

CSYE 7374 Agentic AI final project · Huizhen Zheng (individual project)

This agent answers questions about a **real open-source repository** and debugs it with **verified fixes**.
The repository is [`toolz`](https://github.com/pytoolz/toolz): about 3,400 lines of source and 186 tests, pinned at one commit.
It builds on my mini project ([ambs19/code-explainer](https://github.com/ambs19/code-explainer)), which explained one function in a 3-function toy project.

The agent answers two kinds of questions:

* **Explain**: "What does `compose` do, and which code actually runs?" The answer cites real `file:line` locations and lists related code that is linked in the call graph.
* **Debug**: "Bug report: `countby(...)` returns the wrong counts." The agent finds the line that contains the bug (often in a *different* function or file than the one the user called), cites a failing test, and proposes a fix that has been **proven in a sandbox**: all tests pass and no test file was edited.

The model is local **qwen3:8b** through Ollama. Python does the indexing, runs the tests and patches, and checks every claim.

![Architecture](docs/architecture.png)

**Report:** [docs/Final_Report.pdf](docs/Final_Report.pdf) · **Results:** [RESULTS_FINAL.md](RESULTS_FINAL.md)

## What is new compared with the mini project

| | Mini project | Final |
|---|---|---|
| Target | 3 functions in 1 file (toy) | real repo: `toolz` pinned at commit `451af60`, 145 symbols, 186 tests |
| Code navigation | `list_functions`, `read_function` | `ast` index of functions, classes and methods; `repo_overview`, `search_code`, `read_symbol`, `find_callers`, `find_callees` |
| Tests | run all tests | run all tests or a `-k` selection; failing tests parsed |
| Fixes | suggested in text, not verified | `apply_patch_and_test`: patch a sandbox copy and run the whole suite; test files can't be edited |
| Checks | code lines and test output must be real | plus: `file:line` citations must have been shown, "related" code must be linked in the call graph (2 steps), and a reported fix must equal a patch that passed |
| Evaluation | 5 hand cases | 8 injected bugs + 5 Q&A questions, 3 setups (direct LLM, agent without checks, full agent), scored from saved traces |

## Results in brief (qwen3:8b)

| Debugging, 8 injected bugs | direct LLM | agent, no checks | agent v1 | agent v2 |
|---|---|---|---|---|
| produced an answer | 100% | 31% | 37.5% | 56% |
| fixed (all tests + hidden repro) | 25% | 25% | 37.5% | 37.5% |
| unsupported claims | 43% | 24% | 0% | 3% |

The checked agent's answers are backed by evidence, but it often fails to finish. The main cause is repetition loops in the 8B model.
See [RESULTS_FINAL.md](RESULTS_FINAL.md) and the report for the full analysis.

## Layout

```
repo_index.py       ast index: symbols with file/line ranges + call graph
repo_tools.py       the tools the model can call (and the sandboxed patch runner)
repo_checks.py      Python checks on the final answer (explain / report_bug)
repo_prompts.py     system prompt
repo_agent.py       the agent loop (JSON action -> validate -> run tool -> observe)
baseline_direct.py  baseline: same model, question + pasted source file, no tools
tasks.py            8 injected bugs (with hidden repros) + 5 Q&A questions with references
evaluate_final.py   runs all setups, saves traces to traces/<setup>/ (v2: traces_v2/)
score.py            scores traces, writes results/summary*.json
harness_tests/      14 tests of the harness itself (no model needed)
target/toolz_src/   pinned copy of toolz (BSD license; see PINNED.txt)
traces/, traces_v2/ every run's full trace (evidence for the report)
results/            scored results
docs/               report PDF and architecture diagram
```

## How to run

You need Python 3.10+ and [Ollama](https://ollama.com).

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
ollama pull qwen3:8b
```

Run the harness tests. They need no model:

```bash
python -m pytest harness_tests -q
```

Ask the agent a question about the clean repo:

```bash
python repo_agent.py "What does compose do? Which code actually runs when the composed function is called? Finish with explain."
```

Debug an injected bug. First make a buggy copy under `work/`:

```bash
python -c "from tasks import BUGS, make_buggy_copy; make_buggy_copy(BUGS[0], 'work/demo_B1')"
```

```bash
python repo_agent.py --repo work/demo_B1 "Bug report from a user: countby(len, ['cat', 'mouse', 'dog']) returns {3: 1, 5: 1} but should return {3: 2, 5: 1}. Find where the bug is in the repository (it may not be in the function the user called), explain it, and give a fix proven by apply_patch_and_test. Finish with report_bug."
```

Add `--improved` to turn on the v2 fixes, or `--no-checks` for the ablation.

Rerun the evaluation, which takes a few hours on an M3 laptop. Existing traces are skipped, so delete `traces/` to start over:

```bash
python evaluate_final.py --runs 3
```

```bash
python score.py
```

```bash
python score.py traces_v2
```
