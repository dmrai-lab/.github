"""The quality floor: a pull request may not make a measured number worse than its merge base.

``python -m quality pr <repo-root> --base <ref>`` measures the working tree and the merge base of ``<ref>`` with the
same pinned tools, compares them by the rules of :mod:`quality.compare` and writes ``quality.json``. The coverage of
a repository's own test run is held to the floor of its ``.quality.toml`` by ``python -m quality coverage``.

Standard library only; the measuring tools (ruff, mypy) are installed by the workflow at the versions of ``TOOLS``.
"""

ENFORCE_FROM = "2026-12-12"
"""The first day on which a worse number fails the check. Before it the check reports what would fail and exits 0.
A repository may set a later day in its ``.quality.toml`` (``enforce_from``), never an earlier one."""

TOOLS = {"ruff": "0.17.6", "mypy": "2.4.1"}
"""The pinned versions the workflow installs (``python -m quality tools``). Base and head are measured by the same
versions in one job, so a version bump moves both sides alike and never turns a pull request red."""

TYPES = {"numpy": "2.5.5"}
"""Installed beside the tools for its types alone: without it mypy takes every array for ``Any`` and misses their errors."""

GATE_RULES = ("F", "E9", "PLE", "B006", "B017", "B018", "B023", "B904", "BLE001")
"""The ruff rules a pull request is held to: pyflakes, syntax errors, pylint errors, and the bugbear rules that mark
a likely wrong value or a swallowed error. Style rules are not in the gate."""

TEST_ONLY_EXEMPT = ("F811", "F401")
"""Rules not counted in test files: pytest fixtures are imported and then redefined as arguments."""

MAGIC_RULE = "PLR2004"
"""A bare number in a comparison; counted in package code and reported, never a gate."""
