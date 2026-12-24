# Development

Set up the environment as described in the [README](../README.md#windows-setup) first.

## Testing and linting

```powershell
.venv\Scripts\python.exe -m pytest --cov
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format --check .
.venv\Scripts\python.exe -m mypy
```

Tests block network connections and never call a model API.

## Build and verify the wheel

`pip install -e .` (see the README) is for development: Python imports the package straight from `src/`. To check that the *built package* works on its own, build a wheel, install it into a clean environment and use it from there:

```powershell
.venv\Scripts\python.exe scripts\verify_wheel.py
.venv\Scripts\python.exe scripts\verify_wheel.py --installed-tests
```

The script builds the wheel from a copy of the sources (with the pinned `setuptools==84.2.1`), creates a fresh virtual environment in a temporary folder outside the repository, and installs the wheel there with `constraints.txt` (not editable). It then runs everything with `python -I` from an empty directory and checks the metadata, that every module is imported from the new environment and not from the checkout, the command line, the database migrations, the offline mock demo and the failure paths. With `--installed-tests` it also runs the repository's tests against the installed wheel, from a copy of `tests/` that has no `src/` directory. The temporary files are removed at the end. `--wheel FILE` verifies an existing wheel instead of building one, and `--keep` keeps the temporary folder.

The same check is available as an opt-in test, off by default because it is slow. It runs the script with `--installed-tests`:

```powershell
$env:SENTINELQA_VERIFY_WHEEL = "1"
.venv\Scripts\python.exe -m pytest tests/integration/test_installed_wheel.py -rP
```

- It also reads the wheel file itself (the "wheel contents" step): the wheel must contain `sentinelqa/py.typed` and `sentinelqa/storage/migrations/script.py.mako`, and have exactly one `RECORD`. Every `RECORD` row must name a file that is in the wheel, with a matching SHA-256 hash and size, and `RECORD` must list itself with empty hash and size fields. A duplicate file, or a file in the wheel that `RECORD` does not list, fails the check. A failure names the file and the mismatch. Signatures are not checked. The checking code has fast tests in `tests/integration/test_installed_wheel.py` that build small wheels and need no network.
- It needs network access to the package index, for the build backend and the dependencies. It needs no API key and makes no model call: the demo uses the mock provider.
- On one Windows machine the script took about 1 minute, and about 5 minutes with `--installed-tests`. These are single measurements, not guarantees.
- To build only a wheel, use a folder outside the repository: `python -m pip wheel --no-deps -w <folder> .`. The build can leave `build/` and `*.egg-info` folders in the repository. Both are ignored by git.
- The `wheel` job in the `tests` workflow runs this check on GitHub: see the [CI gate guide](ci_gates.md#the-wheel-job).

## Run the health endpoint

```powershell
.venv\Scripts\python.exe -m sentinelqa db upgrade
.venv\Scripts\python.exe -m uvicorn sentinelqa.api.main:app --reload
Invoke-RestMethod http://127.0.0.1:8000/health
```

The liveness endpoint does not contact Groq or inspect downstream dependencies.
