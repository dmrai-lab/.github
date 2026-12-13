"""The ``.guards-baseline``: with a baseline present a new finding is red, an inherited one is not."""
import hashlib
import re
import subprocess
import textwrap

from guards import __main__ as cli
from guards import baseline, private_ids

_REAL_PRIVATE_IDS_CHECK = private_ids.check


def _write(root, files):
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text))


def test_baseline_makes_only_a_new_finding_red(tmp_path, capsys):
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n"})
    assert cli.main(["baseline", str(tmp_path)]) == 0
    assert len(baseline.load(tmp_path)) == 1
    assert cli.main(["all", str(tmp_path)]) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert "hidden-defaults: 0 new finding(s), 1 inherited" in out.err

    (tmp_path / "pkg/m.py").write_text("a = x or 0.5\nb = y or 7\n")
    assert cli.main(["all", str(tmp_path)]) == 1
    out = capsys.readouterr()
    assert len(out.out.splitlines()) == 1
    assert out.out.startswith("pkg/m.py:2: hidden-defaults:")
    assert "hidden-defaults: 1 new finding(s), 1 inherited" in out.err


def test_a_duplicate_of_an_inherited_line_is_new(git_checkout, capsys):
    root = git_checkout
    source = "pkg/m.py"
    line = "value = options.get(key, 0)\n"
    _write(root, {source: line})
    subprocess.run(["git", "add", source], cwd=root, check=True)
    assert cli.main(["baseline", str(root)]) == 0
    subprocess.run(["git", "add", baseline.BASELINE_FILE], cwd=root, check=True)
    capsys.readouterr()

    (root / source).write_text(line * 2)
    assert cli.main(["all", str(root)]) == 1
    out = capsys.readouterr()
    assert len(out.out.splitlines()) == 1
    assert out.out.startswith(f"{source}:2: hidden-defaults:")
    assert "hidden-defaults: 1 new finding(s), 1 inherited" in out.err


def test_a_moved_line_keeps_its_fingerprint(tmp_path, capsys):
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n"})
    assert cli.main(["baseline", str(tmp_path)]) == 0
    (tmp_path / "pkg/m.py").write_text("\n\n# a comment\na = x or 0.5\n")
    assert cli.main(["all", str(tmp_path)]) == 0
    assert "hidden-defaults: 0 new finding(s), 1 inherited" in capsys.readouterr().err


def test_a_changed_line_lapses_the_entry(tmp_path, capsys):
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n"})
    assert cli.main(["baseline", str(tmp_path)]) == 0
    (tmp_path / "pkg/m.py").write_text("a = x or 0.75\n")
    assert cli.main(["all", str(tmp_path)]) == 1
    out = capsys.readouterr()
    assert out.out.startswith("pkg/m.py:1: hidden-defaults:")
    assert "hidden-defaults: 1 new finding(s), 0 inherited" in out.err


def test_guards_all_reports_a_stale_entry_without_rewriting(git_checkout, capsys):
    root = git_checkout
    _write(root, {"pkg/m.py": "a = x or 0.5\n"})
    subprocess.run(["git", "add", "pkg/m.py"], cwd=root, check=True)
    assert cli.main(["baseline", str(root)]) == 0
    baseline_file = root / baseline.BASELINE_FILE
    entry = baseline_file.read_text().strip()
    assert entry.startswith("hidden-defaults pkg/m.py:")
    baseline_file.write_text(f"# inherited findings\n{entry}\n")
    subprocess.run(["git", "add", baseline.BASELINE_FILE], cwd=root, check=True)
    original = baseline_file.read_bytes()
    capsys.readouterr()

    (root / "pkg/m.py").write_text("a = x\n")
    assert cli.main(["all", str(root)]) == 0
    assert baseline_file.read_bytes() == original
    out = capsys.readouterr()
    assert out.out == ""
    assert f"guards: baseline: stale entry: {entry}" in out.err.splitlines()


def test_guards_baseline_drops_a_stale_entry(tmp_path):
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n"})
    assert cli.main(["baseline", str(tmp_path)]) == 0
    assert len(baseline.load(tmp_path)) == 1
    (tmp_path / "pkg/m.py").write_text("a = x\n")
    assert cli.main(["baseline", str(tmp_path)]) == 0
    assert baseline.load(tmp_path) == {}


