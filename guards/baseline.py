"""The inherited-findings baseline: ``.guards-baseline`` at the checked repository's root.

One ``<check> <path>:<fingerprint> <count>`` per line, ``#`` lines are comments. The fingerprint is the same
``allow.line_hash(check, text)`` the allow-list uses, so an entry survives the line moving and lapses when the
line's text changes. Like the allow-list, the file is read only when it is tracked, and it is git-added by
whoever writes it. Findings with the same fingerprint share an entry and inherit up to its count.
Legacy entries without a count cover one occurrence.
The private-ids check is never baselined: a leak is not inherited."""
from collections import Counter
from pathlib import Path

BASELINE_FILE = ".guards-baseline"
NEVER_BASELINED = "private-ids"


def load(root):
    """``{(check, path, fingerprint): count}`` from the baseline file; a malformed line is an error."""
    f = Path(root) / BASELINE_FILE
    return parse(f.read_text()) if f.exists() else Counter()


def parse(text: str) -> Counter[tuple[str, str, str]]:
    """Read the baseline format from either a checkout or a Git blob."""
    entries: Counter[tuple[str, str, str]] = Counter()
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        check, _, head = raw.strip().partition(" ")
        path, _, tail = head.rpartition(":")
        try:
            key, *count_field = tail.split(maxsplit=1)
            count = int(count_field[0]) if count_field else 1
            if not (check and path and count > 0):
                raise ValueError
        except ValueError:
            raise ValueError(
                f"{BASELINE_FILE}:{n}: expected '<check> <path>:<fingerprint> [positive count]'"
            ) from None
        entries[(check, path, key)] += count
    return entries


def split(check, findings, entries, raw=None):
    """Return new findings, inherited findings and sorted ``(entry, surplus)`` pairs for this check.

    Compare against unfiltered ``raw`` findings for staleness so allow-listed occurrences still count.
    """
    remaining = Counter({entry: count for entry, count in entries.items() if entry[0] == check})
    produced = Counter((f.check, f.path, f.key) for f in (raw if raw is not None else findings) if f.key)
    stale = sorted((remaining - produced).items())
    new, inherited = [], []
    for f in findings:
        entry = (f.check, f.path, f.key)
        if f.key and remaining[entry] > 0:
            inherited.append(f)
            remaining[entry] -= 1
        else:
            new.append(f)
    return new, inherited, stale


def write(root, findings):
    """Rewrite the baseline file from the keyed ``findings`` (``guards baseline``); returns the occurrence count."""
    entries = Counter((f.check, f.path, f.key) for f in findings if f.key)
    with open(Path(root) / BASELINE_FILE, "w") as out:
        for (check, path, key), count in sorted(entries.items()):
            out.write(f"{check} {path}:{key} {count}\n")
    return sum(entries.values())
