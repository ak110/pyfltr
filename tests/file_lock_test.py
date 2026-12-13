import os
from pathlib import Path

import pytest

import pyfltr.file_lock


def test_interrupted_acquisition_closes_descriptor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[int] = []

    def interrupt(fd: int) -> None:
        opened.append(fd)
        raise KeyboardInterrupt

    lock = pyfltr.file_lock.FileLock(tmp_path / "test.lock")
    with monkeypatch.context() as patch:
        patch.setattr(pyfltr.file_lock, "_lock", interrupt)
        with pytest.raises(KeyboardInterrupt):
            lock.try_acquire()
    with pytest.raises(OSError):
        os.fstat(opened[0])
