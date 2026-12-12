"""The weakened-assertion check of the quality floor (``quality/assertions.py``) on small git repositories: a base
commit, then a head commit that changes a test file, compared from the merge base as ``python -m quality pr`` does.
Standard library and git only (the end-to-end runs through ``quality pr`` are in ``test_quality.py``)."""
import subprocess
from pathlib import Path

import pytest

from quality import assertions, config

BASE_TEST = '''import pytest


def helper(x):
    return x


def test_parse(src, value):
    assert "x(" not in src
    assert value is None
    assert value == 3
    assert not src.startswith("#")


def test_errors():
    with pytest.raises(ValueError):
        helper(None)


def test_fails_loudly():
    try:
        helper(1)
    except TypeError:
        pytest.fail("helper refused an int")


def test_other():
    assert helper(2) == 2


class TestThing:
    def test_method(self):
        self.assertEqual(helper(1), 1)
'''


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    (r / "tests").mkdir()
    (r / "tests" / "test_thing.py").write_text(BASE_TEST)
    (r / "pkg").mkdir()
    (r / "pkg" / "mod.py").write_text('def f(x):\n    assert x is not None\n    return x\n')
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    git(r, "checkout", "-q", "-b", "head")
    return r


def head(repo, files, remove=()):
    """The head commit: ``files`` written (path: text), ``remove`` deleted."""
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    for name in remove:
        (repo / name).unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "head")


def flagged(repo, accept=None):
    base = git(repo, "merge-base", "main", "HEAD").strip()
    found, accepted, notes = assertions.check(repo, base, accept or {})
    return found, accepted, notes


def edit(old, new, text=BASE_TEST):
    assert old in text
    return {"tests/test_thing.py": text.replace(old, new, 1)}


# --- each flagged kind is caught ---------------------------------------------------------------------------------

FLIPS = [
    ('assert "x(" not in src', 'assert "x(" in src'),
    ("assert value is None", "assert value is not None"),
    ("assert value == 3", "assert value != 3"),
    ('assert not src.startswith("#")', 'assert src.startswith("#")'),
    ("self.assertEqual(helper(1), 1)", "self.assertNotEqual(helper(1), 1)"),
]


@pytest.mark.parametrize("old, new", FLIPS + [(n, o) for o, n in FLIPS[:4]],
                         ids=[f"{i}" for i in range(len(FLIPS))] + [f"reversed-{i}" for i in range(4)])
def test_each_polarity_flip_is_flagged(repo, old, new):
    text = BASE_TEST if old in BASE_TEST else BASE_TEST.replace(new, old, 1)
    if text != BASE_TEST:                           # the reversed direction: the base holds the flipped form
        head(repo, {"tests/test_thing.py": text})
        git(repo, "branch", "-f", "main", "HEAD")
    head(repo, edit(old, new, text))
    found, _, notes = flagged(repo)
    assert [f.kind for f in found] == ["flip"], found
    assert f"`{old}` -> `{new}`".replace('"', "'") in str(found[0]).replace('"', "'")
    assert not notes


def test_a_removed_assert_with_no_replacement_is_flagged(repo):
    head(repo, edit("    assert value == 3\n", ""))
    found, _, _ = flagged(repo)
    assert [(f.kind, f.scope) for f in found] == [("removed", "test_parse")]
    assert "`assert value == 3`" in str(found[0]) and ":base 11:" in str(found[0])


def test_a_removed_raises_block_is_flagged(repo):
    head(repo, edit("    with pytest.raises(ValueError):\n        helper(None)\n", "    helper(None)\n"))
    found, _, _ = flagged(repo)
    assert [(f.kind, f.scope) for f in found] == [("removed", "test_errors")]
    assert "pytest.raises(ValueError)" in str(found[0])


def test_a_removed_pytest_fail_is_flagged(repo):
    head(repo, edit('        pytest.fail("helper refused an int")\n', "        pass\n"))
    found, _, _ = flagged(repo)
    assert [(f.kind, f.scope) for f in found] == [("removed", "test_fails_loudly")]


