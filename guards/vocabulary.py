"""One finding per matching line in tracked files, configured in .guards-vocabulary.toml."""
import io
import os
import re
import subprocess
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from . import allow, baseline

CHECK = "vocabulary"
CONFIG = ".guards-vocabulary.toml"
CONTROL_FILES = {CONFIG, baseline.BASELINE_FILE}
Entry = tuple[str, str, str]
Location = tuple[str, int]


class Policy(NamedTuple):
    patterns: tuple[re.Pattern[str], ...]
    senses: dict[Location, str]


def _load(root: str) -> Policy:
    data = tomllib.loads((Path(root) / CONFIG).read_text(encoding="utf-8"))
    patterns = data.get("patterns")
    if not isinstance(patterns, list) or not patterns or not all(isinstance(p, str) and p for p in patterns):
        raise ValueError(f"{CONFIG}: expected a nonempty array of regex strings in patterns")
    # Compile individually so inline flags and capturing groups are local to each pattern.
    compiled = [re.compile(pattern) for pattern in patterns]
    senses: dict[Location, str] = {}
    allowed = data.get("allow", [])
    if not isinstance(allowed, list):
        raise ValueError(f"{CONFIG}: expected allowed senses as [[allow]] tables")
    for sense in allowed:
        if not isinstance(sense, dict) or not all(isinstance(sense.get(k), str)
                                                 for k in ("location", "reason", "fingerprint")):
            raise ValueError(f"{CONFIG}: each allowed sense needs a location, reason and fingerprint")
        path, sep, line = sense["location"].rpartition(":")
        reason = sense["reason"]
        fingerprint = sense["fingerprint"]
        if (not sep or not path or PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts
                or path in CONTROL_FILES or not line.isascii() or not line.isdecimal() or int(line) < 1
                or not reason.strip()
                or not re.fullmatch(r"[a-f0-9]{10}", fingerprint)):
            raise ValueError(f"{CONFIG}: invalid allowed sense {sense!r}")
        location = path, int(line)
        if location in senses:
            raise ValueError(f"{CONFIG}: duplicate allowed sense {path}:{line}")
        senses[location] = fingerprint
    return Policy(tuple(compiled), senses)


def _scan(path: str, lines: Iterable[bytes], policy: Policy) -> Iterable[allow.Finding]:
    for number, content in enumerate(lines, 1):
        line = content.decode("utf-8", errors="backslashreplace").removesuffix("\n").removesuffix("\r")
        if any(pattern.search(line) for pattern in policy.patterns):
            yield allow.Finding(CHECK, path, number, "forbidden vocabulary", allow.line_hash(CHECK, line))


def check(root: str, *, files: set[str], **_) -> list[allow.Finding]:
    if CONFIG not in files:
        return []
    policy = _load(root)
    findings = []
    used = set()
    for path in files - CONTROL_FILES:
        source = Path(root) / path
        if source.is_symlink():
            continue
        with source.open("rb") as stream:
            for finding in _scan(path, stream, policy):
                location = path, finding.line
                if policy.senses.get(location) == finding.key:
                    used.add(location)
                else:
                    findings.append(finding)
    for path, number in policy.senses.keys() - used:
        findings.append(allow.Finding(CHECK, path, number, "stale allowed sense"))
    return findings


def _git(root: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, check=check)


def _renames(root: str, base: str) -> dict[str, str]:
    fields = _git(root, "diff", "-z", "--name-status", "-M", "--diff-filter=R", base, "--").stdout.split(b"\0")
    return {os.fsdecode(old): os.fsdecode(new) for old, new in zip(fields[1::3], fields[2::3])}


def _bootstrap(root: str, base: str, paths: set[str], policy: Policy) -> Counter[Entry]:
    """First adoption can record matching lines already present in the merge base."""
    historical: Counter[Entry] = Counter()
    for path in paths - CONTROL_FILES:
        blob = _git(root, "show", f"{base}:{path}", check=False)
        if blob.returncode == 0:
            historical.update((CHECK, path, finding.key) for finding in _scan(path, io.BytesIO(blob.stdout), policy))
    return historical


def ratchet(root: str, target: str, files: set[str], entries: Mapping[Entry, int]) -> list[allow.Finding]:
    current = Counter({entry: count for entry, count in entries.items() if entry[0] == CHECK})
    base = ""
    if target:
        result = _git(root, "merge-base", "--", target, "HEAD", check=False)
        if result.returncode:
            raise ValueError(f"cannot resolve merge base for {target!r}: {result.stderr.decode().strip()}")
        base = result.stdout.decode().strip()
    had_policy = bool(base and _git(root, "cat-file", "-e", f"{base}:{CONFIG}", check=False).returncode == 0)
    if CONFIG not in files:
        if current or had_policy:
            return [allow.Finding(CHECK, CONFIG, 1, "missing vocabulary policy")]
        return []
    if not base:
        return []
    renames = _renames(root, base)
    if had_policy:
        result = _git(root, "show", f"{base}:{baseline.BASELINE_FILE}", check=False)
        old = baseline.parse(result.stdout.decode()) if result.returncode == 0 else Counter()
    else:
        former_paths = {new: old for old, new in renames.items()}
        paths = {former_paths.get(path, path) for _, path, _ in current}
        old = _bootstrap(root, base, paths, _load(root))
    permitted: Counter[Entry] = Counter()
    for (name, path, key), count in old.items():
        if name == CHECK:
            permitted[name, renames.get(path, path), key] += count
    return [
        allow.Finding(CHECK, baseline.BASELINE_FILE, 1, f"baseline grew by {growth} for {path}:{key}")
        for (_, path, key), growth in sorted((current - permitted).items())
    ]
