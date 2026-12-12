"""Weakened test assertions: a pull request may not make a test pass by inverting, dropping or skipping what it checks.

The test files (``tests/**``, ``test_*.py``, ``*_test.py``) the pull request changes are read at the merge base and
in the tree, and each function is matched with the function of the same qualified name on the other side (the AST of
both sides). Within a function the *checks* are compared: ``assert`` statements (their condition; the message does
not count), unittest ``self.assert*`` calls, and ``pytest.raises`` / ``pytest.fail`` (with ``self.assertRaises*``,
``self.fail``). Flagged, per function:

- ``flip``: a check whose polarity is inverted, the rest unchanged: ``not in`` / ``in``, ``is not`` / ``is``,
  ``!=`` / ``==``, ``<`` / ``>=``, ``>`` / ``<=``, ``assert not X`` / ``assert X``, ``== True`` / ``== False``,
  ``assertNotEqual`` / ``assertEqual`` and the other unittest pairs;
- ``removed``: a check of the base with no replacement in the same function (an ``assert`` is replaced by another
  added ``assert``; a ``raises`` or ``fail`` by another of those two; an always-true ``assert True`` replaces nothing);
- ``deleted``: a test function (``test*``) of the base that is absent from the tree (a rename that keeps the body
  is no deletion);
- ``skipped``: a ``skip``, ``skipif``, ``xfail`` or ``importorskip`` mark or call new in a function, a class or the
  module.

An added or stricter check is never flagged: only what the base checks and the tree does not. A file that
does not parse on either side is compared as text, line by line (a reported note says which); a check that spans
lines is then seen by its first line.

Each finding prints its accept key ``<path>::<scope>:<hash>``; the hash covers the kind and the text of the checks
involved (not their line numbers), so an entry survives the lines moving and lapses when they change. A finding is
accepted by an ``[accept] assertions`` entry of ``.quality.toml``, the key followed by the reason
(:func:`quality.config.accepted_assertions`).
"""
import ast
import copy
import hashlib
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

# --- which files --------------------------------------------------------------------------------------------------


def is_test_file(path):
    """``tests/**``, ``test_*.py`` and ``*_test.py``: the Python files whose assertions are held."""
    p = PurePosixPath(path)
    return p.suffix == ".py" and ("tests" in p.parts[:-1] or p.name.startswith("test_") or p.name.endswith("_test.py"))


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def changed_test_files(root, base):
    """``[(base path or None, head path or None)]`` of the test files that differ between ``base`` and the working
    tree, renames paired. A file new in the tree is left out: it can only add checks."""
    out = []
    fields = _git(root, "diff", "--name-status", "-z", "-M", base).split("\0")
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i]
        if status[0] in "RC":
            old, new = fields[i + 1], fields[i + 2]
            i += 3
        else:
            old = new = fields[i + 1]
            i += 2
        if status[0] == "A":
            continue
        if status[0] == "D":
            new = None
        if status[0] == "C":                         # a copy leaves its source as it is: the copy is new
            continue
        if is_test_file(old) or (new and is_test_file(new)):
            out.append((old, new))
    return out


# --- checks and their polarity ------------------------------------------------------------------------------------

_NEGATED_OP = {ast.NotIn: ast.In, ast.IsNot: ast.Is, ast.NotEq: ast.Eq, ast.GtE: ast.Lt, ast.LtE: ast.Gt}
_UNITTEST_NEGATED = {"assertNotEqual": "assertEqual", "assertFalse": "assertTrue", "assertNotIn": "assertIn",
                     "assertIsNot": "assertIs", "assertIsNotNone": "assertIsNone", "assertNotIsInstance":
                     "assertIsInstance", "assertNotRegex": "assertRegex", "assertNotAlmostEqual": "assertAlmostEqual",
                     "assertCountNotEqual": "assertCountEqual"}
_UNITTEST_RAISES = ("assertRaises", "assertRaisesRegex", "assertWarns", "assertWarnsRegex")
_SKIP_NAMES = ("mark.skip", "mark.skipif", "mark.xfail", "pytest.skip", "pytest.xfail", "pytest.importorskip",
               "unittest.skip", "unittest.skipIf", "unittest.skipUnless", "unittest.expectedFailure")


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _is_skip(node):
    name = _dotted(node)
    return any(name == s or name.endswith("." + s) for s in _SKIP_NAMES)