def test_a_raises_replaced_by_an_assert_is_still_a_removal(repo):
    head(repo, edit("    with pytest.raises(ValueError):\n        helper(None)\n", "    assert helper(None) is None\n"))
    found, _, _ = flagged(repo)
    assert [f.kind for f in found] == ["removed"]


def test_an_always_true_assert_replaces_nothing(repo):
    head(repo, edit("    assert value == 3\n", "    assert True\n"))
    found, _, _ = flagged(repo)
    assert [f.kind for f in found] == ["removed"]


def test_a_deleted_test_function_is_flagged(repo):
    head(repo, edit("def test_other():\n    assert helper(2) == 2\n\n\n", ""))
    found, _, _ = flagged(repo)
    assert [(f.kind, f.scope) for f in found] == [("deleted", "test_other")]


def test_a_deleted_test_file_flags_each_test(repo):
    head(repo, {}, remove=["tests/test_thing.py"])
    found, _, _ = flagged(repo)
    assert sorted(f.scope for f in found if f.kind == "deleted") == [
        "TestThing.test_method", "test_errors", "test_fails_loudly", "test_other", "test_parse"]


@pytest.mark.parametrize("mark", ["@pytest.mark.skip", '@pytest.mark.skipif(True, reason="later")',
                                  '@pytest.mark.xfail(reason="flaky")', "@unittest.skip('later')"])
def test_a_new_skip_or_xfail_mark_is_flagged(repo, mark):
    head(repo, edit("def test_other():\n", f"{mark}\ndef test_other():\n"))
    found, _, _ = flagged(repo)
    assert [(f.kind, f.scope) for f in found] == [("skipped", "test_other")], found


def test_a_skip_call_in_the_body_and_a_module_mark_are_flagged(repo):
    text = BASE_TEST.replace("import pytest\n", 'import pytest\n\npytestmark = pytest.mark.xfail(reason="x")\n', 1)
    text = text.replace("def test_other():\n", 'def test_other():\n    pytest.skip("later")\n', 1)
    head(repo, {"tests/test_thing.py": text})
    found, _, _ = flagged(repo)
    assert sorted((f.kind, f.scope) for f in found) == [("skipped", "<module>"), ("skipped", "test_other")]


@pytest.mark.parametrize("path", ["test_root.py", "pkg/thing_test.py", "tests/unit/helpers.py"])
def test_every_test_file_pattern_is_held(repo, path):
    head(repo, {path: "def test_x(v):\n    assert v is None\n"})
    git(repo, "branch", "-f", "main", "HEAD")
    head(repo, {path: "def test_x(v):\n    assert v is not None\n"})
    found, _, _ = flagged(repo)
    assert [(f.path, f.kind) for f in found] == [(path, "flip")]


def test_package_code_is_not_held(repo):
    head(repo, {"pkg/mod.py": 'def f(x):\n    assert x is None\n    return x\n'})
    assert flagged(repo)[0] == []


# --- an extension is never flagged --------------------------------------------------------------------------------

def test_an_extension_is_not_flagged(repo):
    text = BASE_TEST
    text = text.replace("    assert value == 3\n", "    assert value == 3\n    assert value > 0\n", 1)    # an added check
    text = text.replace("    assert value is None\n", '    assert value is None, "unset"\n', 1)            # a message only
    text = text.replace("    assert helper(2) == 2\n", "    assert helper(2) == 2 and helper(3) == 3\n", 1)  # stricter
    text = text.replace("    with pytest.raises(ValueError):\n",
                        '    with pytest.raises(ValueError, match="None"):\n', 1)                         # stricter
    text = text.replace("def helper(x):\n", "def helper(x):\n    # a comment that moves every line\n\n", 1)
    text += "\n\ndef test_new():\n    assert helper(4) == 4\n"                                             # a new test
    head(repo, {"tests/test_thing.py": text, "tests/test_extra.py": "def test_y():\n    assert 1 != 2\n"})
    found, _, notes = flagged(repo)
    assert found == [] and notes == []


