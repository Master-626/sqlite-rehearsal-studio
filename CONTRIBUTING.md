# Contributor checkout

Use Python 3.11+ with the standard sqlite3 module, and SQLite 3.35+ for the field-service example. Work in a virtual environment.

```sh
python -m pip install .
python -m unittest discover -s tests -v
python scripts/installed_smoke.py
python -m pip install setuptools==80.9.0 wheel==0.45.1
python scripts/build_wheel.py --out dist
```

The build helper uses two clean package trees, fixed SOURCE_DATE_EPOCH and no network. Bootstrap the pinned build tools first. The final wheel has no runtime package dependencies. The smoke test runs the installed entry points in a fresh temporary working directory and checks expected failures, recovery, repeatability and preservation of the original fixtures.

For a code change, include a synthetic counterexample that fails before it and passes after it. For a protocol change, update validation, the published schema, comparison, tests and both language guides. Keep raw private databases, logs with usernames/paths, credentials and unreviewed third-party SQL out of issues and commits. Please reproduce with synthetic data instead.
