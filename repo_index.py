"""A small static index of a Python repository, built with `ast`.

It records every top-level function, class, and method as a symbol with its
file and line range, plus a call graph between those symbols. The agent's
tools read from this index, and the checks use the call graph to decide
whether "related code" claims are really connected.
"""

import ast
from pathlib import Path

PACKAGE = "toolz"                       # the package inside the target repo
SKIP_DIRS = {"tests", "curried", "sandbox"}


def source_files(repo_dir):
    """Non-test Python files of the package, as paths relative to repo_dir."""
    root = Path(repo_dir)
    files = []
    for path in sorted((root / PACKAGE).rglob("*.py")):
        rel = path.relative_to(root)
        if SKIP_DIRS & set(rel.parts):
            continue
        files.append(rel.as_posix())
    return files


def is_test_file(rel_path):
    parts = Path(rel_path).parts
    return "tests" in parts or Path(rel_path).name.startswith("test_")


class Symbol:
    def __init__(self, name, kind, file, start, end, node, cls=None):
        self.name = name        # "frequencies" or "Compose.__call__"
        self.kind = kind        # "function" / "class" / "method"
        self.file = file        # "toolz/itertoolz.py"
        self.start = start
        self.end = end
        self.node = node
        self.cls = cls          # class name for methods

    def location(self):
        return f"{self.file}:{self.start}-{self.end}"


class RepoIndex:
    def __init__(self, repo_dir):
        self.repo_dir = Path(repo_dir)
        self.symbols = {}       # name -> Symbol
        self.lines = {}         # file -> list of source lines
        self.callees = {}       # name -> set of names it calls / contains
        self.callers = {}       # name -> set of names that call / contain it
        self._build()

    # ---------- building ----------
    def _build(self):
        for rel in source_files(self.repo_dir):
            text = (self.repo_dir / rel).read_text()
            self.lines[rel] = text.splitlines()
            tree = ast.parse(text)
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self._add(node.name, "function", rel, node)
                elif isinstance(node, ast.ClassDef):
                    self._add(node.name, "class", rel, node)
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            self._add(f"{node.name}.{item.name}", "method", rel, item, cls=node.name)
        for name in self.symbols:
            self.callees.setdefault(name, set())
            self.callers.setdefault(name, set())
        for symbol in list(self.symbols.values()):
            for target in self._calls_of(symbol):
                self.callees[symbol.name].add(target)
                self.callers[target].add(symbol.name)

    def _add(self, name, kind, rel, node, cls=None):
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        # If the same name is defined twice (e.g. inside try/except), keep the first.
        if name not in self.symbols:
            self.symbols[name] = Symbol(name, kind, rel, start, node.end_lineno, node, cls)

    def _resolve(self, name, from_file):
        """Map a called name to a symbol: same file first, then a unique match anywhere."""
        same_file = [s for s in self.symbols.values()
                     if s.kind != "method" and s.name == name and s.file == from_file]
        if same_file:
            return same_file[0].name
        if name in self.symbols and self.symbols[name].kind != "method":
            return name
        return None

    def _calls_of(self, symbol):
        targets = set()
        if symbol.kind == "class":
            # A class "contains" its methods: calling the class runs __init__,
            # calling an instance runs __call__, so link them.
            targets |= {n for n, s in self.symbols.items() if s.cls == symbol.name}
            return targets
        for node in ast.walk(symbol.node):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name):
                target = self._resolve(func.id, symbol.file)
                if target and target != symbol.name:
                    targets.add(target)
            elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                  and func.value.id in ("self", "cls") and symbol.cls):
                method = f"{symbol.cls}.{func.attr}"
                if method in self.symbols and method != symbol.name:
                    targets.add(method)
        return targets

    # ---------- queries ----------
    def symbol_lines(self, name):
        """[(line_number, text)] for a symbol."""
        s = self.symbols[name]
        return [(n, self.lines[s.file][n - 1]) for n in range(s.start, s.end + 1)]

    def symbol_at(self, rel, line):
        """Smallest symbol in `rel` whose range contains `line` (methods beat classes)."""
        best = None
        for s in self.symbols.values():
            if s.file == rel and s.start <= line <= s.end:
                if best is None or (s.end - s.start) < (best.end - best.start):
                    best = s
        return best.name if best else None

    def neighbours(self, name, hops=2):
        """Symbols within `hops` call-graph steps of `name`, in either direction."""
        seen = {name}
        frontier = {name}
        for _ in range(hops):
            nxt = set()
            for n in frontier:
                nxt |= self.callees.get(n, set()) | self.callers.get(n, set())
            frontier = nxt - seen
            seen |= nxt
        return seen - {name}
