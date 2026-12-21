"""Exercise the guard with tracked content and a real Git merge base."""
import subprocess

import pytest

from guards import allow, baseline, vocabulary
from guards.__main__ import main

CONFIG = "patterns = ['(?i)outdated']\n"
TEXT = "OUTDATED token\n"
NAME = "sample.txt"
KEY = allow.line_hash(vocabulary.CHECK, TEXT)


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        capture_output=True, check=True, text=True,
    ).stdout.strip()


def save(root, path, text):
    (root / path).write_text(text)
    git(root, "add", "--", path)


def remember(root, path=NAME, key=KEY, count=1):
    save(root, baseline.BASELINE_FILE, f"vocabulary {path}:{key} {count}\n")


def check(root, *args):
    return main(["vocabulary", str(root), *args])


@pytest.fixture
def repo(git_checkout):
    save(git_checkout, vocabulary.CONFIG, CONFIG)
    save(git_checkout, NAME, TEXT)
    remember(git_checkout)
    git(git_checkout, "commit", "-qm", "base")
    return git_checkout


def test_new_line_fails(repo, capsys):
    save(repo, NAME, TEXT + "new outdated token\n")
    assert check(repo, "--base", "HEAD") == 1
    assert "sample.txt:2: vocabulary: forbidden vocabulary" in capsys.readouterr().out


def test_hand_added_baseline_entry_fails(repo, capsys):
    added = "another outdated token\n"
    save(repo, NAME, TEXT + added)
    key = allow.line_hash(vocabulary.CHECK, added)
    previous = (repo / baseline.BASELINE_FILE).read_text()
    save(repo, baseline.BASELINE_FILE, previous + f"vocabulary {NAME}:{key} 1\n")
    assert check(repo) == 0
    assert check(repo, "--base", "HEAD") == 1
    assert f"baseline grew by 1 for {NAME}:{key}" in capsys.readouterr().out


def test_second_identical_hit_fails(repo, capsys):
    save(repo, NAME, TEXT * 2)
    assert check(repo, "--base", "HEAD") == 1
    assert "sample.txt:2: vocabulary: forbidden vocabulary" in capsys.readouterr().out
    remember(repo, count=2)
    assert check(repo, "--base", "HEAD") == 1
    assert "baseline grew by 1" in capsys.readouterr().out


def test_baseline_survives_line_shifts_and_reports_stale_surplus(repo, capsys):
    remember(repo, count=2)
    save(repo, NAME, "innocuous heading\n" + TEXT)
    assert check(repo) == 0
    assert f"stale surplus: vocabulary {NAME}:{KEY} 1" in capsys.readouterr().err
    save(repo, NAME, "innocuous heading\n")
    assert check(repo) == 0
    assert f"stale entry: vocabulary {NAME}:{KEY} 2" in capsys.readouterr().err


def test_allowed_sense_is_tied_to_its_path_line_and_fingerprint(repo, capsys):
    save(repo, vocabulary.CONFIG, CONFIG + f'''
[[allow]]
location = "{NAME}:1"
fingerprint = "{KEY}"
reason = "Cited title"
''')
    git(repo, "rm", "-q", baseline.BASELINE_FILE)
    assert check(repo, "--base", "HEAD") == 0
    save(repo, NAME, "new outdated token\n" + TEXT)
    assert check(repo, "--base", "HEAD") == 1
    output = capsys.readouterr().out
    assert "sample.txt:1: vocabulary: stale allowed sense" in output
    assert "sample.txt:2: vocabulary: forbidden vocabulary" in output


def test_allowed_sense_cannot_be_substituted_by_global_allow(repo, capsys):
    git(repo, "rm", "-q", baseline.BASELINE_FILE)
    save(repo, allow.ALLOW_FILE, f"{NAME}:{KEY} example\n")
    assert check(repo) == 1
    assert "forbidden vocabulary" in capsys.readouterr().out


def test_rename_inherits_a_count_and_copy_does_not(repo, capsys):
    moved = "moved name.txt"
    git(repo, "mv", NAME, moved)
    remember(repo, path=moved)
    assert check(repo, "--base", "HEAD") == 0
    git(repo, "commit", "-qm", "rename")
    copy = "copy.txt"
    save(repo, copy, TEXT)
    previous = (repo / baseline.BASELINE_FILE).read_text()
    save(repo, baseline.BASELINE_FILE, previous + f"vocabulary {copy}:{KEY} 1\n")
    assert check(repo, "--base", "HEAD") == 1
    assert f"baseline grew by 1 for {copy}:{KEY}" in capsys.readouterr().out


def test_bootstrap_can_record_only_hits_that_existed_at_base(git_checkout, capsys):
    save(git_checkout, NAME, TEXT)
    git(git_checkout, "commit", "-qm", "before adoption")
    save(git_checkout, vocabulary.CONFIG, CONFIG)
    remember(git_checkout)
    assert check(git_checkout, "--base", "HEAD") == 0
    save(git_checkout, NAME, TEXT * 2)
    remember(git_checkout, count=2)
    assert check(git_checkout, "--base", "HEAD") == 1
    assert "baseline grew by 1" in capsys.readouterr().out


def test_root_without_policy_is_opt_in_and_policy_removal_fails(repo, capsys):
    git(repo, "rm", "-q", vocabulary.CONFIG, baseline.BASELINE_FILE)
    assert check(repo) == 0
    assert check(repo, "--base", "HEAD") == 1
    assert "missing vocabulary policy" in capsys.readouterr().out


def test_unresolvable_explicit_base_fails(repo, capsys):
    assert check(repo, "--base", "no-such-ref") == 2
    assert "cannot resolve merge base" in capsys.readouterr().err


def test_tracked_binary_lines_are_checked_and_untracked_files_are_ignored(repo, capsys):
    (repo / "data.bin").write_bytes(b"\xff\0OUTDATED\r\n")
    (repo / "ignored.txt").write_text(TEXT)
    git(repo, "add", "data.bin")
    assert check(repo, "--base", "HEAD") == 1
    output = capsys.readouterr().out
    assert "data.bin:1: vocabulary: forbidden vocabulary" in output
    assert "ignored.txt" not in output
