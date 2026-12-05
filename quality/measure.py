"""One measurement of a source tree: ruff findings per file and rule, mypy errors per file, the import graph,
duplicated lines and bare numbers in comparisons. Every tool runs from its pinned version; a missing tool is an
error that names the install line, never a silent zero."""
import json
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from . import GATE_RULES, MAGIC_RULE, TEST_ONLY_EXEMPT, TOOLS, dups, imports

ALWAYS_EXCLUDE = (".quality-src", ".guards-src", ".git", ".venv", "venv", "build", "dist", "node_modules")
_MYPY_LINE = re.compile(r"^(?P<file>[^:\n]+\.pyi?):\d+(?::\d+)?: error: ")


class ToolMissing(RuntimeError):
    pass


def _tool(name):
    """The command that runs ``name``: its executable on PATH, else ``python -m name``."""
    exe = shutil.which(name)
    if exe:
        return [exe]
    probe = subprocess.run([sys.executable, "-m", name, "--version"], capture_output=True, text=True)
    if probe.returncode == 0:
        return [sys.executable, "-m", name]
    raise ToolMissing(f"{name} is not installed: pip install {name}=={TOOLS[name]}")


def version(name):
    out = subprocess.run(_tool(name) + ["--version"], capture_output=True, text=True).stdout
    m = re.search(r"\d+\.\d+(?:\.\d+)?", out)
    return m.group(0) if m else out.strip()


def is_test(path):
    p = PurePosixPath(path)
    return any(part in ("tests", "test") for part in p.parts[:-1]) or p.name.startswith("test_") or p.name == "conftest.py"


def ruff(root, exclude=()):
    """``(gate, magic)``: ``{file: {rule: count}}`` of the gate rules, and ``{file: count}`` of bare numbers in
    comparisons in non-test files. Paths are relative to ``root``, with forward slashes."""
    root = Path(root).resolve()
    cmd = _tool("ruff") + ["check", "--isolated", "--exit-zero", "--no-cache", "--output-format", "json",
                           "--target-version", "py310", "--select", ",".join(GATE_RULES + (MAGIC_RULE,)),
                           "--extend-exclude", ",".join(ALWAYS_EXCLUDE + tuple(exclude)), "."]
    r = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ruff failed ({r.returncode}): {r.stderr.strip()[:500]}")
    gate: dict[str, Counter[str]] = defaultdict(Counter)
    magic: Counter[str] = Counter()
    for item in json.loads(r.stdout):
        code = item.get("code")
        if not code:                                   # a syntax error carries no code
            code = "E999"
        f = Path(item["filename"]).resolve().relative_to(root).as_posix()
        if code == MAGIC_RULE:
            if not is_test(f):
                magic[f] += 1
        elif not (is_test(f) and code in TEST_ONLY_EXEMPT):
            gate[f][code] += 1
    return {f: dict(c) for f, c in sorted(gate.items())}, dict(sorted(magic.items()))


def mypy(root, packages):
    """``{file: error count}`` of ``mypy --check-untyped-defs`` on the package directories (third-party imports are
    not followed: nothing of the repository's dependencies needs to be installed)."""
    root = Path(root).resolve()
    if not packages:
        return {}
    cmd = _tool("mypy") + ["--ignore-missing-imports", "--follow-imports=silent", "--check-untyped-defs",
                           "--no-incremental", "--cache-dir", str(Path("/dev/null")), "--explicit-package-bases",
                           "--no-error-summary", "--no-pretty", "--show-absolute-path", *packages]
    r = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    if r.returncode not in (0, 1):
        raise RuntimeError(f"mypy failed ({r.returncode}): {(r.stderr or r.stdout).strip()[:500]}")
    out: Counter[str] = Counter()
    for line in r.stdout.splitlines():
        m = _MYPY_LINE.match(line)
        if m:
            p = Path(m.group("file"))
            p = p.resolve().relative_to(root) if p.is_absolute() else p
            out[p.as_posix()] += 1
    return dict(sorted(out.items()))


def measure(root, cfg):
    """The measurement of the tree at ``root`` under the configuration ``cfg`` (:func:`quality.config.load`)."""
    gate, magic = ruff(root, cfg.get("exclude", ()))
    packages = [p for p in cfg["package"] if (Path(root) / p).is_dir()]      # a package new in the head is absent in the base
    return {
        "ruff": gate,
        "magic": magic,
        "mypy": mypy(root, packages),
        "imports": imports.measure(root, packages, cfg.get("contract", [])),
        "duplicates": dups.measure(root, packages),
        "files": sorted(p.relative_to(Path(root)).as_posix() for p in Path(root).rglob("*.py")
                        if not any(part in ALWAYS_EXCLUDE for part in p.relative_to(Path(root)).parts)),
    }


def totals(m):
    """The headline numbers of one measurement."""
    contracts = m["imports"]["contracts"]
    return {"gate": sum(sum(c.values()) for c in m["ruff"].values()),
            "mypy": sum(m["mypy"].values()),
            "cycles": len(m["imports"]["cycles"]),
            "contracts_kept": sum(1 for v in contracts.values() if not v),
            "contracts": len(contracts),
            "duplicates": m["duplicates"]["lines"],
            "magic": sum(m["magic"].values())}