class _Neutral(ast.NodeTransformer):
    """Removes polarity from an expression: ``not`` is dropped, a negated comparison operator becomes its positive
    one, ``False`` compared with ``==``/``is`` becomes ``True``, a negated unittest method its positive one. Each
    removal toggles a parity of the node it applied to (``neg``, by node id; per operator ``opneg`` of a comparison):
    a node that nothing negated has parity 0."""

    def __init__(self):
        self.neg = defaultdict(int)
        self.opneg = {}

    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.Not):
            inner = self.visit(node.operand)
            self.neg[id(inner)] ^= 1
            return inner
        return self.generic_visit(node)

    def visit_Compare(self, node):
        self.generic_visit(node)
        ops, opneg = [], []
        for i, op in enumerate(node.ops):
            neg = 0
            if type(op) in _NEGATED_OP:
                op, neg = _NEGATED_OP[type(op)](), 1
            comp = node.comparators[i]
            if isinstance(op, (ast.Eq, ast.Is)) and isinstance(comp, ast.Constant) and comp.value is False:
                node.comparators[i], neg = ast.Constant(True), neg ^ 1
            ops.append(op)
            opneg.append(neg)
        node.ops = ops
        self.opneg[id(node)] = opneg
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Attribute) and node.func.attr in _UNITTEST_NEGATED:
            node.func.attr = _UNITTEST_NEGATED[node.func.attr]
            self.neg[id(node)] ^= 1
        return node


def _polarity(neutral, parities):
    """The parity vector of an expression neutralised by ``parities`` (a :class:`_Neutral`), in a fixed walk order.
    A ``not`` around a one-operator comparison folds into the operator, so ``not (a in b)`` and ``a not in b`` have
    the same polarity."""
    out = []
    for n in ast.walk(neutral):
        neg, opneg = parities.neg[id(n)], list(parities.opneg.get(id(n), ()))
        if len(opneg) == 1:
            neg, opneg = 0, [opneg[0] ^ neg]
        out.append((neg, tuple(opneg)))
    return tuple(out)


@dataclass
class Check:
    family: str        # "assert" or "raises" (raises, fail): a removed check is replaced only by one of its family
    exact: str         # the comparison identity: the AST of the checked expression
    neutral: str       # the same without polarity: equal neutral and different exact is a flip
    polarity: tuple
    line: int
    text: str          # what is printed and hashed (normalised source)
    trivial: bool = False   # always true: replaces nothing


def _check(family, expr, line, text):
    parities = _Neutral()
    neutral = parities.visit(copy.deepcopy(expr))
    trivial = isinstance(expr, ast.Constant) and bool(expr.value)
    return Check(family, ast.dump(expr), ast.dump(neutral), _polarity(neutral, parities), line, text, trivial)


@dataclass
class Scope:
    name: str
    is_test: bool
    checks: list
    skips: list        # [(line, text)] of the skip / xfail marks and calls
    body: str = ""     # the AST of the body, to recognise a renamed test
    line: int = 0      # where the scope starts


