# Contributing to Yamori

Bug reports, ideas and pull requests are all welcome.

- **Bugs and ideas:** open an issue with the bug or idea form.
- **Security problems:** report them privately, as described in [SECURITY.md](SECURITY.md),
  never in a public issue.
- **Code:** open a pull request against `main`. For anything bigger than a small fix, open an
  issue first so we can agree on the approach before you spend time on it.

## Setting up

You need Linux and Python 3.12 or newer. Install the pinned development dependencies into a
virtual environment:

```bash
python -m venv .venv
.venv/bin/python -m pip install --require-hashes --only-binary=:all: --no-deps -r requirements-dev.lock
```

`./run.sh` starts the app from the source tree, and `./run-sandboxed.sh` starts it inside the
bubblewrap sandbox.

## Checks

CI runs these on every pull request, and a pull request can only be merged once they pass.
Run them locally first:

```bash
.venv/bin/python -m ruff check src tests packaging
.venv/bin/python -m ruff format --check src tests packaging
.venv/bin/python -m mypy
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest
```

The code is type-checked with mypy in strict mode and linted with a wide ruff rule set,
including the security rules (`S`). Fix warnings rather than silencing them; when a rule
really doesn't fit, ignore it on that one line and say why in a comment.

## What a pull request needs

- **Tests.** New behaviour comes with tests in `tests/`, and a bug fix comes with a test
  that fails without the fix. Anything that handles data from the network, an export file or
  the user (parsing, links, paths, HTML, images) needs tests for hostile input too.
- **Untrusted input stays in the parser processes.** Anything that parses or decodes data
  from the network or from an export file runs as a task in `src/yamori/isolation/tasks.py`,
  never in the app itself, and the app checks what the task returns before using it. Give a
  new task a warm-up sample: workers lose all file access before they read input, so
  everything a task needs has to be loaded by then.
- **Passing checks.** All of the checks above.
- **Signed commits.** `main` only accepts signed commits. Set up commit signing with
  [SSH or GPG](https://docs.github.com/en/authentication/managing-commit-signature-verification).
- **License headers.** Every source file starts with:

  ```python
  # SPDX-License-Identifier: GPL-3.0-only
  # Copyright (C) 2026 Rylaix
  ```

  By contributing, you agree that your contribution is licensed under GPL-3.0-only, the
  project's license.

- **Dependencies.** Avoid new ones where you can. If one is really needed, add it to
  `pyproject.toml` and regenerate both lock files with hashes:

  ```bash
  uv pip compile pyproject.toml --generate-hashes --universal --python-version 3.12 -o requirements.lock
  uv pip compile pyproject.toml --extra dev --generate-hashes --universal --python-version 3.12 -o requirements-dev.lock
  ```

Pull requests are squash-merged, so the title becomes the commit message on `main`. Keep it
short and say what the change does.

## Releases

Versions follow [Semantic Versioning](https://semver.org/). A release is a signed `vX.Y.Z`
tag whose message holds the release notes. The release workflow builds it, and the
maintainer approves it before it is published. Release notes name any fixed vulnerabilities
and their CVE IDs, if they have any.