def test_guards_all_reports_stale_surplus_without_rewriting(git_checkout, capsys):
    root = git_checkout
    source = "pkg/m.py"
    line = "a = x or 0.5\n"
    _write(root, {source: line * 3})
    subprocess.run(["git", "add", source], cwd=root, check=True)
    assert cli.main(["baseline", str(root)]) == 0
    baseline_file = root / baseline.BASELINE_FILE
    subprocess.run(["git", "add", baseline.BASELINE_FILE], cwd=root, check=True)
    original = baseline_file.read_bytes()
    assert "3 inherited finding(s) written" in capsys.readouterr().err

    (root / source).write_text(line * 2)
    assert cli.main(["all", str(root)]) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert "hidden-defaults: 0 new finding(s), 2 inherited" in out.err
    first, second = cli.run("hidden-defaults", root)
    assert first.key == second.key
    entry = f"hidden-defaults {source}:{first.key}"
    assert f"guards: baseline: stale surplus: {entry} 1" in out.err.splitlines()
    assert baseline_file.read_bytes() == original == f"{entry} 3\n".encode()


def test_legacy_baseline_loads_one_occurrence_and_is_rewritten(tmp_path):
    source = "pkg/with spaces.py"
    _write(tmp_path, {source: "a = x or 0.5\n"})
    finding, = cli.run("hidden-defaults", tmp_path)
    baseline_file = tmp_path / baseline.BASELINE_FILE
    entry = f"hidden-defaults {source}:{finding.key}"
    baseline_file.write_text(f"{entry}\n")

    assert baseline.load(tmp_path) == {("hidden-defaults", source, finding.key): 1}
    assert cli.main(["all", str(tmp_path)]) == 0
    assert baseline_file.read_text() == f"{entry}\n"
    assert cli.main(["baseline", str(tmp_path)]) == 0
    assert baseline_file.read_text() == f"{entry} 1\n"


def test_private_ids_is_never_baselined(tmp_path, monkeypatch, capsys):
    word = "zzsecretzz"
    digests = {hashlib.sha256(word.encode()).hexdigest()}
    monkeypatch.setattr(private_ids, "check",
                        lambda root, **kw: _REAL_PRIVATE_IDS_CHECK(root, digests=digests, patterns=[], **kw))
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n", "notes.txt": f"see {word} here\n"})
    assert cli.main(["baseline", str(tmp_path)]) == 0
    text = (tmp_path / baseline.BASELINE_FILE).read_text()
    assert "hidden-defaults" in text and "private-ids" not in text
    assert cli.main(["all", str(tmp_path)]) == 1
    out = capsys.readouterr()
    assert out.out.startswith("notes.txt:1: private-ids:")
    assert "private-ids: 1 new finding(s), 0 inherited" in out.err


def test_a_private_ids_finding_is_never_inherited_even_with_a_matching_entry(tmp_path, monkeypatch, capsys):
    never = re.compile(r"(?!x)x")
    vendor = re.compile("".join(("vend", "or-ci")))
    monkeypatch.setattr(private_ids, "PATTERNS", [never] * private_ids.VENDOR_PATTERN + [vendor])
    monkeypatch.setattr(private_ids, "FORBIDDEN_TOKEN_DIGESTS", frozenset())
    _write(tmp_path, {"ci.py": "launch(vendor-ci)\n"})
    finding, = cli.run("private-ids", tmp_path)
    assert finding.key
    (tmp_path / baseline.BASELINE_FILE).write_text(f"private-ids ci.py:{finding.key}\n")
    assert cli.main(["private-ids", str(tmp_path)]) == 1
    out = capsys.readouterr()
    assert out.out.startswith("ci.py:1: private-ids:")
    assert "private-ids: 1 new finding(s), 0 inherited" in out.err


def test_baseline_only_applies_when_tracked(git_checkout):
    root = git_checkout
    source = "pkg/sample.py"
    _write(root, {source: "value = source or 7\n"})
    subprocess.run(["git", "add", source], cwd=root, check=True)
    finding, = cli.run("hidden-defaults", root)
    (root / baseline.BASELINE_FILE).write_text(f"hidden-defaults {source}:{finding.key}\n")
    assert cli.main(["hidden-defaults", str(root)]) == 1

    subprocess.run(["git", "add", baseline.BASELINE_FILE], cwd=root, check=True)
    assert cli.main(["hidden-defaults", str(root)]) == 0


def test_guards_baseline_does_not_write_allow_listed_cases(tmp_path):
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/m.py": "a = x or 0.5\n"})
    assert cli.main(["hidden-defaults", str(tmp_path), "--record", "stated exception"]) == 0
    assert cli.main(["baseline", str(tmp_path)]) == 0
    assert baseline.load(tmp_path) == {}
    assert cli.main(["all", str(tmp_path)]) == 0


def test_baseline_line_without_a_fingerprint_is_an_error(tmp_path):
    (tmp_path / baseline.BASELINE_FILE).write_text("hidden-defaults pkg/m.py\n")
    try:
        baseline.load(tmp_path)
    except ValueError as e:
        assert ".guards-baseline:1" in str(e)
    else:
        raise AssertionError("an entry without a fingerprint must be refused")