def _own_nodes(node):
    """The nodes of ``node`` that are not inside a nested function or class (those are scopes of their own; their
    decorators belong to them)."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield n
        stack.extend(ast.iter_child_nodes(n))


def _collect(node, name, is_test):
    checks, skips, seen = [], [], set()
    for n in _own_nodes(node):
        if isinstance(n, ast.Assert):
            checks.append(_check("assert", n.test, n.lineno, "assert " + ast.unparse(n.test)))
        elif isinstance(n, ast.Call):
            dotted = _dotted(n.func)
            last = dotted.rsplit(".", 1)[-1]
            if _is_skip(n.func):
                seen.add(id(n.func))
                skips.append((n.lineno, ast.unparse(n)))
            elif dotted in ("pytest.raises", "raises", "pytest.fail", "self.fail") or (
                    dotted.startswith("self.") and last in _UNITTEST_RAISES):
                checks.append(_check("raises", n, n.lineno, ast.unparse(n)))
            elif dotted.startswith("self.assert"):
                checks.append(_check("assert", n, n.lineno, ast.unparse(n)))
        elif isinstance(n, (ast.Attribute, ast.Name)) and id(n) not in seen and _is_skip(n):
            skips.append((n.lineno, ast.unparse(n)))
    checks.sort(key=lambda c: c.line)
    skips.sort()
    body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
    line = 0 if isinstance(node, ast.Module) else node.lineno       # the module scope starts before its first line
    return Scope(name, is_test, checks, skips, body, line)


def _scopes_ast(tree):
    """``{qualified name: Scope}``: the module (``<module>``), each class and each function, nested ones dotted."""
    out = {"<module>": _collect(tree, "<module>", False)}

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                scope = _collect(child, name, not isinstance(child, ast.ClassDef) and child.name.startswith("test"))
                if name in out:                       # a redefinition: both bodies' checks count
                    out[name].checks += scope.checks
                    out[name].skips += scope.skips
                else:
                    out[name] = scope
                walk(child, name + ".")
            else:
                walk(child, prefix)

    walk(tree, "")
    return out


# --- the text fallback, for a file that does not parse ------------------------------------------------------------

_DEF = re.compile(r"^(\s*)(?:async\s+)?(def|class)\s+(\w+)")
_TEXT_RAISES = re.compile(r"\b(pytest\.raises|pytest\.fail|self\.fail|self\.assertRaises\w*|self\.assertWarns\w*)\(")
_TEXT_SKIP = re.compile(r"(\bmark\.(skip|skipif|xfail)\b|\bpytest\.(skip|xfail|importorskip)\(|\bunittest\.(skip\w*|expectedFailure)\b)")
_TEXT_NEUTRAL = ((re.compile(r"\bnot\s+in\b"), " in "), (re.compile(r"\bis\s+not\b"), " is "), (re.compile(r"!="), "=="),
                 (re.compile(r"^assert\s+not\b\s*"), "assert "), (re.compile(r"\bassertNot"), "assert"),
                 (re.compile(r"\bassertIsNot"), "assertIs"), (re.compile(r"\bassertFalse\b"), "assertTrue"))


def _text_check(family, text, line):
    neutral, flips = text, 0
    for pattern, repl in _TEXT_NEUTRAL:
        neutral, n = pattern.subn(repl, neutral)
        flips += n
    neutral = " ".join(neutral.split())
    trivial = text in ("assert True", "assert 1")
    return Check(family, text, neutral, (flips % 2,), line, text, trivial)


def _scopes_text(source):
    """The same scopes as :func:`_scopes_ast`, found by indentation: a line belongs to the innermost ``def`` or
    ``class`` above it that is less indented; a decorator's mark belongs to the ``def`` or ``class`` below it."""
    out = {"<module>": Scope("<module>", False, [], [], line=0)}
    stack: list = []                                   # [(indent, qualified name)]
    decorated: list = []                               # skip marks of decorators waiting for their def
    for lineno, raw in enumerate(source.splitlines(), 1):
        text = " ".join(raw.split())
        if not text or text.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if not text.startswith((")", "]", "}")):      # a closing bracket continues the line above it
            while stack and indent <= stack[-1][0]:
                stack.pop()
        m = _DEF.match(raw)
        if m:
            name = f"{stack[-1][1]}.{m.group(3)}" if stack else m.group(3)
            stack.append((indent, name))
            scope = out.setdefault(name, Scope(name, m.group(2) == "def" and m.group(3).startswith("test"), [], [],
                                               line=lineno))
            scope.skips += decorated
            decorated = []
            continue
        scope = out[stack[-1][1]] if stack else out["<module>"]
        if _TEXT_SKIP.search(text):
            (decorated if text.startswith("@") else scope.skips).append((lineno, text))
        if text.startswith(("assert ", "assert(")):
            scope.checks.append(_text_check("assert", text, lineno))
        elif _TEXT_RAISES.search(text):
            scope.checks.append(_text_check("raises", text, lineno))
        elif text.startswith("self.assert"):
            scope.checks.append(_text_check("assert", text, lineno))
    out["<module>"].skips += decorated                # a mark with no def below it is still new
    return out


