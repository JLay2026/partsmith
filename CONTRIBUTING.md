# Contributing to partsmith

partsmith is a small project with one maintainer. Contributions are welcome
when they fit its scope. This file says what fits, how to work on it, and the
terms your contribution is accepted under. Where it is silent, the
[organisation-wide defaults](https://github.com/JLay2026/.github/blob/main/CONTRIBUTING.md)
apply.

## Before you write code

- **Open an issue first** for anything beyond a small fix. A pull request
  closes or references an issue.
- **Check the scope.** [`ROADMAP.md`](ROADMAP.md) lists the design principles
  and what is deliberately not on the roadmap. Two principles decide most
  proposals:
  - *Small over capable.* Every feature has to justify its line count.
  - *Earn the feature with real demand.* Name the real design or workflow
    that needs it. Speculative features are declined, kindly.
- **REST and MCP stay in parity.** A feature added to one surface is added to
  the other in the same pull request, with a test for each.
- **Security reports do not go in issues.** See [`SECURITY.md`](SECURITY.md).

## Setup

The supported platform is Linux (amd64) with Python 3.12. The CAD stack
(build123d and OpenCascade) is large; you only need it for the tests that
touch geometry.

```bash
git clone https://github.com/JLay2026/partsmith
cd partsmith
python -m venv .venv && . .venv/bin/activate
pip install -c constraints.txt -e ".[dev]"
```

Run the server with `python -m uvicorn src.server:app --port 8123`, or build
the image with `docker compose up -d --build`.

## Tests

| What | Command | Needs |
|---|---|---|
| Lint | `ruff check src/ tests/` | ruff |
| Lightweight unit tests | `pytest tests/test_versioning.py tests/test_bed_fit.py` | no CAD stack |
| Full unit tests | `pytest tests/ --ignore=tests/integration` | the locked set installed |
| Integration | `PARTSMITH_URL=http://127.0.0.1:8123 pytest tests/integration/` | a running container |

CI runs lint, the lightweight tests and the integration suite against an image
built from your commit. All three must pass. A bug fix comes with a test that
fails without it.

## Pull requests

- Branch from `main`; never commit to `main` directly. One logical change per
  pull request.
- Say what changed, how you tested it, and what you left out.
- Add a `CHANGELOG.md` entry under `Unreleased`, with the reason for the
  change, not only the change.
- Dependencies change only together with `constraints.txt`, regenerated with
  the command in that file's header. Explain why the change is needed.
- Workflow changes keep every action pinned by commit, checkouts without
  persisted credentials, and minimal `permissions`.
- The maintainer reviews and merges. Nothing merges itself.
- AI-assisted contributions are welcome. You are responsible for what you
  submit: read it, run it, and be able to explain it.

## Releases

Only the maintainer tags releases. A `vX.Y.Z` tag on `main` that matches the
package version publishes a signed image and a GitHub Release. Contributors
do not bump the version or push tags.

## Licence of contributions

partsmith is released under the [MIT License](LICENSE), copyright the project
owner as stated in that file.

- **Inbound equals outbound.** By submitting a contribution you agree that it
  is licensed under the same MIT License as the rest of the project.
- **You keep the copyright in what you wrote.** You do not assign it. The
  project's existing copyright notice and licence text stay as they are, and
  the MIT terms let the owner and everyone else use, modify, sublicense and
  distribute your contribution as part of partsmith.
- **You confirm you have the right to submit it**: it is your own work, or
  you are allowed to submit it under the MIT License, and it carries no terms
  that conflict with that licence. Do not submit code copied from projects
  under other licences.
- New source files carry the same SPDX header as the existing ones.

## Conduct

Participation is covered by the [Code of Conduct](CODE_OF_CONDUCT.md).
