"""Report Python runtime and optional tooling availability without modifying the system."""

import importlib.util
import shutil
import sys


def main() -> int:
    print(f"Python: {sys.version.split()[0]}")
    print(f"Executable: {sys.executable}")
    for command in ("git", "docker"):
        print(f"{command}: {shutil.which(command) or 'not found'}")
    for package in ("fastapi", "pydantic", "pytest", "ruff"):
        print(f"{package}: {'available' if importlib.util.find_spec(package) else 'not installed'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
