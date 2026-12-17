"""Baseline: ask the same model directly, with no tools and no checks.

This is what "paste the code into a chatbot" looks like: the model gets the
user's question plus the whole source file that defines the function the user
mentioned (with line numbers), and answers once in JSON.
"""

import json
import time
from pathlib import Path

from repo_agent import MODEL_NAME, call_model

DIRECT_CTX = 32768

BUG_PROMPT = """You are a debugging assistant for the Python library toolz.
Bug report from a user: {report}

Here is the file {file} (each line starts with its line number):
{code}

Find the bug, explain it, and propose a fix. Reply with ONE JSON object:
{{"symbol": "<function or Class.method that contains the bug>",
  "summary": "<plain English: what goes wrong and why>",
  "bug_location": "<file>:<line>",
  "fix": {{"file": "<file>", "old": "<exact code to replace>", "new": "<replacement>"}},
  "related": ["<other functions involved>"]}}"""

QA_PROMPT = """You are a code explainer for the Python library toolz.
Question: {question}

Here is the file {file} (each line starts with its line number):
{code}

Reply with ONE JSON object:
{{"symbol": "<the symbol asked about>",
  "summary": "<plain English: what it does and how>",
  "citations": ["<file>:<line>", "... 1-5 key lines"],
  "related": ["<symbols it depends on or that use it>"]}}"""


def numbered(repo_dir, rel):
    lines = (Path(repo_dir) / rel).read_text().splitlines()
    return "\n".join(f"{n}| {line}" for n, line in enumerate(lines, start=1))


def ask(prompt, trace_path=None, extra=None):
    started = time.time()
    raw = call_model([{"role": "user", "content": prompt}], json_mode=True, num_ctx=DIRECT_CTX)
    try:
        final = json.loads(raw)
        status = "done" if isinstance(final, dict) else "bad_json"
    except json.JSONDecodeError:
        final, status = None, "bad_json"
    result = {"model": MODEL_NAME, "setup": "direct", "status": status, "final": final,
              "raw_reply": raw, "seconds": round(time.time() - started, 1),
              "steps": 1, **(extra or {})}
    if trace_path:
        Path(trace_path).parent.mkdir(parents=True, exist_ok=True)
        Path(trace_path).write_text(json.dumps(result, indent=2))
    return result


def direct_bug(bug, repo_dir, trace_path=None):
    prompt = BUG_PROMPT.format(report=bug["report"], file=bug["called_file"],
                               code=numbered(repo_dir, bug["called_file"]))
    return ask(prompt, trace_path, {"question": bug["report"], "pasted_file": bug["called_file"]})


def direct_qa(item, repo_dir, file, trace_path=None):
    prompt = QA_PROMPT.format(question=item["question"], file=file, code=numbered(repo_dir, file))
    return ask(prompt, trace_path, {"question": item["question"], "pasted_file": file})
