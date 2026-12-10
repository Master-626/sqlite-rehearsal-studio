# Contributor checkout

Use Python 3.11+ with the standard sqlite3 module, and SQLite 3.35+ for the field-service example. Work in a virtual environment.

```sh
python -m pip install setuptools==80.9.0 wheel==0.45.1 ruff==0.14.10 pytest==8.4.2
python -m ruff check .
python -m pytest
python scripts/build_wheel.py --out dist
python -m pip install --force-reinstall --no-index --no-deps --find-links=dist sqlite-rehearsal-studio==0.1.0
python -m unittest discover -s tests -v
python scripts/installed_smoke.py
```

Pytest is configured to import from `src/`, so it works from a fresh checkout before package installation. Keep tests compatible with unittest as well. Both suites use synthetic local inputs and run offline after the development tools are installed.

The build helper uses two clean package trees, fixed SOURCE_DATE_EPOCH and no network. Bootstrap the pinned build tools first. Use a fresh output directory for each build; existing wheels are not overwritten. The final wheel has no runtime package dependencies. The smoke test runs the installed entry points in a fresh temporary working directory and checks expected failures, recovery, repeatability and preservation of the original fixtures.

For a code change, include a synthetic counterexample that fails before it and passes after it. For a protocol change, update validation, the published schema, comparison, tests and both language guides. Keep raw private databases, logs with usernames/paths, credentials and unreviewed third-party SQL out of issues and commits. Please reproduce with synthetic data instead.
