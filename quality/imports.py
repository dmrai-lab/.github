"""The import graph of the package directories, read from their source (nothing is imported or installed).

An import is *module level* when it runs at import time: a statement of the module body, or inside an ``if`` or
``try`` of the body, except under ``if TYPE_CHECKING``. Every other import (inside a function or class body) runs
when it is reached. Cycles are counted among module-level imports; the ``forbidden`` contract reads every import."""
import ast
import os
import sys
from pathlib import Path

STDLIB = frozenset(sys.stdlib_module_names) | {"__future__"}


def modules(root, packages):
    """``{dotted name: path}`` of every non-test module of ``packages`` (directories relative to ``root``)."""
    root = Path(root)
    out = {}
    for pkg in packages:
        base = (root / pkg).parent
        for dp, dn, fn in os.walk(root / pkg):
            dn[:] = sorted(d for d in dn if d not in ("tests", "test", "__pycache__") and not d.startswith("."))
            for f in sorted(fn):
                if not f.endswith(".py") or f.startswith("test_") or f == "conftest.py":
                    continue
                p = Path(dp) / f
                name = ".".join(p.relative_to(base).with_suffix("").parts)
                out[name.removesuffix(".__init__")] = p
    return out


def _module_level(tree):
    """The ids of the import nodes that run at import time."""
    found: set[int] = set()

    def visit(body):
        for n in body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                found.add(id(n))
            elif isinstance(n, ast.If):
                if "TYPE_CHECKING" not in ast.unparse(n.test):
                    visit(n.body)
                visit(n.orelse)
            elif isinstance(n, ast.Try):
                visit(n.body)
                for h in n.handlers:
                    visit(h.body)
                visit(n.orelse)
                visit(n.finalbody)
            elif isinstance(n, (ast.With,)):
                visit(n.body)
    visit(tree.body)
    return found


def _targets(name, is_pkg, node):
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if node.level == 0:
        base = node.module
    else:
        parts = name.split(".") if is_pkg else name.split(".")[:-1]
        parts = parts[: len(parts) - (node.level - 1)]
        base = ".".join(parts + ([node.module] if node.module else []))
    return [base] + [f"{base}.{a.name}" for a in node.names if a.name != "*"]


def _type_checking_nodes(tree):
    found: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.If) and "TYPE_CHECKING" in ast.unparse(n.test):
            for c in n.body:
                found.update(id(x) for x in ast.walk(c))
    return found


def graph(root, packages):
    """``(mods, imports)``: the module names, and per module the list of ``(target, module_level)`` it imports, with
    each target resolved to the longest module of the package it names, or kept as written when it is outside."""
    mods = modules(root, packages)
    imports: dict[str, list[tuple[str, bool]]] = {}
    for name, path in mods.items():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            imports[name] = []
            continue
        top = _module_level(tree)
        hidden = _type_checking_nodes(tree)
        out = []
        for n in ast.walk(tree):
            if not isinstance(n, (ast.Import, ast.ImportFrom)) or id(n) in hidden:
                continue
            for t in _targets(name, path.name == "__init__.py", n):
                parts = t.split(".")
                hit = next((".".join(parts[:i]) for i in range(len(parts), 0, -1) if ".".join(parts[:i]) in mods), None)
                out.append((hit if hit is not None else t, id(n) in top))
        imports[name] = out
    return mods, imports


def cycles(mods, imports):
    """The module-level import cycles: each strongly connected component of more than one module, sorted."""
    g = {m: sorted({t for t, top in imports[m] if top and t in mods and t != m}) for m in mods}
    index, low, stack, on, out = {}, {}, [], set(), []
    counter = [0]

    def visit(v):
        work = [(v, iter(g[v]))]
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        while work:
            node, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter[0]
                    counter[0] += 1
                    stack.append(nxt)
                    on.add(nxt)
                    work.append((nxt, iter(g[nxt])))
                elif nxt in on:
                    low[node] = min(low[node], index[nxt])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1:
                    out.append(sorted(comp))
    for m in sorted(g):
        if m not in index:
            visit(m)
    return sorted(out)


def _under(name, prefix):
    return name == prefix or name.startswith(prefix + ".")


def contract_violations(contract, mods, imports):
    """The sorted ``"module -> target"`` lines that break one contract."""
    kind, out = contract["kind"], set[str]()
    skip = contract.get("except", [])
    inside = lambda m, src: _under(m, src) and not any(_under(m, s) for s in skip)
    if kind == "forbidden":
        src, banned = contract["from"], contract["to"]
        for m, targets in imports.items():
            if inside(m, src):
                out.update(f"{m} -> {t}" for t, _ in targets if any(_under(t, b) for b in banned))
    elif kind == "third-party":
        src, allowed = contract["from"], contract.get("allowed", [])
        own = {m.split(".")[0] for m in mods}
        for m, targets in imports.items():
            if inside(m, src):
                for t, top in targets:
                    head = t.split(".")[0]
                    if top and head not in STDLIB and head not in own and head not in allowed:
                        out.add(f"{m} -> {t}")
    elif kind == "layers":
        layers = contract["layers"]
        rank = lambda name: next((i for i, layer in enumerate(layers) if _under(name, layer)), None)
        for m, targets in imports.items():
            rm = rank(m)
            if rm is None:
                continue
            for t, top in targets:
                rt = rank(t)
                if top and rt is not None and rt < rm:
                    out.add(f"{m} -> {t}")
    return sorted(out)


def measure(root, packages, contracts):
    mods, imports = graph(root, packages)
    return {"modules": len(mods), "cycles": cycles(mods, imports),
            "contracts": {c["name"]: contract_violations(c, mods, imports) for c in contracts}}
