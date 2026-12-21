"""``python -m guards <check> <repo-root> [options]``; ``all`` runs every guard, ``baseline`` writes the
``.guards-baseline`` file of the repository's inherited findings. Exit status 1 when a finding exceeds its
baseline count or has no baseline entry."""
import argparse
import subprocess
import sys
import time

from . import allow, baseline, ci_coverage, durations, hidden_defaults, history_words, private_ids, vocabulary

CHECKS = {"private-ids": private_ids, "ci-coverage": ci_coverage,
          "test-durations": durations, "hidden-defaults": hidden_defaults, "history-wording": history_words,
          "vocabulary": vocabulary}


def _scan(name, root, src=(), workflows=ci_coverage.DEFAULT_WORKFLOWS, *, files=None):
    """``(raw, found)``: the check's findings, and those left after the allow-list (plus ci-coverage's stale
    allow entries)."""
    files = set(allow.tracked(root)) if files is None else files
    raw = CHECKS[name].check(root, src=src, workflows=workflows, files=files)
    if name == vocabulary.CHECK:
        return raw, raw
    allowed = allow.load(root) if allow.ALLOW_FILE in files else {}
    left = [f for f in raw if (f.path, f.key) not in allowed]
    return raw, left + ci_coverage.stale_entries(allowed, raw) if name == "ci-coverage" else left


def run(name, root, src=(), workflows=ci_coverage.DEFAULT_WORKFLOWS, *, files=None):
    return _scan(name, root, src, workflows, files=files)[1]


def _baseline(a):
    """``guards baseline <root>``: write every current finding of every check except private-ids (a leak is
    never baselined; the allow-list applies first, so accepted cases are not written)."""
    files = set(allow.tracked(a.root))
    found = []
    for name in CHECKS:
        if name == baseline.NEVER_BASELINED:
            continue
        found += _scan(name, a.root, a.src.split(), a.workflows.split(), files=files)[1]
    n = baseline.write(a.root, found)
    print(f"guards: baseline: {n} inherited finding(s) written to {baseline.BASELINE_FILE}", file=sys.stderr)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="guards", description=__doc__)
    ap.add_argument("check", choices=["all", "baseline", *CHECKS])
    ap.add_argument("root")
    ap.add_argument("--src", default="", help="space-separated package paths for the AST guards (default: detected)")
    ap.add_argument("--workflows", default=" ".join(ci_coverage.DEFAULT_WORKFLOWS),
                    help="space-separated workflow files that collect the tests")
    ap.add_argument("--repo-visibility", default="public", metavar="VISIBILITY",
                    help="the checked repository's visibility as the host reports it; exactly 'private' turns the "
                         "private-ids guard off (it exists so that a public repository never names private work); "
                         "any other value, and the default, keep it on")
    ap.add_argument("--record", metavar="REASON", help="append every finding to .guards-allow with this reason")
    ap.add_argument("--base", default="", metavar="REF",
                    help="compare vocabulary baseline counts with the merge base of REF and HEAD")
    a = ap.parse_args(argv)
    if a.check == vocabulary.CHECK and a.record:
        ap.error("vocabulary senses belong in the tracked policy")
    if a.check == "baseline":
        return _baseline(a)
    failed = 0
    files = None
    for name in (CHECKS if a.check == "all" else [a.check]):
        if name == "private-ids" and a.repo_visibility == "private":
            print("guards: private-ids: not run (the repository is private)", file=sys.stderr)
            continue
        t0 = time.perf_counter()
        if files is None:
            files = set(allow.tracked(a.root))
        entries = {}
        if name == vocabulary.CHECK or (not a.record and name != baseline.NEVER_BASELINED):
            if baseline.BASELINE_FILE in files:
                entries = baseline.load(a.root)
        try:
            raw, found = _scan(name, a.root, a.src.split(), a.workflows.split(), files=files)
            if name == vocabulary.CHECK:
                found = found + vocabulary.ratchet(a.root, a.base, files, entries)
        except (ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
            if name != vocabulary.CHECK:
                raise
            print(f"guards: vocabulary: {error}", file=sys.stderr)
            return 2
        found = sorted(found)
        if a.record and name not in ("private-ids", vocabulary.CHECK):            # never record a leak in the allow-list either
            print(f"guards: {name}: recorded {allow.record(found, a.root, a.record)} entries", file=sys.stderr)
            found = []
        new, inherited, stale = baseline.split(name, found, entries, raw=raw)
        for (check, path, key), surplus in stale:
            label = "stale entry" if surplus == entries[(check, path, key)] else "stale surplus"
            print(f"guards: baseline: {label}: {check} {path}:{key} {surplus}", file=sys.stderr)
        for f in new:
            print(f)
        print(f"guards: {name}: {len(new)} new finding(s), {len(inherited)} inherited "
              f"in {time.perf_counter() - t0:.2f} s", file=sys.stderr)
        failed += bool(new)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
