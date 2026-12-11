"""``python -m guards <check> <repo-root> [options]``; ``all`` runs every guard. Exit status 1 on any finding."""
import argparse
import sys
import time

from . import allow, ci_coverage, durations, hidden_defaults, history_words, private_ids

CHECKS = {"private-ids": private_ids, "ci-coverage": ci_coverage,
          "test-durations": durations, "hidden-defaults": hidden_defaults, "history-wording": history_words}


def run(name, root, src=(), workflows=ci_coverage.DEFAULT_WORKFLOWS, *, files=None):
    files = set(allow.tracked(root)) if files is None else files
    found = CHECKS[name].check(root, src=src, workflows=workflows, files=files)
    allowed = allow.load(root) if allow.ALLOW_FILE in files else {}
    left = [f for f in found if (f.path, f.key) not in allowed]
    return left + ci_coverage.stale_entries(allowed, found) if name == "ci-coverage" else left


def main(argv=None):
    ap = argparse.ArgumentParser(prog="guards", description=__doc__)
    ap.add_argument("check", choices=["all", *CHECKS])
    ap.add_argument("root")
    ap.add_argument("--src", default="", help="space-separated package paths for the AST guards (default: detected)")
    ap.add_argument("--workflows", default=" ".join(ci_coverage.DEFAULT_WORKFLOWS),
                    help="space-separated workflow files that collect the tests")
    ap.add_argument("--repo-visibility", default="public", metavar="VISIBILITY",
                    help="the checked repository's visibility as the host reports it; exactly 'private' turns the "
                         "private-ids guard off (it exists so that a public repository never names private work); "
                         "any other value, and the default, keep it on")
    ap.add_argument("--record", metavar="REASON", help="append every finding to .guards-allow with this reason")
    a = ap.parse_args(argv)
    failed = 0
    files = None
    for name in (CHECKS if a.check == "all" else [a.check]):
        if name == "private-ids" and a.repo_visibility == "private":
            print("guards: private-ids: not run (the repository is private)", file=sys.stderr)
            continue
        t0 = time.perf_counter()
        if files is None:
            files = set(allow.tracked(a.root))
        found = run(name, a.root, a.src.split(), a.workflows.split(), files=files)
        found = sorted(found)
        if a.record and name != "private-ids":            # never baseline a leak
            print(f"guards: {name}: recorded {allow.record(found, a.root, a.record)} entries", file=sys.stderr)
            found = []
        for f in found:
            print(f)
        print(f"guards: {name}: {len(found)} finding(s) in {time.perf_counter() - t0:.2f} s", file=sys.stderr)
        failed += bool(found)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
