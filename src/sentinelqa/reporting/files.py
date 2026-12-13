"""Publish report files together, keeping the previous ones if that cannot be done."""

import os
import shutil
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sentinelqa.core.exceptions import ReportRecoveryError


@dataclass
class _Staged:
    target: Path
    new: Path  # the complete new content, gone once it has been moved into place
    old: Path | None = None  # a copy of what the target held before


def write_atomically(files: Mapping[Path, str]) -> None:
    """Publish the files together, restoring the previous ones if that fails.

    All new content and a copy of each existing file are written before anything is replaced.
    Replacing one file is atomic, so no file is ever partial. Replacing several is **not** one
    transaction:

    - a reader can briefly see a mix of old and new files;
    - a process that is killed can leave such a mix, along with temporary and backup files;
    - concurrent writers are not coordinated, so one writer's restore can overwrite another's
      newer file;
    - if restoring fails or is interrupted, the files can stay inconsistent. The backups are then
      kept for recovery by hand.

    An interrupt (`KeyboardInterrupt`, `SystemExit`) is never turned into another error: the other
    files are still restored, then it is raised again, carrying a note that names any file left
    inconsistent and its backup. Without an interrupt that situation is a `ReportRecoveryError`.
    An interrupt at just the wrong moment can lose the note, but not the backups.
    """
    staged: list[_Staged] = []
    keep: set[Path] = set()
    try:
        for target, text in files.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            item = _Staged(target, _claim(target.parent, "tmp"))
            staged.append(item)
            with item.new.open("w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
        for item in staged:
            if item.target.exists():
                item.old = _claim(item.target.parent, "bak")
                shutil.copyfile(item.target, item.old)
        # From the first replacement until the outcome is known, a backup may be the only copy of
        # an earlier report, so none may be cleaned up, whatever interrupts this.
        keep.update(item.old for item in staged if item.old)
        try:
            for item in staged:
                os.replace(item.new, item.target)
        except BaseException as exc:
            failed, interrupt = _restore([item for item in staged if not item.new.exists()])
            keep.intersection_update(item.old for item in failed)
            if not isinstance(exc, Exception):
                interrupt = exc  # the first interrupt is the one that is passed on
            if interrupt is None:
                if failed:
                    raise ReportRecoveryError(_describe(failed)) from exc
                raise
            if failed:
                interrupt.add_note(_describe(failed))
            if interrupt is exc:
                raise
            raise interrupt from exc
        keep.clear()  # everything is published: the earlier content is no longer wanted
    finally:
        for item in staged:
            for leftover in (item.new, item.old):
                if leftover and leftover not in keep:
                    with suppress(OSError):  # never hide the real outcome
                        leftover.unlink(missing_ok=True)


def _claim(directory: Path, suffix: str) -> Path:
    """Create a new empty file under a short random name, never taking an existing one.

    The name is kept shorter than any report's, so that staging cannot exceed a path length
    limit that the report itself respects (260 characters on Windows without long paths).
    """
    for _ in range(100):
        path = directory / f".{uuid4().hex[:8]}.{suffix}"
        try:
            path.open("x").close()
        except FileExistsError:
            continue
        return path
    raise FileExistsError(f"no free temporary file name in {directory}")


def _restore(replaced: list[_Staged]) -> tuple[list[_Staged], BaseException | None]:
    """Put back what each replaced target held, trying every one of them.

    Returns those that could not be, and the first interrupt that arrived meanwhile, which the
    caller must raise.
    """
    failed: list[_Staged] = []
    interrupt: BaseException | None = None
    for item in replaced:
        try:
            if item.old:
                os.replace(item.old, item.target)
            else:
                item.target.unlink(missing_ok=True)
        except BaseException as error:
            if not isinstance(error, Exception):
                interrupt = interrupt or error
            # An interrupt may strike after the work was done: a used backup is a restored file.
            if (item.old or item.target).exists():
                failed.append(item)
    return failed, interrupt


def _describe(failed: list[_Staged]) -> str:
    details = "; ".join(
        f"{item.target} holds the new content, the previous one is saved as {item.old}"
        if item.old
        else f"{item.target} is new and could not be removed"
        for item in failed
    )
    return (
        "publishing the reports failed and they could not all be restored, so they may not "
        f"match each other: {details}"
    )
