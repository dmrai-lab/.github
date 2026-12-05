"""The coverage of a repository's own test run against the ``coverage_floor`` of its ``.quality.toml``.

The test run writes ``coverage.json`` (``pytest --cov=<package> --cov-branch --cov-report=json:coverage.json``, or
``coverage json``); this reads its total. Below the floor is worse; at or above it is not. A total a whole point or
more above the floor is reported with the floor it could be raised to: the floor moves up by a pull request that
says so, never by itself."""
import json
import math
from pathlib import Path


def total(path):
    data = json.loads(Path(path).read_text())
    return float(data["totals"]["percent_covered"])


def check(path, cfg):
    """``(worse, lines)``."""
    if "coverage_floor" not in cfg:
        return False, ["coverage: no coverage_floor in .quality.toml; nothing to hold the total to"]
    floor, got = float(cfg["coverage_floor"]), total(path)
    if got < floor:
        return True, [f"coverage {got:.2f} % is below the floor {floor:g} %"]
    lines = [f"coverage {got:.2f} % (floor {floor:g} %)"]
    if math.floor(got) > floor:
        lines.append(f"report: coverage: the floor could be raised to {math.floor(got)}")
    return False, lines
