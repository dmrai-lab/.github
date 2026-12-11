"""Each guard on small fixtures: what it flags, what it passes, and what it prints."""
import hashlib
import re
import subprocess
import textwrap

import pytest

from guards import __main__ as cli
from guards import allow, ci_coverage, hidden_defaults, history_words, private_ids

_REAL_PRIVATE_IDS_CHECK = private_ids.check


def _write(root, files):
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text))


def test_private_ids_flag_a_hashed_token_and_a_joined_fragment_without_printing_them(tmp_path):
    word = "zzsecretzz"
    digests = {hashlib.sha256(word.encode()).hexdigest()}
    patterns = [re.compile("".join(("quux", "-", r"\d+")))]
    _write(tmp_path, {"a.txt": f"fine\nsee {word.upper()}-thing here\n", "b.txt": "ok\nquux-12\n", "c.txt": "quux\n"})
    found = private_ids.check(tmp_path, digests=digests, patterns=patterns)
    assert [(f.path, f.line, f.reason) for f in sorted(found)] == [("a.txt", 2, "forbidden token"),
                                                                    ("b.txt", 2, "forbidden pattern 0")]
    assert not any(word in str(f).lower() or "quux" in str(f) for f in found)


def test_ci_coverage_is_per_file(tmp_path):
    _write(tmp_path, {"tests/test_a.py": "", "tests/test_b.py": "", "tests/sub/test_c.py": "", "tests/sub/test_d.py": "",
                      ".github/workflows/tests.yml": "run: pytest tests/test_a.py tests/sub -q\n"})
    assert [f.path for f in ci_coverage.check(tmp_path)] == ["tests/test_b.py"]


def test_ci_coverage_testpaths_bare_pytest_globs_and_ignores(tmp_path):
    _write(tmp_path, {"pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
                      "tests/test_a.py": "", "tests/test_b.py": "", "other/test_c.py": "",
                      ".github/workflows/tests.yml": 'run: pytest -q -m "not slow" --ignore=tests/test_b.py\n'})
    assert [f.path for f in ci_coverage.check(tmp_path)] == ["other/test_c.py", "tests/test_b.py"]
    (tmp_path / ".github/workflows/tests.yml").write_text(
        "run: pytest -q --ignore=tests/test_b.py \\\n  other tests/test_a.py\nrun: python -m pytest tests/test_[b]*.py\n")
    assert ci_coverage.check(tmp_path) == []
    (tmp_path / ".github/workflows/tests.yml").write_text('P=$(ls tests/test_[a-b].py)\nrun: pytest $P -q\n')
    assert [f.path for f in ci_coverage.check(tmp_path)] == ["other/test_c.py"]


def test_home_paths_are_forbidden_by_user_not_by_prefix(tmp_path):
    user = hashlib.sha256(b"zzperson").hexdigest()
    _write(tmp_path, {"a.txt": "ENV PATH=/home/runner/bin\nx = '/Users/ZZPerson/work'\n"})
    found = private_ids.check(tmp_path, users={user})
    assert [(f.line, f.reason) for f in found] == [(2, "forbidden home path")]
    assert "zzperson" not in str(found[0]).lower()


def test_hidden_defaults_flags_numbers_standing_in_for_missing_inputs():
    src = textwrap.dedent("""
        a = x or 0.5
        b = cfg.get("T2", 1e-3)
        c = getattr(o, "d", 2)
        d = x or -3
        e = cfg.get("name", "s")
        f = x or y
        g = cfg.get("k")
        h = x or None
        i = x or True
        j = x or [0.5]
        """)
    assert [f.line for f in hidden_defaults.scan_source(src, "m.py")] == [2, 3, 4, 5]


def test_history_wording_flags_history_not_ordinary_prose():
    src = textwrap.dedent('''
        """Module doc."""
        def f():
            """It used to return a tuple.

            Now it returns a dict. The old path is gone. This is used to compute x (no history).
            """
        def g():
            """Call it twice; a was replaced value, previously cached, no longer holds."""
        ''')
    lines = [f.line for f in history_words.scan_source(src, "m.py")]
    assert sorted(set(lines)) == [4, 6, 9]


