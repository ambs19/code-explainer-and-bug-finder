# Final evaluation results

The model is qwen3:8b (local, Ollama, temperature 0.2) in every setup. The target is toolz pinned at commit `451af60`.
Raw traces are in `traces/` (v1) and `traces_v2/` (v2). Scores come from `score.py`, which judges every
setup by the same rules against the real repo and is independent of the agent's own checks.

## Setups

| Setup | What the model gets | Runs per task |
|---|---|---|
| **direct** | the question plus the whole source file of the function the user mentioned, with line numbers; one answer, no tools | 3 |
| **nochecks** | the repo agent's tools, but any well-formed final answer is accepted | 2 |
| **agent (v1)** | tools plus the Python checks on the final answer | 2 |
| **agent (v2)** | v1 plus three fixes for failures found in v1 (see below); bugs only | 2 |

The agent runs were cut from 3 to 2 per task to fit the deadline, following the cut order planned in the proposal.

## Debugging: 8 injected one-line bugs

Each bug changes one line of toolz. The question is a user bug report naming the function the user called, which is often not
where the bug is. A **fix** counts only if, on a fresh buggy copy, all 186 tests pass **and** a hidden repro of the report passes.

| Metric (% of runs) | direct | nochecks | agent v1 | agent v2 |
|---|---|---|---|---|
| answered | 100 | 31.2 | 37.5 | **56.2** |
| bug symbol correct | **62.5** | 25.0 | 31.2 | 50.0 |
| exact bug line | 4.2 | 25.0 | 25.0 | **31.2** |
| bug line within ±2 | 29.2 | 25.0 | 31.2 | **50.0** |
| fixed (tests + hidden repro) | 25.0 | 25.0 | **37.5** | **37.5** |
| unsupported claims (% of claims) | 43.3 | 24.0 | **0.0** | 3.0 * |
| mean seconds per task | 156 | 308 | 437 | 310 |

\* One claim. On the "no failing test" path the check did not verify `evidence_output`, and one run invented an error message there.
`score.py` caught it; the check is now fixed and has a regression test.

Per bug, the counts are symbol / exact line / fixed:

| Bug | Kind | direct (of 3) | nochecks (of 2) | agent v1 (of 2) | agent v2 (of 2) |
|---|---|---|---|---|---|
| B1 `frequencies` (user called `countby`) | callee, other file | 0/0/0 | 2/2/2 | 2/1/2 | 2/1/2 |
| B2 `_get_factory` (user called `merge`) | callee, same file | 0/0/0 | 0/0/0 | 0/0/0 | 0/0/0 |
| B3 `Compose.__init__` (user called `compose`) | callee, class method | 0/0/3 † | 0/0/0 | 0/0/1 † | 0/0/0 |
| B4 `update_in` (user called `assoc_in`) | callee, same file | 3/0/0 | 0/0/0 | 1/1/1 | 0/0/0 |
| B5 `get_in` | local, **no failing test** | 3/0/0 | 0/0/0 | 2/2/2 | 2/2/2 |
| B6 `take_nth` | local | 3/1/3 | 2/2/2 | 0/0/0 | 2/2/2 |
| B7 `sliding_window` | local, subtle | 3/0/0 | 0/0/0 | 0/0/0 | 0/0/0 |
| B8 `partition_all` | local, long function | 3/0/0 | 0/0/0 | 0/0/0 | 2/0/0 |

† "Patch-over" fixes. The model reversed the function list a second time inside `compose`, which makes the tests and the repro
pass while the real bug in `Compose.__init__` stays. If these are excluded, direct fixes 12.5% of runs.

## Explanation Q&A: 5 questions with hand-written references

| Metric | direct (15 runs) | nochecks (10) | agent v1 (10) |
|---|---|---|---|
| answered | 100 | 100 | 100 |
| related-code precision | 39.0 | 90.0 | **100** |
| related-code recall | 86.7 | 81.7 | **86.7** |
| key facts in summary ‡ | 53.3 | **100** | 80.0 |
| unsupported claims (% of claims) | 31.5 | 5.3 | **0.0** |

‡ A keyword check. Agent Q2 scored 0/2, but one of those summaries ("starts with the rightmost function and moving left") is
correct and simply not in the phrase list. The other ("starts with the first function") is really wrong.

## What failed, and why (from the traces)

**v1 agent, 10 of 16 bug runs failed:**

- 7 hit the step limit in a **repetition loop**. The model re-read the same symbol up to 15 times in a row. Context was far from
  full (under 8k of 16k tokens in most cases), so this is a model behaviour, not truncation.
- 3 were stopped as **stuck** after the same rejected answer came back 3 times:
  - In B2, the patch text was copied inexactly (two quote characters dropped), so it never applied.
  - In B6 (both runs), the model kept citing a test assertion it had invented, even after seeing the real one.

**nochecks, 11 of 16 bug runs failed.** All 11 were repetition loops. Without rejections there is no stuck signal at all.

**v2 fixes:**

1. Warn when the exact same action repeats.
2. When a patch's `old` text is not in the file, show the closest real line.
3. Accept names like `toolz/itertoolz.py:partition_all`.

**Result:** answered went from 37.5% to 56.2%, and line within ±2 from 31% to 50%. B6 and B8 recovered. Fixed stayed at 37.5%.

**Remaining v2 failures:**

- The loop moved from reading to **patching**: B4 and B7 repeated `apply_patch_and_test` 13–14 times, despite the warning each time.
- `report_bug` still rejects module-qualified names such as `toolz.functoolz.compose` (B3).
- Inexact copying of test output (B4).
