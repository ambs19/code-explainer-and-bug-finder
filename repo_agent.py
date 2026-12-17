"""The repo agent loop (same harness design as the mini project, scaled to a repo).

Model proposes one JSON action -> Python validates it -> the tool runs ->
the observation goes back to the model, until a final answer passes
repo_checks.py, the step limit is hit, or the model repeats a rejected action.

Usage:
  python repo_agent.py "Why does countby(len, ['cat','mouse','dog']) return {3: 1, 5: 1}?"
  python repo_agent.py --repo path/to/toolz_copy --no-checks "..."
"""

import argparse
import json
import time
from pathlib import Path

import requests

from repo_checks import FINAL_CHECKS
from repo_prompts import SYSTEM_PROMPT
from repo_tools import TOOLS, RepoState

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL_NAME = "qwen3:8b"
NUM_CTX = 16384
MAX_STEPS = 20
MAX_REPLY_TOKENS = 1500   # stops runaway generation
STUCK_REPEATS = 3
HERE = Path(__file__).resolve().parent
DEFAULT_REPO = HERE / "target" / "toolz_src"

VALID_TOOLS = list(TOOLS) + list(FINAL_CHECKS)
NAME_TOOLS = ["read_symbol", "find_callers", "find_callees"]


def call_model(messages, json_mode=True, num_ctx=NUM_CTX):
    body = {
        "model": MODEL_NAME,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.2, "num_ctx": num_ctx, "num_predict": MAX_REPLY_TOKENS},
    }
    if json_mode:
        body["format"] = "json"
    response = requests.post(OLLAMA_URL, json=body, timeout=600)
    response.raise_for_status()
    return response.json()["message"]["content"]


def validate_action(raw):
    try:
        action = json.loads(raw)
    except json.JSONDecodeError:
        return None, 'REJECTED: not valid JSON. Reply like {"thought": "...", "tool": "read_symbol", "args": {"name": "..."}}.'
    if not isinstance(action, dict):
        return None, "REJECTED: reply must be a JSON object with keys thought, tool, args."
    tool, args = action.get("tool"), action.get("args", {})
    if tool not in VALID_TOOLS:
        return None, f"REJECTED: unknown tool '{tool}'. Valid tools: {VALID_TOOLS}."
    if not isinstance(args, dict):
        return None, "REJECTED: args must be a JSON object."
    if tool in NAME_TOOLS and not isinstance(args.get("name"), str):
        return None, f'REJECTED: {tool} needs args {{"name": "<symbol>"}}.'
    return action, None


def _show(label, text, limit=500):
    text = str(text)
    print(f"  {label}: {text[:limit]}{' ...[cut]' if len(text) > limit else ''}")


def run_agent(question, repo_dir=DEFAULT_REPO, checks=True, trace_path=None, verbose=True,
              improved=False):
    """improved=True turns on the two v2 fixes found in evaluation: closest-line
    hints for bad patches, and a warning when the same successful action repeats."""
    state = RepoState(repo_dir)
    state.hints = improved
    action_counts = {}
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question}]
    trace, rejected_counts = [], {}
    status, final, final_tool = "max_steps", None, None
    started = time.time()
    if verbose:
        print(f"\nQUESTION: {question}\nchecks: {'on' if checks else 'off'}\n")

    for step in range(1, MAX_STEPS + 1):
        raw = call_model(messages)
        messages.append({"role": "assistant", "content": raw})
        action, error = validate_action(raw)
        record = {"step": step, "raw_reply": raw}
        if action:
            record.update(thought=action.get("thought", ""), tool=action["tool"],
                          args=action.get("args", {}))
        if verbose:
            print(f"--- step {step} ---")
            if action:
                _show("thought", record["thought"])
                _show("call", f"{record['tool']} {json.dumps(record['args'])}")
            else:
                _show("reply", raw)

        accepted = False
        if error:
            observation = error
        elif action["tool"] in FINAL_CHECKS:
            accepted, observation = FINAL_CHECKS[action["tool"]](record["args"], state, checks)
        else:
            observation = TOOLS[action["tool"]](state, record["args"])
            if improved:
                key = f"{action['tool']}:{json.dumps(record['args'], sort_keys=True)}"
                action_counts[key] = action_counts.get(key, 0) + 1
                if action_counts[key] >= 2:
                    observation = (f"NOTE: you already ran this exact action {action_counts[key] - 1} time(s) "
                                   "and the result is the same. Do not repeat it: take a different step "
                                   "(run_tests, apply_patch_and_test) or give your final answer.\n" + observation)
        record["observation"] = observation
        record["rejected"] = observation.startswith("REJECTED")
        trace.append(record)
        if verbose:
            _show("result", observation)

        if accepted:
            status, final, final_tool = "done", record["args"], action["tool"]
            break
        if record["rejected"]:
            key = f"{record.get('tool')}:{json.dumps(record.get('args'), sort_keys=True) if action else raw.strip()}"
            rejected_counts[key] = rejected_counts.get(key, 0) + 1
            if rejected_counts[key] >= STUCK_REPEATS:
                status = "stuck"
                break
        messages.append({"role": "user", "content": "OBSERVATION:\n" + observation})

    result = {
        "question": question, "model": MODEL_NAME, "checks": checks, "improved": improved,
        "status": status, "final_tool": final_tool, "final": final,
        "steps": len(trace), "seconds": round(time.time() - started, 1),
        "tools_used": [r.get("tool") for r in trace],
        "patches": state.patches, "trace": trace,
    }
    if trace_path:
        Path(trace_path).parent.mkdir(parents=True, exist_ok=True)
        Path(trace_path).write_text(json.dumps(result, indent=2))
    if verbose:
        print("\n================ RESULT ================")
        print(f"status: {status}   steps: {len(trace)}   time: {result['seconds']}s")
        print(json.dumps(final, indent=2) if final else "No accepted answer.")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--repo", default=str(DEFAULT_REPO))
    parser.add_argument("--no-checks", action="store_true")
    parser.add_argument("--trace")
    parser.add_argument("--improved", action="store_true", help="turn on the v2 fixes")
    a = parser.parse_args()
    run_agent(a.question, a.repo, checks=not a.no_checks, trace_path=a.trace, improved=a.improved)
