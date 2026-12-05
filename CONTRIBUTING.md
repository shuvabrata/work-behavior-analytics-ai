# Contributing

Thanks for your interest in Work Behavior Analytics. Issues and pull requests are welcome.

## Getting set up

Follow [`DEVELOPER_QUICK_START.md`](DEVELOPER_QUICK_START.md) to create a virtual environment, install dependencies, and configure `.env`. Code lives in `src/` but is imported as top-level packages, so commands that import application code need `PYTHONPATH=src`.

## What to contribute

- **A new connector** — the framework's most valuable extension. Write a producer that emits the `ActivitySignal` contract; see [`docs/design/producer-development-guide.md`](docs/design/producer-development-guide.md).
- **A new analytics query** — add a YAML file to [`queries_catalog/`](queries_catalog/README.md).
- **Bug fixes and features** — check the issue tracker first, and open an issue to discuss anything sizable before writing code.
- **Documentation** — improvements to the guides and design documents are as welcome as code.

## The gates a change must pass

Every pull request runs the same checks in CI, and all of them must pass:

```bash
pytest -q -m unit tests --cov=src
mypy src/
pylint src
bandit -c .bandit.yml -r src/ -lll
flake8
```

`mypy` runs in strict mode and requires full type annotations on every new function. `pylint` must stay at a perfect score. If you change the `ActivitySignal` models, regenerate the spec and commit it in the same change:

```bash
PYTHONPATH=src python scripts/generate_signal_activity_spec.py
```

Tests use markers (`unit`, `integration`, `server`, `neo4j`, `rabbitmq`, `elasticsearch`); an unmarked test is silently skipped by the unit run, so always add the marker.

## Pull requests

- Keep each pull request focused on one change.
- Write commit messages as plain imperative sentences.
- Describe what the change does and how you verified it.

## Code of conduct

Participation is governed by [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## License

By contributing, you agree that your contributions are licensed under the [Apache 2.0 License](LICENSE).
