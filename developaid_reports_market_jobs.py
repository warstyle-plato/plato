"""Kernel slots bound actual market futures across both application workers.

A request deadline cannot release a lease held by a still-running provider
call. No shared ready-market cache is enabled while configuration scope is
unproved. Completed owner jobs remain ordinary private ticket transport.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat

GLOBAL_SLOTS = 2
MAX_RESULT_BYTES = 4 * 1024 * 1024
MAX_RETAINED = 8


def submit(pool, builder, project, root):
    try:
        import fcntl
    except ImportError:
        return None
    root = Path(root).absolute()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root != root.resolve() or not stat.S_ISDIR(root.lstat().st_mode):
        return None
    lease = None
    for slot in range(GLOBAL_SLOTS):
        fd = os.open(root / f'{slot}.lease', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        handle = os.fdopen(fd, 'a+b')
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            handle.close()
            return None
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            continue
        lease = handle
        break
    if lease is None:
        return None
    try:
        future = pool.submit(builder, project)
    except BaseException:
        lease.close()
        raise
    future.add_done_callback(lambda _: lease.close())
    return future