def test_allow_list_accepts_stated_cases_only_and_new_ones_fail(tmp_path):
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n"})
    assert [f.path for f in cli.run("hidden-defaults", tmp_path)] == ["pkg/m.py"]
    assert cli.main(["hidden-defaults", str(tmp_path), "--record", "pre-existing"]) == 0
    assert cli.run("hidden-defaults", tmp_path) == []
    (tmp_path / "pkg/m.py").write_text("\n\na = x or 0.5\nb = y or 7\n")
    assert [f.line for f in cli.run("hidden-defaults", tmp_path)] == [4]


def test_allow_list_line_without_a_reason_is_an_error(tmp_path):
    (tmp_path / ".guards-allow").write_text("pkg/m.py:0123456789\n")
    try:
        allow.load(tmp_path)
    except ValueError as e:
        assert ".guards-allow:1" in str(e)
    else:
        raise AssertionError("an entry without a reason must be refused")


def test_exit_status_is_nonzero_with_file_line_and_reason(tmp_path, capsys):
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n"})
    assert cli.main(["hidden-defaults", str(tmp_path)]) == 1
    assert capsys.readouterr().out.startswith("pkg/m.py:1: hidden-defaults:")


def test_ci_coverage_accepts_a_stated_exception_and_flags_a_stale_one(tmp_path, capsys):
    _write(tmp_path, {"tests/test_a.py": "", "tests/test_b.py": "", ".github/workflows/tests.yml": "run: pytest tests/test_a.py\n"})
    assert [f.path for f in cli.run("ci-coverage", tmp_path)] == ["tests/test_b.py"]
    assert cli.main(["ci-coverage", str(tmp_path), "--record", "runs elsewhere"]) == 0
    assert cli.run("ci-coverage", tmp_path) == []
    (tmp_path / ".github/workflows/tests.yml").write_text("run: pytest tests\n")
    assert [f.path for f in cli.run("ci-coverage", tmp_path)] == [".guards-allow"]


def test_only_the_vendor_finding_is_allowable_and_a_stated_entry_accepts_it(tmp_path, monkeypatch):
    other = re.compile("".join(("quux", "-", r"\d+")))
    vendor = re.compile("".join(("vend", "or-ci")))
    never = re.compile(r"(?!x)x")
    patterns = [other] + [never] * (private_ids.VENDOR_PATTERN - 1) + [vendor]
    _write(tmp_path, {"ci.py": "launch(vendor-ci)\n", "pkg.py": "see quux-7\n"})
    monkeypatch.setattr(private_ids, "PATTERNS", patterns)
    monkeypatch.setattr(private_ids, "FORBIDDEN_TOKEN_DIGESTS", frozenset())
    found = cli.run("private-ids", tmp_path)
    assert sorted((f.path, bool(f.key)) for f in found) == [("ci.py", True), ("pkg.py", False)]
    v = next(f for f in found if f.path == "ci.py")
    (tmp_path / allow.ALLOW_FILE).write_text(f"ci.py:{v.key} the CI launcher names its runner\n"
                                              f"pkg.py:{allow.line_hash('private-ids', 'see quux-7')} tried\n")
    assert [f.path for f in cli.run("private-ids", tmp_path)] == ["pkg.py"]   # a keyless finding is never allowed


def test_private_ids_runs_unless_the_repository_is_exactly_private(tmp_path, monkeypatch, capsys):
    word = "zzsecretzz"
    digests = {hashlib.sha256(word.encode()).hexdigest()}
    monkeypatch.setattr(private_ids, "check",
                        lambda root, **kw: _REAL_PRIVATE_IDS_CHECK(root, digests=digests, patterns=[], **kw))
    _write(tmp_path, {"a.txt": f"see {word} here\n"})
    assert cli.main(["private-ids", str(tmp_path)]) == 1                                   # the default is on
    for value in ("public", "internal", "", "true", "Private"):                            # only the exact word turns it off
        assert cli.main(["all", str(tmp_path), "--repo-visibility", value]) == 1, value
    capsys.readouterr()
    assert cli.main(["all", str(tmp_path), "--repo-visibility", "private"]) == 0
    assert "private-ids: not run (the repository is private)" in capsys.readouterr().err
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "def f(d):\n    return d.get('k', 3)\n"})
    assert cli.main(["all", str(tmp_path), "--repo-visibility", "private"]) == 1           # the other guards still run


