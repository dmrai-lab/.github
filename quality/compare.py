"""Head against merge base. A check *fails* when the head is worse; duplicates and bare numbers are only reported.

- ruff (the gate rules): per file and rule. A file may not gain a finding of a rule; a new file starts at zero.
  A finding fixed in one file buys no room in another.
- mypy (``--check-untyped-defs``): the package total may not grow, and a new file has no error.
- imports: no module-level cycle that the base does not have (unless accepted in ``.quality.toml``), and no
  contract with a violation the base does not have.
- assertions: no test check flipped, removed without replacement, deleted or newly skipped
  (:mod:`quality.assertions`), unless accepted in ``.quality.toml``.
"""
from collections import Counter
from dataclasses import dataclass, field

from .measure import totals

GATED = ("ruff", "mypy", "imports", "assertions")


@dataclass
class Result:
    check: str
    worse: list = field(default_factory=list)       # one line per way the head is worse
    note: str = ""

    @property
    def gated(self):
        return self.check in GATED


def compare(base, head, renames, added, accept_cycles=()):
    """The results of the head measurement against the base one. ``renames`` maps a head path to its base path;
    ``added`` is the set of head paths the base does not have."""
    out = []
    r = Result("ruff")
    for f, rules in head["ruff"].items():
        before = Counter() if f in added else Counter(base["ruff"].get(renames.get(f, f), {}))
        for rule, n in sorted(rules.items()):
            was = before[rule]                      # a rule the base file does not have: zero findings
            if n > was:
                r.worse.append(f"{f}: {rule} {was} -> {n}")
    out.append(r)

    m = Result("mypy")
    hb, hh = sum(base["mypy"].values()), sum(head["mypy"].values())
    if hh > hb:
        m.worse.append(f"package total {hb} -> {hh}")
    for f, n in head["mypy"].items():
        if f in added and n:
            m.worse.append(f"{f}: new file with {n} error(s)")
    out.append(m)

    i = Result("imports")
    accepted = {tuple(sorted(c)) for c in accept_cycles}
    base_cycles = {tuple(c) for c in base["imports"]["cycles"]}
    for c in head["imports"]["cycles"]:
        if tuple(c) not in base_cycles and tuple(c) not in accepted:
            i.worse.append("new module-level cycle: " + " <-> ".join(c))
    for name, violations in head["imports"]["contracts"].items():
        broken_before = set(base["imports"]["contracts"].get(name, []))
        for v in violations:
            if v not in broken_before:
                i.worse.append(f"contract {name!r} broken: {v}")
    out.append(i)

    tb, th = totals(base), totals(head)
    for key in ("duplicates", "magic"):
        res = Result(key, note=f"{tb[key]} -> {th[key]}")
        if th[key] > tb[key]:
            res.worse.append(f"{key} {tb[key]} -> {th[key]} (reported, not a gate)")
        out.append(res)
    return out


def assertion_results(flagged, accepted, notes):
    """The gated result of :func:`quality.assertions.check`, and the reported lines: each accepted finding with its
    reason, and each file compared as text."""
    return [Result("assertions", [str(f) for f in flagged]),
            Result("assertions accepted", [f"{f} ({reason})" for f, reason in accepted]),
            Result("assertions parse", list(notes))]


def verdict(results, enforced):
    """``(exit code, lines)``. Before enforcement a gated worse number prints ``would fail`` and exits 0."""
    lines, failed = [], False
    for res in results:
        for w in res.worse:
            if res.gated:
                failed = True
                lines.append(f"{'FAIL' if enforced else 'would fail'}: {res.check}: {w}")
            else:
                lines.append(f"report: {res.check}: {w}")
    return (1 if failed and enforced else 0), lines


def summary(repo, base, head, results, enforced):
    """The one line the weekly digest takes."""
    tb, th = totals(base), totals(head)
    d = lambda k: f"{th[k]} ({th[k] - tb[k]:+d})"
    worse = [r.check for r in results if r.worse and r.gated]
    state = "ok" if not worse else ("FAIL " if enforced else "would fail ") + ", ".join(worse)
    return (f"{repo}: gate {d('gate')}, mypy {d('mypy')}, module cycles {d('cycles')}, contracts "
            f"{th['contracts_kept']}/{th['contracts']} kept, duplicate lines {d('duplicates')}, magic {d('magic')}; {state}")
