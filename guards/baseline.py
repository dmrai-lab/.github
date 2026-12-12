"""The inherited-findings baseline: ``.guards-baseline`` at the checked repository's root.

One ``<check> <path>:<fingerprint>`` per line, ``#`` lines are comments. The fingerprint is the same
``allow.line_hash(check, text)`` the allow-list uses, so an entry survives the line moving and lapses when the
line's text changes. Like the allow-list, the file is read only when it is tracked, and it is git-added by
whoever writes it. Two identical lines of one file share a fingerprint, so one entry covers all of them.
The private-ids check is never baselined: a leak is not inherited."""
from pathlib import Path

BASELINE_FILE = ".guards-baseline"
NEVER_BASELINED = "private-ids"


def load(root):
    """``{(check, path, fingerprint)}`` from the baseline file; a malformed line is an error."""
    f = Path(root) / BASELINE_FILE
    entries: set = set()
    if not f.exists():
        return entries
    for n, raw in enumerate(f.read_text().splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        check, _, head = raw.strip().partition(" ")
        path, _, key = head.rpartition(":")
        if not (check and path and key):
            raise ValueError(f"{BASELINE_FILE}:{n}: expected '<check> <path>:<fingerprint>'")
        entries.add((check, path, key))
    return entries


def split(check, findings, entries, raw=None):
    """``(new, inherited, stale)`` of ``findings`` against the baseline entries of ``check``: a keyed finding whose
    ``(check, path, fingerprint)`` is baselined is inherited, any other is new. An entry with no matching finding in
    ``raw`` (the unfiltered findings; defaults to ``findings``) is stale."""
    have = {e for e in entries if e[0] == check}
    produced = {(f.check, f.path, f.key) for f in (raw if raw is not None else findings) if f.key}
    new, inherited = [], []
    for f in findings:
        if f.key and (f.check, f.path, f.key) in have:
            inherited.append(f)
        else:
            new.append(f)
    return new, inherited, sorted(have - produced)


def _lines(entries):
    return [f"{check} {path}:{key}\n" for check, path, key in sorted(entries)]


def write(root, findings):
    """Rewrite the baseline file from the keyed ``findings`` (``guards baseline``); returns the entry count."""
    entries = {(f.check, f.path, f.key) for f in findings if f.key}
    with open(Path(root) / BASELINE_FILE, "w") as out:
        out.writelines(_lines(entries))
    return len(entries)


def drop(root, stale):
    """Remove the ``stale`` entries from the file, keeping the others; returns the remaining count."""
    entries = load(root) - set(stale)
    with open(Path(root) / BASELINE_FILE, "w") as out:
        out.writelines(_lines(entries))
    return len(entries)
