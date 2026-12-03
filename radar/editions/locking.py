import os
from contextlib import contextmanager

@contextmanager
def exclusive_run(folder):
    # OS releases the lock if Python exits unexpectedly.
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "run.lock").open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another pilot is using this output folder.") from exc
        yield
