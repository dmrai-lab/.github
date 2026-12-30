"""``python -m quality <command>``.

- ``tools``: the pinned install line of the measuring tools.
- ``pr <root> --base <ref>``: measure the tree at ``root`` and the merge base of ``<ref>`` with it, compare, write
  ``quality.json``; exit 1 on a worse gated number once enforcement has started (``quality.ENFORCE_FROM``).
- ``measure <root>``: one measurement, as JSON.
- ``coverage <coverage.json>``: the test run's total against ``coverage_floor``.
- ``digest <quality.json>``: the one-line summary of a ``pr`` run.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import TOOLS, TYPES, assertions, compare, config, coverage, measure


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def _renames(root, base):
    """``{head path: base path}`` of the files git sees as renamed between ``base`` and the working tree."""
    out = {}
    for line in _git(root, "diff", "--name-status", "-M", base).splitlines():
        status, *paths = line.split("\t")
        if status.startswith("R"):
            old, new = paths
            out[new] = old
    return out


def _today(arg):
    return arg if arg else datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def _write_summary(path, lines):
    if path:
        with open(path, "a") as f:
            f.write("\n".join(lines) + "\n")


def cmd_pr(a):
    root = Path(a.root).resolve()
    cfg = config.load(root)
    start = time.perf_counter()
    base_sha = _git(root, "merge-base", a.base, "HEAD").strip()
    head_sha = _git(root, "rev-parse", "HEAD").strip()
    head = measure.measure(root, cfg)
    with tempfile.TemporaryDirectory(prefix="quality-base-") as tmp:
        wt = Path(tmp) / "base"
        _git(root, "worktree", "add", "--detach", "--quiet", str(wt), base_sha)
        try:
            base = measure.measure(wt, cfg)
        finally:
            _git(root, "worktree", "remove", "--force", str(wt))
    renames = _renames(root, base_sha)
    added = set(head["files"]) - set(base["files"]) - set(renames)
    results = compare.compare(base, head, renames, added, cfg.get("accept", {}).get("cycles", ()))
    results += compare.assertion_results(*assertions.check(root, base_sha, config.accepted_assertions(cfg)))
    first_day = config.enforce_from(cfg)
    today = _today(a.today)
    enforced = today >= first_day
    code, lines = compare.verdict(results, enforced)
    repo = a.repo if a.repo else root.name
    line = compare.summary(repo, base, head, results, enforced)
    record = {"version": 1, "repo": repo, "base": base_sha, "head": head_sha, "date": today,
              "enforce_from": first_day, "enforced": enforced, "seconds": round(time.perf_counter() - start, 1),
              "tools": {t: measure.version(t) for t in TOOLS}, "totals": {"base": measure.totals(base),
              "head": measure.totals(head)}, "findings": lines, "summary": line, "head_detail": head}
    Path(a.out).write_text(json.dumps(record, indent=1))
    for x in lines:
        print(x)
    if not enforced and code == 0 and any(x.startswith("would fail") for x in lines):
        print(f"quality: report only until {first_day}: the lines above would fail the check from that day")
    print(line)
    _write_summary(a.summary, ["### Quality", "", line, "", *[f"- {x}" for x in lines]])
    return code


def cmd_coverage(a):
    cfg = config.load(a.root)
    worse, lines = coverage.check(a.file, cfg)
    first_day = config.enforce_from(cfg)
    enforced = _today(a.today) >= first_day
    if worse:
        lines = [("FAIL: " if enforced else "would fail: ") + lines[0], *lines[1:]]
        if not enforced:
            lines.append(f"quality: report only until {first_day}")
    for x in lines:
        print(x)
    _write_summary(a.summary, ["### Coverage", "", *[f"- {x}" for x in lines]])
    return 1 if worse and enforced else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="quality", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tools")
    p = sub.add_parser("pr")
    p.add_argument("root")
    p.add_argument("--base", required=True, help="the ref the pull request goes into (its merge base is measured)")
    p.add_argument("--out", default="quality.json")
    p.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY"))
    p.add_argument("--today", help="YYYY-MM-DD in place of today's date (UTC)")
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "").split("/")[-1])
    m = sub.add_parser("measure")
    m.add_argument("root")
    c = sub.add_parser("coverage")
    c.add_argument("file")
    c.add_argument("--root", default=".")
    c.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY"))
    c.add_argument("--today")
    d = sub.add_parser("digest")
    d.add_argument("file")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "tools":
            print(" ".join(f"{k}=={v}" for k, v in (TOOLS | TYPES).items()))
            return 0
        if a.cmd == "pr":
            return cmd_pr(a)
        if a.cmd == "measure":
            print(json.dumps(measure.measure(Path(a.root), config.load(a.root)), indent=1))
            return 0
        if a.cmd == "coverage":
            return cmd_coverage(a)
        print(json.loads(Path(a.file).read_text())["summary"])
        return 0
    except (measure.ToolMissing, config.ConfigError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", None)
        print(f"quality: {e}" + (f"\n{detail.strip()}" if detail else ""), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
