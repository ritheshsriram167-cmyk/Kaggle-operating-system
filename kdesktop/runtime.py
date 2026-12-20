"""Guardrails and process coordination shared by CLI and supervisor."""
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from .storage import KAGGLE, OUTPUT, private_dir

RUNTIME = Path("/tmp/kaggle-xfce-0")


def require_kaggle():
    if (sys.platform != "linux" or os.environ.get("KAGGLE_KERNEL_RUN_TYPE") != "Interactive"
            or not KAGGLE.is_dir() or not OUTPUT.is_dir() or os.geteuid() != 0):
        raise RuntimeError(
            "Requires an interactive Kaggle Linux notebook with root package access. "
            "No setup is performed locally or in a batch run."
        )
    os.umask(0o077)
    return private_dir(RUNTIME)


@contextmanager
def lock(file):
    import fcntl
    with file.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def running(runtime):
    with lock(runtime / "live.lock") as acquired:
        return not acquired