# --- the comparison -----------------------------------------------------------------------------------------------


@dataclass
class Finding:
    path: str
    line: int          # in the tree for a flip or a skip, in the base for a removal or a deletion
    scope: str
    kind: str          # flip, removed, deleted, skipped
    detail: str
    texts: tuple       # what the key hashes besides path, scope and kind

    @property
    def key(self):
        h = hashlib.sha1("\0".join((self.kind, *self.texts)).encode()).hexdigest()[:10]
        return f"{self.path}::{self.scope}:{h}"

    def __str__(self):
        side = "base " if self.kind in ("removed", "deleted") else ""
        return f"{self.path}:{side}{self.line}: {self.scope}: {self.detail}  [accept: {self.key}]"


def _compare_scope(path, name, before, after):
    """The findings of one scope present on both sides."""
    out = []
    removed = list(before.checks)
    added = [c for c in after.checks if not c.trivial]
    for c in after.checks:                            # an unchanged check pairs with itself
        i = next((i for i, b in enumerate(removed) if b.exact == c.exact), None)
        if i is not None:
            del removed[i]
            added = [a for a in added if a is not c]
    left = []
    for b in removed:                                 # a flip: same check without polarity, another polarity
        partner = next((c for c in added if c.neutral == b.neutral and c.polarity != b.polarity), None)
        if partner is None:
            left.append(b)
            continue
        added = [a for a in added if a is not partner]
        out.append(Finding(path, partner.line, name, "flip", f"polarity flipped: `{b.text}` -> `{partner.text}`",
                           (b.text, partner.text)))
    for b in left:                                    # a removal: replaced by any added check of its family
        partner = next((c for c in added if c.family == b.family), None)
        if partner is not None:
            added = [a for a in added if a is not partner]
            continue
        out.append(Finding(path, b.line, name, "removed", f"check removed with no replacement: `{b.text}`", (b.text,)))
    had = [t for _, t in before.skips]
    for line, text in after.skips:
        if text in had:
            had.remove(text)
        else:
            out.append(Finding(path, line, name, "skipped", f"newly skipped or expected to fail: `{text}`", (text,)))
    return out


def compare_file(path, base_src, head_src):
    """``(findings, note)`` for one test file; ``note`` says when the file was compared as text, and why."""
    note = ""
    base_ok, head_ok = _parses(base_src), _parses(head_src)
    if base_ok and head_ok:
        before, after = _scopes_ast(ast.parse(base_src)), _scopes_ast(ast.parse(head_src))
    else:
        sides = " and ".join(s for s, ok in (("base", base_ok), ("tree", head_ok)) if not ok)
        note = f"{path}: the {sides} does not parse: compared as text, line by line"
        before, after = _scopes_text(base_src), _scopes_text(head_src)
    out = []
    renamed_to = set()
    for name, b in before.items():
        if name in after:
            out += _compare_scope(path, name, b, after[name])
        elif b.is_test:
            twin = next((n for n, a in after.items() if n not in before and n not in renamed_to and a.is_test
                         and b.body and a.body == b.body), None)
            if twin:                                  # renamed, body unchanged
                renamed_to.add(twin)
                continue
            out.append(Finding(path, b.line, name, "deleted", "test function deleted", (name,)))
    return out, note


def _parses(src):
    try:
        ast.parse(src)
        return True
    except SyntaxError:
        return False


def check(root, base, accept):
    """``(flagged, accepted, notes)`` of the working tree at ``root`` against the commit ``base``. ``accept`` maps an
    accept key to its reason; ``accepted`` lists ``(finding, reason)``."""
    flagged, accepted, notes = [], [], []
    for old, new in changed_test_files(root, base):
        base_src = _git(root, "show", f"{base}:{old}")
        if new is None:
            head_src, path = "", old
        else:
            with open(f"{root}/{new}", encoding="utf-8", errors="replace") as f:
                head_src = f.read()
            path = new
        findings, note = compare_file(path, base_src, head_src)
        if note:
            notes.append(note)
        for f in findings:
            if f.key in accept:
                accepted.append((f, accept[f.key]))
            else:
                flagged.append(f)
    return flagged, accepted, notes
