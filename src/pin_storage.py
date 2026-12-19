"""Managed pin bytes on an optional separate filesystem. References stay local."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager, suppress
import errno
import fcntl
import hashlib
import logging
import os
from pathlib import Path
import re
import stat
import uuid


logger = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="pin-storage")
_workers = {}


def configured_path(cfg, config_dir):
    if "pin_dirpath" not in cfg:
        return None
    path = cfg["pin_dirpath"]
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Expected a pin directory path")
    return Path(os.path.abspath(os.path.join(config_dir, os.path.expanduser(path))))


async def io(function, *args):
    # A cancelled request must not release an FD while a filesystem call uses it.
    future = asyncio.get_running_loop().run_in_executor(_pool, function, *args)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        with suppress(Exception):
            await asyncio.shield(future)
        raise


def open_dir(stack, parent, name, *, create=False):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
    fd = os.open(
        name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent
    )
    stack.callback(os.close, fd)
    return fd


def _tag(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def reserve(stage, path, sid, rid):
    # Record the unique destination before creating any bytes, even on disconnect.
    key = uuid.uuid4().hex
    with os.fdopen(
        os.open("blob", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=stage),
        "w",
        encoding="utf-8",
    ) as ref:
        ref.write(f"{_tag(path)}/{sid}/{rid}/{key}")
        ref.flush()
        os.fsync(ref.fileno())
    os.fsync(stage)
    return key


def reference(stack, directory, name, path, *, deleting=False):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    stack.callback(os.close, fd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise ValueError("Invalid pin reference")
    fcntl.flock(fd, (fcntl.LOCK_EX if deleting else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    tag, sid, rid, key = os.read(fd, 1024).decode().split("/")
    if (
        path is None
        or tag != _tag(path)
        or not re.fullmatch(r"[\w-]+", sid)
        or not re.fullmatch(r"[0-9a-f]{32}", rid)
        or not re.fullmatch(r"[0-9a-f]{32}", key)
    ):
        raise ValueError("Invalid pin location")
    return sid, rid, key


def open_blob(stack, path, sid, rid, key, create=False):
    # Never create the configured root: a missing mount must fail closed.
    with ExitStack() as dirs:
        root = open_dir(dirs, None, path)
        session = open_dir(dirs, root, sid, create=create)
        pin = open_dir(dirs, session, rid, create=create)
        flags = (os.O_CREAT | os.O_EXCL | os.O_WRONLY) if create else os.O_RDONLY
        fd = os.open(key, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=pin)
        stack.callback(os.close, fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Invalid pin object")
        return fd


@asynccontextmanager
async def destination(stage, path, sid, rid):
    if path is None:
        fd = os.open(
            "data",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=stage,
        )
        try:
            yield fd
        finally:
            os.close(fd)
        return

    key = reserve(stage, path, sid, rid)
    files = ExitStack()
    try:
        try:
            fd = await io(open_blob, files, path, sid, rid, key, True)
        except FileExistsError:
            # The exclusive create did not give us ownership of this object.
            os.unlink("blob", dir_fd=stage)
            raise
        except FileNotFoundError as exc:
            raise OSError("Pin directory unavailable") from exc
        yield fd
    finally:
        # A delayed error from close must prevent local publication.
        await io(files.close)


def discard(root, publication):
    """Move the reference onto a durable local queue before removing its owner."""
    try:
        os.rename(
            "blob", root / (".pin-discard-" + uuid.uuid4().hex), src_dir_fd=publication
        )
    except FileNotFoundError:
        return
    worker = _workers.get(root.resolve())
    if worker:
        loop, wake = worker
        loop.call_soon_threadsafe(wake.set)
    with ExitStack() as stack:
        os.fsync(open_dir(stack, None, root))
    os.fsync(publication)


def discard_session(root, sid):
    with ExitStack() as stack:
        session = open_dir(stack, None, root / sid)
        try:
            shelf = open_dir(stack, session, ".media")
        except FileNotFoundError:
            return
        for entry in os.listdir(shelf):
            if re.fullmatch(r"(?:\.(?:trash|stage|removed)-)?[a-f0-9]{32}", entry):
                with ExitStack() as pin:
                    discard(root, open_dir(pin, shelf, entry))


def _rmdir(parent, name):
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
            raise


def collect(root, path):
    retry = False
    for marker in root.glob(".pin-discard-*"):
        if not re.fullmatch(r"\.pin-discard-[0-9a-f]{32}", marker.name):
            continue
        try:
            with ExitStack() as stack:
                sid, rid, key = reference(stack, None, marker, path, deleting=True)
                base = open_dir(stack, None, path)
                with suppress(FileNotFoundError):
                    session = open_dir(stack, base, sid)
                    with suppress(FileNotFoundError):
                        pin = open_dir(stack, session, rid)
                        with suppress(FileNotFoundError):
                            os.unlink(key, dir_fd=pin)
                        _rmdir(session, rid)
                    _rmdir(base, sid)
                marker.unlink()
        except BlockingIOError:  # An already-open download still owns this object.
            retry = True
        except (OSError, ValueError):
            logger.warning("Pin cleanup deferred; check pin_dirpath and its mount")
            retry = True
    return retry


async def cleanup_worker(root, path):
    # One recovery pass on startup; only explicit removals or failures wake more work.
    wake = asyncio.Event()
    _workers[root] = (asyncio.get_running_loop(), wake)
    try:
        while True:
            wake.clear()
            if await io(collect, root, path):
                await asyncio.sleep(30)
            else:
                await wake.wait()
    finally:
        _workers.pop(root, None)
