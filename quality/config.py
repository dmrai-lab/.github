"""``.quality.toml`` at the repository root.

::

    package = ["dmipy_tract"]            # the package directories; detected (a top-level dir with __init__.py) if absent
    coverage_floor = 74                  # percent of the repository's own test run; checked by `quality coverage`
    core = ["dmipy_tract/fibers.py"]     # the modules the nightly mutation run mutates
    enforce_from = "2027-01-04"          # optional: a later first day of enforcement than quality.ENFORCE_FROM
    exclude = ["examples"]               # optional: paths ruff and the duplicate count skip

    [[contract]]
    name = "the reader never imports the writer"
    kind = "forbidden"                   # no module of `from` imports any of `to`, at any depth
    from = "pkg.reader"
    to = ["pkg.writer", "otherpkg"]

    [[contract]]
    name = "numpy core"
    kind = "third-party"                 # module-level imports outside the standard library and the package
    from = "pkg"
    allowed = ["numpy"]
    except = ["pkg.jax"]        # optional, forbidden and third-party: modules the contract does not cover

    [[contract]]
    name = "layers"
    kind = "layers"                      # module level: a layer imports only the layers listed after it
    layers = ["pkg.phantom", "pkg.replay", "pkg.acquisition"]

    [accept]
    cycles = [["pkg.a", "pkg.b"]]        # module-level cycles that are deliberate
"""
import tomllib
from pathlib import Path

from . import ENFORCE_FROM

NAME = ".quality.toml"
KINDS = ("forbidden", "third-party", "layers")


class ConfigError(ValueError):
    pass


def detect_packages(root):
    root = Path(root)
    return sorted(p.parent.name for p in root.glob("*/__init__.py") if p.parent.name not in ("tests", "test"))


def load(root):
    """The configuration of the repository at ``root``, with the package list resolved."""
    path = Path(root) / NAME
    cfg = tomllib.loads(path.read_text()) if path.exists() else {}
    pkg = cfg.get("package")
    if pkg is None:
        pkg = detect_packages(root)
    elif isinstance(pkg, str):
        pkg = [pkg]
    cfg["package"] = list(pkg)
    for c in cfg.get("contract", []):
        if c.get("kind") not in KINDS:
            raise ConfigError(f"{NAME}: contract {c.get('name')!r}: kind must be one of {KINDS}")
        if "name" not in c:
            raise ConfigError(f"{NAME}: every contract needs a name")
    later = cfg.get("enforce_from")
    if later is not None and str(later) < ENFORCE_FROM:
        raise ConfigError(f"{NAME}: enforce_from {later} is before the shared {ENFORCE_FROM}")
    return cfg


def enforce_from(cfg):
    later = cfg.get("enforce_from")
    return ENFORCE_FROM if later is None else str(later)
