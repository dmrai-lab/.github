"""Duplicated code in the package directories: lines that belong to a run of ``WINDOW`` consecutive statement lines
which occurs more than once. Blank lines, comments, docstrings and import lines are left out before the runs are
compared, and leading whitespace is ignored. Test modules are not read. Reported, never a gate."""
import ast
import hashlib
from collections import defaultdict

from .imports import modules

WINDOW = 8


def _lines(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    skip: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                skip.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            skip.update(range(n.lineno, (n.end_lineno or n.lineno) + 1))
    out = []
    for i, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if s and not s.startswith("#") and i not in skip:
            out.append(s)
    return out


def measure(root, packages):
    files = {str(p): _lines(p.read_text(encoding="utf-8")) for p in modules(root, packages).values()}
    seen: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for f, lines in files.items():
        for i in range(len(lines) - WINDOW + 1):
            h = hashlib.sha1("\n".join(lines[i:i + WINDOW]).encode()).hexdigest()
            seen[h].append((f, i))
    dup: dict[str, set[int]] = defaultdict(set)
    groups = 0
    for places in seen.values():
        if len(places) > 1:
            groups += 1
            for f, i in places:
                dup[f].update(range(i, i + WINDOW))
    total = sum(len(v) for v in files.values())
    lines = sum(len(v) for v in dup.values())
    return {"lines": lines, "of": total, "windows": groups}
