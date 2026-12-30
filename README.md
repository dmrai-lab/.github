# .github

Shared CI for the public dmrai-lab repositories, written once and called by each of them: the static guards, the quality floor, and the integration check of the five packages. All three run on free GitHub runners by default; there is no schedule and no paid compute.

The static guards are the package `guards/` (stdlib-only Python, nothing to install) and run in seconds. The integration check is described [below](#the-integration-check).

This repository holds no organisation-wide community files (profile, CONTRIBUTING, SECURITY): they would apply to every repository.

## Calling it

```yaml
# .github/workflows/guards.yml of a repository
name: Guards
on: [push, pull_request]
jobs:
  guards:
    uses: dmrai-lab/.github/.github/workflows/guards.yml@main
    with:
      src: dmipy_fit                                   # package paths for the two AST guards (default: detected)
      workflows: .github/workflows/tests.yml           # files that collect the tests (default shown)
```

The guards run at the commit of the workflow file the caller pins (`@main`, a tag or a SHA). Locally: `python -m guards <check> <repo-root>` from the directory that holds `guards/`, with `<check>` one of the five names below or `all`. Exit status 1, one `file:line: check: reason` line per finding.

In a Git checkout, the guards select files with `git ls-files` and read their working-tree contents. Outside a Git checkout, they announce a fallback to a directory walk.

## The guards

| check | flags |
|---|---|
| `private-ids` | a tracked file naming a project, service, machine or local path outside the public project. Words are stored as sha256 hashes and runtime-joined fragments; a finding names file:line and the pattern index, never the text. No allow-list. |
| `ci-coverage` | a tracked `test_*.py` that no `pytest` invocation in the `workflows` files collects. An invocation collects a file when it names the file, a directory holding it or a glob matching it, or runs without paths (the repository's `testpaths`, else everything); `--ignore` removes it again; `pytest $VAR` counts every path-like token of its workflow file. |
| `test-durations` | a `pytest` or `python -m unittest` invocation of a workflow that does not print its 25 slowest tests, judged by the configuration that effectively applies to it: the ini file pytest discovers from the invocation's paths and `working-directory` (or `-c`), its `addopts` (replaced by a `-o addopts=` on the line), then the line's own options. pytest must end with `--durations=25 --durations-min=1.0` and no `-p no:terminal`; unittest needs `--durations 25` on its line. Collect-only runs are exempt; a script that starts pytest must carry the flags itself; an invocation the guard cannot resolve (`--rootdir`, an option made of a variable, a `defaults` working directory) is a finding that names it. |
| `hidden-defaults` | in package code (not tests): `<expr> or <number>`, `<mapping>.get(<key>, <number>)`, `getattr(x, k, <number>)`. A number standing in for a missing input is how a certified quantity ends up resting on a value nobody stated. |
| `history-wording` | docstrings containing "previously", "no longer", "was replaced", "the old", a sentence-initial "Now", or "used to" with a pronoun subject. A docstring says what a thing is; history belongs in the pull request or issue. |

## Accepting a case

Each repository states its accepted cases in `.guards-allow` at its root, one per line:

```
path/to/module.py:3fa91c07d2 pre-existing, tracked in dmrai-lab/<repo>#<issue>
```

The token after the colon is printed with every finding (`[allow: path:hash]`). It hashes the guard name and the line's text with whitespace collapsed, so an entry survives the line moving and lapses when the line changes. The reason is required. `python -m guards <check> <root> --record "<reason>"` appends every current finding (the one-time accept-list of a repository). Add a new `.guards-allow` file to Git for the guards to apply it. Lines starting with `#` are comments.

## The baseline of inherited findings

A repository can record its inherited findings in `.guards-baseline` at its root. Each line has the form `<check> <path>:<fingerprint> <count>` and uses the same fingerprint the allow-list prints (`[allow: path:hash]`).

```
hidden-defaults path/to/module.py:3fa91c07d2 2
```

`python -m guards baseline <root>` writes the file: it runs every check except `private-ids` (a leak is never baselined) and records the current findings, after the allow-list, so accepted cases are not written. Add the new `.guards-baseline` file to Git for the guards to apply it; like the allow-list, it is read only when tracked. Lines starting with `#` are comments.

Each check inherits up to the recorded count for a matching fingerprint. Findings beyond that count and findings with no entry are new. Only new findings print on stdout and set exit status 1. The per-check summary reads `guards: <check>: <n> new finding(s), <m> inherited in <t> s`.

When fewer occurrences remain than the baseline records, checks report the difference on stderr as `guards: baseline: stale surplus: <check> <path>:<fingerprint> <count>`. If all occurrences disappear, the label is `stale entry`. These reports leave the exit status and baseline file untouched. A legacy entry without a count covers one occurrence. Run `guards baseline` to rewrite the file with the current counts and remove stale entries.

## Repository vocabulary

A tracked `.guards-vocabulary.toml` opts a repository into the `vocabulary` check. For example:

```toml
patterns = ['(?i)obsolete']

[[allow]]
location = "docs/reference.md:12"
fingerprint = "0123456789"
reason = "Title of a cited work"
```

Patterns use Python regular expressions. The guard counts one hit per LF-delimited line of tracked file contents, including binary files. It excludes symlinks, the policy, and `.guards-baseline`. Use the fingerprint printed with a finding to record an allowed sense. Its line number and fingerprint must both match. A stale allowed sense fails the check. The general `.guards-allow` file does not exempt vocabulary findings.

Run `python -m guards vocabulary . --base <target-ref>` to check the tree and compare its vocabulary baseline with the merge base of the target and HEAD. Each entry can keep or lower its count. The first adoption can record lines present in the merge base. For a Git-detected rename, move the affected baseline entries to the destination path and keep or lower their counts. Copies do not inherit counts.

The reusable workflow supplies the pull request target SHA or the push's before SHA. For a first push it uses HEAD's parent if available. A scan without `--base`, such as in a fresh shallow clone, still checks findings, allowed senses, and stale counts against the tracked files. It skips the historical comparison. An explicitly supplied base without a resolvable merge base fails.

## The quality floor

`quality.yml` holds a pull request to the numbers of its merge base: it may not make them worse. One job measures the
pull request's tree and its merge base with the same pinned ruff and mypy (`python -m quality tools`), so a tool
upgrade moves both sides alike, and there is no baseline file to keep: once main is better, every later pull request is
held to the better number. The package is `quality/` (standard library only).

| check | worse, and failing, when |
|---|---|
| ruff, the gate rules (`F`, `E9`, `PLE`, `B006 B017 B018 B023 B904`, `BLE001`; `F811`/`F401` not counted in tests) | a file gains a finding of a rule; a new file starts at zero; a fix in one file buys no room in another |
| mypy `--check-untyped-defs` on the packages (third-party imports not followed, nothing to install) | the total grows, or a new file has an error |
| module-level import cycles | a cycle the base does not have, unless `[accept] cycles` lists it |
| import contracts of `.quality.toml` (`forbidden`: at any depth; `third-party`, `layers`: module level) | a violation the base does not have |
| test assertions in the changed test files (`tests/**`, `test_*.py`, `*_test.py`) | a check is inverted, removed with no replacement, its test deleted or newly skipped, unless `[accept] assertions` lists it |
| duplicated lines (runs of 8 statement lines), bare numbers in comparisons (`PLR2004`, package code) | reported, never failing |
| coverage of the repository's own test run (`.github/actions/coverage`) | the total is below `coverage_floor` |

A test can be made to pass by weakening what it checks instead of fixing the code, so the assertions check
(`quality/assertions.py`) reads each changed test file at the merge base and in the pull request and matches every
function with its namesake on the other side by the AST (a file that does not parse is compared line by line, and the
output says so). It flags a polarity flip (`not in`/`in`, `is not`/`is`, `!=`/`==`, `assert not X`/`assert X`, the
unittest `assertNot…` pairs), an `assert`, `pytest.raises` or `pytest.fail` removed with no replacement in the same
function, a deleted test function, and a new `skip`/`xfail` mark; an added or stricter check is never flagged. Each
finding prints an accept key `<path>::<function>:<hash>` that hashes the checks' text, not their line numbers. A
deliberate change is accepted by listing that key with the reason in `.quality.toml`, reviewed with the pull request:
`[accept]` `assertions = ["tests/test_io.py::test_reads:3fa91c07d2 the reader accepts the empty file since format 2"]`.
An entry without a reason is refused, and the run prints each accepted finding with its reason.

Until `quality.ENFORCE_FROM` (2026-12-12) every worse case prints `would fail` and the job passes. The job writes
`quality.json` (artifact `quality`: both measurements' totals, the findings, the head's detail) and one summary line,
the line the weekly digest takes (`python -m quality digest quality.json`). About one runner-minute: installing the
two tools takes about 10 s, measuring a package of 10,000 lines twice a few seconds.

```yaml
# .github/workflows/quality.yml of a repository
name: Quality
on:
  push:
    branches: [ main ]
  pull_request:
jobs:
  quality:
    uses: dmrai-lab/.github/.github/workflows/quality.yml@main
```

```yaml
# in the repository's test job, on one Python (3.11 or newer): the existing run writes coverage.json
      - run: pytest --cov=<package> --cov-branch --cov-report=json:coverage.json ...
      - uses: dmrai-lab/.github/.github/actions/coverage@main
```

`.quality.toml` at the repository root names the packages, the coverage floor, the core modules of the nightly mutation
run and the import contracts; `quality/config.py` describes every key. Locally: `python -m quality pr <root> --base main`
from the directory that holds `quality/`.

## The integration check

`integration.yml` installs the mains of dmipy-replay, dmipy-sim, dmipy-fit, dmipy-design and dmipy-tract together (editable, from git: the calling repository at its own commit, the other four at main) and runs the smoke set `integration/test_smoke.py` on them. A package's own CI installs its dependencies from PyPI or from a pinned commit; this is where a change in one package meets the current main of the others. The smoke set:

| check | breaks when |
|---|---|
| every module of the five imports, every name of an `__all__` exists, every `dmipy_*` import statement in the shipped code (function bodies included) names a module and names that exist | one package moves a module or a name another still imports |
| dmipy-sim walks a cylinder (400 walkers), builds a replay pack and writes it; dmipy-replay's reader reads the file and replays it, along the axis within the standard error of the closed form | the reader refuses what the producer writes, or the two disagree on the signal |
| dmipy-fit's `MonteCarloReplay` equals the pack's own replay at a pose | the fit's replay model and the reader part |
| dmipy-design's `certify` certifies the pack against a scanner class | the certificate and the pack's fidelity terms part |
| dmipy-tract tracks a constructed FOD field and writes the `.tck` through dmipy-sim | tract and the SH basis or the file writer part |

CPU only: about 40 s of runner time in all, of which the installs are about 20 s and the tests about 10 s. The mains name releases of each other that PyPI does not hold yet, so the five are installed with `--no-deps` and `integration/requirements.py` prints the third-party requirements of the checkouts for the rest.

```yaml
# .github/workflows/integration.yml of a package repository
name: Integration
on:
  push:
    branches: [ main ]
  pull_request:
  repository_dispatch:
    types: [ dmrai-main-changed ]            # a dependency's main changed
jobs:
  integration:
    uses: dmrai-lab/.github/.github/workflows/integration.yml@main
    with:
      notify: dmipy-fit dmipy-design         # told on a push to main
    secrets:
      DMRAI_DISPATCH_TOKEN: ${{ secrets.DMRAI_DISPATCH_TOKEN }}
```

A push to main sends each repository of `notify` a `repository_dispatch` event `dmrai-main-changed`, and that repository runs the check at its main. The default `GITHUB_TOKEN` cannot dispatch to another repository: the secret `DMRAI_DISPATCH_TOKEN` is a fine-grained token (resource owner dmrai-lab, the notified repositories, permission Contents: read and write). Without it the notice is skipped and the run says so; the caller's own push and pull-request runs need no secret.

The smoke set is read from the `ref` input (default `main`) of this repository; a workflow called from here passes its own commit.

The other packages are at the branch `others` (`main`, the default, or `dev`; a package whose repository has no `dev` branch is at `main`), or at the exact commits of `pins`, a JSON object such as `{"dmipy-replay": "<40 lowercase hexadecimal digits>"}`. A pin wins over `others`. A pin that names the calling repository must equal the commit it is checked out at, or the run fails. `integration/refs.py` prints the ref of each package, and the job log shows one line `integration: <name> <ref> <commit>` per package. Both inputs need a smoke set (`ref`) that holds `integration/refs.py`: with a `ref` older than that file only the defaults run, and any other value of `others` or `pins` fails the job.

The smoke set is the contract between the packages: a deliberate change to an API it uses changes `integration/test_smoke.py` here in the same sitting, and the pull request that makes the change shows the check red until it does.

## Tests

`python -m pytest tests` (fixtures for each guard).

## Licence

Dual-licensed as the other code repositories: see `LICENSING.md`.
