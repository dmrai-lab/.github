"""The quality floor on small git repositories built in a temporary directory: a base commit, then a head commit with
one planted change, measured by ``python -m quality pr`` against the base. Each worse case fails from the first day
of enforcement and only reports (exit 0, ``would fail``) before it. ruff and mypy must be installed at their pinned
versions (``python -m quality tools``): the tests measure with the real tools, as the workflow does."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BEFORE, AFTER = "2026-12-11", "2026-12-12"

CONFIG = """package = ["pkg"]
coverage_floor = 70

[[contract]]
name = "pkg never imports forbiddenlib"
kind = "forbidden"
from = "pkg"
to = ["forbiddenlib"]

[[contract]]
name = "stdlib only"
kind = "third-party"
from = "pkg"
allowed = []

[[contract]]
name = "layers"
kind = "layers"
layers = ["pkg.top", "pkg.low"]
"""

BASE = {
    ".quality.toml": CONFIG,
    "pkg/__init__.py": "",
    "pkg/low.py": "def double(x):\n    return 2 * x\n",
    "pkg/top.py": "from pkg.low import double\n\n\ndef quad(x):\n    return double(double(x))\n",
    "pkg/other.py": "def spare():\n    unused = 1\n    return 0\n",           # one F841 in the base
    "tests/test_low.py": "from pkg.low import double\n\n\ndef test_double():\n    assert double(2) != 5\n",
}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          capture_output=True, text=True, check=True).stdout


def write(repo, files):
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    write(r, BASE)
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    git(r, "checkout", "-q", "-b", "head")
    return r


# The quality commands read the CI's GITHUB_* variables (the repository's name, the event): the tests run them sealed
# from the environment they happen to run in, so a run on a hosted runner measures exactly what a local run does.
SEALED = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}


def plant(repo, files, remove=()):
    write(repo, files)
    for name in remove:
        (repo / name).unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "plant")


def run(repo, today, *extra):
    out = repo.parent / "quality.json"
    r = subprocess.run([sys.executable, "-m", "quality", "pr", str(repo), "--base", "main", "--out", str(out),
                        "--today", today, "--summary", "", *extra], cwd=ROOT, capture_output=True, text=True, env=SEALED)
    assert r.returncode in (0, 1), r.stderr
    return r.returncode, r.stdout, json.loads(out.read_text())


def both(repo):
    """The run before and on the first day of enforcement."""
    return run(repo, BEFORE), run(repo, AFTER)


def assert_fails(repo, needle):
    (code0, out0, _), (code1, out1, rec) = both(repo)
    assert code1 == 1 and f"FAIL: {needle}" in out1, out1
    assert code0 == 0 and f"would fail: {needle}" in out0 and "report only until 2026-12-12" in out0, out0
    assert rec["enforced"] and rec["summary"].endswith(rec["summary"].split("; ")[-1])


def test_no_change_passes(repo):
    plant(repo, {"README.md": "x\n"})
    code, out, rec = run(repo, AFTER)
    assert code == 0 and "FAIL" not in out and "would fail" not in out
    assert rec["totals"]["base"] == rec["totals"]["head"]
    assert rec["summary"].endswith("; ok")


def test_a_new_ruff_finding_in_a_touched_file_fails(repo):
    plant(repo, {"pkg/low.py": "def double(x):\n    y = 3\n    return 2 * x\n"})
    assert_fails(repo, "ruff: pkg/low.py: F841 0 -> 1")


def test_a_fix_elsewhere_buys_no_room(repo):
    plant(repo, {"pkg/other.py": "def spare():\n    return 0\n",                       # the base's F841 fixed
                 "pkg/low.py": "def double(x):\n    y = 3\n    return 2 * x\n"})        # and one added elsewhere
    (_, _, _), (code, out, rec) = both(repo)
    assert rec["totals"]["base"]["gate"] == rec["totals"]["head"]["gate"] == 1          # the totals are equal
    assert code == 1 and "FAIL: ruff: pkg/low.py: F841 0 -> 1" in out


def test_a_fix_alone_passes(repo):
    plant(repo, {"pkg/other.py": "def spare():\n    return 0\n"})
    code, out, rec = run(repo, AFTER)
    assert code == 0 and rec["totals"]["head"]["gate"] == 0


def test_a_renamed_file_keeps_its_base_count(repo):
    plant(repo, {"pkg/spare.py": BASE["pkg/other.py"]}, remove=["pkg/other.py"])
    code, out, _ = run(repo, AFTER)
    assert code == 0, out


def test_a_finding_in_a_new_file_fails(repo):
    plant(repo, {"pkg/new.py": "def f():\n    z = 1\n    return 0\n"})
    assert_fails(repo, "ruff: pkg/new.py: F841 0 -> 1")


def test_a_new_import_cycle_fails(repo):
    plant(repo, {"pkg/low.py": "import pkg.top\n\n\ndef double(x):\n    return 2 * x if pkg.top else x\n"})
    assert_fails(repo, "imports: new module-level cycle: pkg.low <-> pkg.top")


def test_an_accepted_cycle_passes(repo):
    no_layers = CONFIG.split('[[contract]]\nname = "layers"')[0]
    plant(repo, {"pkg/low.py": "import pkg.top\n\n\ndef double(x):\n    return 2 * x if pkg.top else x\n",
                 ".quality.toml": no_layers + '\n[accept]\ncycles = [["pkg.top", "pkg.low"]]\n'})
    code, out, _ = run(repo, AFTER)
    assert code == 0 and "new module-level cycle" not in out, out


def test_a_function_local_import_is_no_cycle(repo):
    plant(repo, {"pkg/low.py": "def double(x):\n    import pkg.top\n    return 2 * x if pkg.top else x\n"})
    code, out, _ = run(repo, AFTER)
    assert code == 0 and "new module-level cycle" not in out, out


def test_a_broken_forbidden_contract_fails_at_any_depth(repo):
    plant(repo, {"pkg/low.py": "def double(x):\n    import forbiddenlib\n    return 2 * x if forbiddenlib else x\n"})
    assert_fails(repo, "imports: contract 'pkg never imports forbiddenlib' broken: pkg.low -> forbiddenlib")


def test_a_module_level_third_party_import_breaks_its_contract(repo):
    plant(repo, {"pkg/low.py": "import numpy\n\n\ndef double(x):\n    return numpy.multiply(2, x)\n"})
    assert_fails(repo, "imports: contract 'stdlib only' broken: pkg.low -> numpy")


def test_a_module_the_contract_excepts_is_not_held_to_it(repo):
    plant(repo, {".quality.toml": CONFIG.replace('allowed = []', 'allowed = []\nexcept = ["pkg.low"]'),
                 "pkg/low.py": "import numpy\n\n\ndef double(x):\n    return numpy.multiply(2, x)\n",
                 "pkg/top.py": "import numpy\nfrom pkg.low import double\n\n\ndef quad(x):\n    return numpy.asarray(double(double(x)))\n"})
    (_, _, _), (code, out, _) = both(repo)
    assert code == 1 and "pkg.top -> numpy" in out and "pkg.low -> numpy" not in out, out


def test_an_upward_layer_import_breaks_the_layers(repo):
    plant(repo, {"pkg/low.py": "from pkg import top\n\n\ndef double(x):\n    return 2 * x if top else x\n"})
    (_, _, _), (code, out, _) = both(repo)
    assert code == 1 and "FAIL: imports: contract 'layers' broken: pkg.low -> pkg.top" in out


def test_a_type_error_in_a_new_file_fails(repo):
    plant(repo, {"pkg/typed.py": "def f():\n    x: int = 'text'\n    return x\n"})
    assert_fails(repo, "mypy: pkg/typed.py: new file with 1 error(s)")


def test_a_type_error_in_an_old_file_fails_by_the_total(repo):
    plant(repo, {"pkg/low.py": "def double(x):\n    y: int = 'text'\n    return 2 * x + y\n"})
    assert_fails(repo, "mypy: package total 0 -> 1")


def test_duplicates_and_magic_numbers_only_report(repo):
    block = "    out = []\n" + "".join(f"    out.append(x * {i})\n" for i in range(10))
    plant(repo, {"pkg/a.py": f"def a(x):\n{block}    return out if x > 17 else None\n",
                 "pkg/b.py": f"def b(x):\n{block}    return out if x > 19 else None\n"})
    code, out, rec = run(repo, AFTER)
    assert code == 0, out
    assert "report: duplicates: duplicates 0 -> 22" in out and "report: magic: magic 0 -> 2" in out
    assert rec["totals"]["head"]["duplicates"] == 22


def coverage_run(tmp_path, percent, today, floor=70):
    (tmp_path / ".quality.toml").write_text(f"coverage_floor = {floor}\n")
    (tmp_path / "coverage.json").write_text(json.dumps({"totals": {"percent_covered": percent}}))
    return subprocess.run([sys.executable, "-m", "quality", "coverage", str(tmp_path / "coverage.json"), "--root",
                           str(tmp_path), "--today", today, "--summary", ""], cwd=ROOT, capture_output=True, text=True, env=SEALED)


def test_coverage_below_the_floor_fails(tmp_path):
    r = coverage_run(tmp_path, 69.9, AFTER)
    assert r.returncode == 1 and "FAIL: coverage 69.90 % is below the floor 70 %" in r.stdout


def test_coverage_below_the_floor_only_reports_before_enforcement(tmp_path):
    r = coverage_run(tmp_path, 69.9, BEFORE)
    assert r.returncode == 0 and "would fail: coverage 69.90 %" in r.stdout and "report only until" in r.stdout


def test_coverage_at_the_floor_passes_and_a_higher_total_says_the_new_floor(tmp_path):
    assert coverage_run(tmp_path, 70.0, AFTER).returncode == 0
    r = coverage_run(tmp_path, 73.4, AFTER)
    assert r.returncode == 0 and "the floor could be raised to 73" in r.stdout


def test_a_later_enforce_from_postpones_and_an_earlier_one_is_refused(repo):
    plant(repo, {"pkg/low.py": "def double(x):\n    y = 3\n    return 2 * x\n",
                 ".quality.toml": 'enforce_from = "2027-01-04"\n' + CONFIG})
    code, out, _ = run(repo, AFTER)
    assert code == 0 and "would fail: ruff" in out
    plant(repo, {".quality.toml": 'enforce_from = "2026-12-01"\n' + CONFIG})
    r = subprocess.run([sys.executable, "-m", "quality", "pr", str(repo), "--base", "main", "--out",
                        str(repo.parent / "q.json"), "--summary", ""], cwd=ROOT, capture_output=True, text=True, env=SEALED)
    assert r.returncode == 2 and "before the shared 2026-12-12" in r.stderr


def test_digest_prints_the_summary_line(repo):
    plant(repo, {"README.md": "x\n"})
    run(repo, AFTER)
    r = subprocess.run([sys.executable, "-m", "quality", "digest", str(repo.parent / "quality.json")], cwd=ROOT,
                       capture_output=True, text=True, env=SEALED)
    assert r.returncode == 0 and r.stdout.startswith("repo: gate 1 (+0), mypy 0 (+0), module cycles 0 (+0)")


FLIPPED = {"tests/test_low.py": BASE["tests/test_low.py"].replace("!= 5", "== 5")}


def test_a_flipped_test_assertion_fails(repo):
    plant(repo, FLIPPED)
    assert_fails(repo, "assertions: tests/test_low.py:5: test_double: polarity flipped: `assert double(2) != 5` -> "
                       "`assert double(2) == 5`  [accept: tests/test_low.py::test_double:")


def test_an_accepted_assertion_change_passes_and_says_why(repo):
    plant(repo, FLIPPED)
    _, out, _ = run(repo, AFTER)
    key = out.split("[accept: ")[1].split("]")[0]
    plant(repo, {".quality.toml": CONFIG + f'\n[accept]\nassertions = ["{key} double(2) is 5 by the new rounding"]\n'})
    code, out, rec = run(repo, AFTER)
    assert code == 0 and "FAIL" not in out, out
    assert "report: assertions accepted: tests/test_low.py:5: test_double:" in out
    assert "(double(2) is 5 by the new rounding)" in out and rec["summary"].endswith("; ok")


def test_an_assertion_accept_without_a_reason_is_refused(repo):
    plant(repo, {**FLIPPED, ".quality.toml": CONFIG + '\n[accept]\nassertions = ["tests/test_low.py::test_double:0123456789"]\n'})
    r = subprocess.run([sys.executable, "-m", "quality", "pr", str(repo), "--base", "main", "--out",
                        str(repo.parent / "q.json"), "--summary", ""], cwd=ROOT, capture_output=True, text=True, env=SEALED)
    assert r.returncode == 2 and "[accept] assertions: expected" in r.stderr


def test_mypy_sees_the_types_of_arrays(tmp_path):
    """An error that only numpy's own types show is counted: a machine that lacks numpy would call this file clean."""
    from quality import measure

    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("import numpy as np\n\n\ndef f() -> str:\n    return np.zeros(3).shape\n")
    assert measure.mypy(tmp_path, ["pkg"]) == {"pkg/__init__.py": 1}
