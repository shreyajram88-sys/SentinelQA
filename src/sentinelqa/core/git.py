"""Best-effort source revision for run metadata."""

import subprocess


def current_commit() -> str | None:
    """Return the HEAD commit of the working directory, marked if the tree is modified."""

    def git(*arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], capture_output=True, text=True, timeout=10, check=True
        ).stdout.strip()

    try:
        commit = git("rev-parse", "HEAD")
        return f"{commit}-dirty" if git("status", "--porcelain") else commit
    except (OSError, subprocess.SubprocessError):
        return None