def test_an_equivalent_rewrite_and_a_renamed_test_are_not_flagged(repo):
    text = BASE_TEST.replace('    assert not src.startswith("#")\n', '    assert src.startswith("#") is False\n', 1)
    text = text.replace("def test_other():\n", "def test_other_renamed():\n", 1)
    head(repo, {"tests/test_thing.py": text})
    assert flagged(repo)[0] == []


def test_a_renamed_test_file_is_compared_with_its_base(repo):
    head(repo, {"tests/test_renamed.py": BASE_TEST.replace("assert value is None", "assert value is not None")},
         remove=["tests/test_thing.py"])
    found, _, _ = flagged(repo)
    assert [(f.path, f.kind) for f in found] == [("tests/test_renamed.py", "flip")]


# --- the accept entry ---------------------------------------------------------------------------------------------

def test_an_accept_entry_silences_exactly_its_finding(repo):
    head(repo, edit("assert value is None", "assert value is not None",
                    BASE_TEST.replace("assert value == 3", "assert value != 3")))
    found, _, _ = flagged(repo)
    assert len(found) == 2
    one = found[0]
    rest, accepted, _ = flagged(repo, {one.key: "the reader returns a value since format 2"})
    assert [f.key for f in rest] == [found[1].key] and one.key != found[1].key
    assert [(f.key, why) for f, why in accepted] == [(one.key, "the reader returns a value since format 2")]


def test_an_accept_key_survives_the_line_moving_and_lapses_when_it_changes(repo):
    head(repo, edit("assert value is None", "assert value is not None"))
    (first,), _, _ = flagged(repo)
    moved = BASE_TEST.replace("assert value is None", "assert value is not None")
    head(repo, {"tests/test_thing.py": moved.replace("def helper(x):\n", "def helper(x):\n    '''Doc.'''\n\n\n", 1)})
    (again,), _, _ = flagged(repo)
    assert again.key == first.key and again.line != first.line
    head(repo, {"tests/test_thing.py": moved.replace("assert value is not None", "assert value is not None  # ok")})
    assert flagged(repo, {first.key: "why"})[0] == []           # a comment is not the check: still accepted
    head(repo, {"tests/test_thing.py": moved.replace("assert value is not None", "assert not (value is None)")})
    (lapsed,) = flagged(repo, {first.key: "why"})[0]                # the same flip, written otherwise: a new key
    assert lapsed.kind == "flip" and lapsed.key != first.key


def test_an_accept_entry_needs_a_reason():
    cfg = {"accept": {"assertions": ["tests/test_thing.py::test_parse:0123456789"]}}
    with pytest.raises(config.ConfigError, match="assertions"):
        config.accepted_assertions(cfg)
    cfg = {"accept": {"assertions": ["tests/test_thing.py::test_parse:0123456789 the format changed"]}}
    assert config.accepted_assertions(cfg) == {"tests/test_thing.py::test_parse:0123456789": "the format changed"}


# --- a file that does not parse -----------------------------------------------------------------------------------

def test_a_file_that_does_not_parse_is_compared_as_text_and_says_so(repo):
    broken = BASE_TEST.replace("assert value is None", "assert value is not None") + "\ndef broken(:\n    pass\n"
    head(repo, {"tests/test_thing.py": broken.replace("def test_other():\n    assert helper(2) == 2\n\n\n", "")})
    found, _, notes = flagged(repo)
    assert notes == ["tests/test_thing.py: the tree does not parse: compared as text, line by line"]
    assert sorted((f.kind, f.scope) for f in found) == [("deleted", "test_other"), ("flip", "test_parse")]


def test_the_text_fallback_does_not_flag_an_extension(repo):
    text = BASE_TEST.replace("    assert value == 3\n", "    assert value == 3\n    assert value > 0\n", 1)
    head(repo, {"tests/test_thing.py": text + "\ndef broken(:\n    pass\n"})
    found, _, notes = flagged(repo)
    assert found == [] and len(notes) == 1


def test_the_module_reads_no_path_of_this_machine():
    src = Path(assertions.__file__).read_text()
    assert "/srv/" not in src and "/home/" not in src