def test_ci_coverage_findings_are_sorted_whatever_order_the_files_are_listed_in(tmp_path, monkeypatch):
    _write(tmp_path, {"pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n', "tests/test_b.py": "",
                      "other/test_c.py": "", "a/test_z.py": "", ".github/workflows/tests.yml": "run: pytest -q nothing\n"})
    expected = ["a/test_z.py", "other/test_c.py", "tests/test_b.py"]
    real = ci_coverage.tracked
    for order in (sorted, lambda it: sorted(it, reverse=True)):
        monkeypatch.setattr(ci_coverage, "tracked", lambda root, _o=order: _o(real(root)))
        assert [f.path for f in ci_coverage.check(tmp_path)] == expected


@pytest.mark.parametrize(("scanner", "path", "source", "options"), [
    (ci_coverage, "ignored/test_sample.py", "", {}),
    (hidden_defaults, "ignored/sample.py", "value = source or 7\n", {}),
    (history_words, "ignored/sample.py", '"""Previously, the result was empty."""\n', {}),
    (private_ids, "ignored/café\nnotes.txt", "a sample token\n", {"digests": {private_ids._digest("sample")}}),
])
def test_scanners_only_report_tracked_files(git_checkout, scanner, path, source, options):
    root = git_checkout
    workflow = ".github/workflows/tests.yml"
    _write(root, {workflow: "run: pytest tests\n", path: source})
    subprocess.run(["git", "add", workflow], cwd=root, check=True)
    assert scanner.check(root, **options) == []

    subprocess.run(["git", "add", "-f", path], cwd=root, check=True)
    assert [finding.path for finding in scanner.check(root, **options)] == [path]


def test_ci_coverage_uses_only_tracked_workflow_and_testpaths(git_checkout):
    root = git_checkout
    workflow = ".github/workflows/tests.yml"
    test = "tests/test_sample.py"
    _write(root, {workflow: "run: pytest other\n", test: "",
                  "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["other"]\n'})
    subprocess.run(["git", "add", test], cwd=root, check=True)
    assert ci_coverage.check(root) == []
    subprocess.run(["git", "add", workflow], cwd=root, check=True)
    assert [finding.path for finding in ci_coverage.check(root)] == [test]
    (root / workflow).write_text("run: pytest\n")
    assert ci_coverage.check(root) == []
    subprocess.run(["git", "add", "pyproject.toml"], cwd=root, check=True)
    assert [finding.path for finding in ci_coverage.check(root)] == [test]


def test_allow_list_only_applies_when_tracked(git_checkout):
    root = git_checkout
    source = "pkg/sample.py"
    _write(root, {source: "value = source or 7\n"})
    subprocess.run(["git", "add", source], cwd=root, check=True)
    finding, = cli.run("hidden-defaults", root)
    (root / allow.ALLOW_FILE).write_text(f"{source}:{finding.key} stated exception\n")
    assert cli.run("hidden-defaults", root) == [finding]

    subprocess.run(["git", "add", allow.ALLOW_FILE], cwd=root, check=True)
    assert cli.run("hidden-defaults", root) == []


def test_cli_announces_directory_walk_outside_git(tmp_path, capsys):
    _write(tmp_path, {"pkg/sample.py": "value = source or 7\n"})
    assert cli.main(["all", str(tmp_path)]) == 1
    output = capsys.readouterr()
    assert "pkg/sample.py:1: hidden-defaults:" in output.out
    assert output.err.count("outside a Git checkout, falling back to a directory walk") == 1


def test_git_index_error_does_not_trigger_directory_walk(git_checkout, capsys):
    (git_checkout / ".git/index").write_bytes(b"invalid index")
    with pytest.raises(RuntimeError, match="git ls-files failed"):
        cli.main(["all", str(git_checkout)])
    assert "directory walk" not in capsys.readouterr().err
