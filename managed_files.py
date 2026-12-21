"""Private scratch space and generation-scoped mask cleanup. No Blender API."""
from collections import OrderedDict, Counter
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import uuid

_COUNTS = Counter()
_batches = OrderedDict()
_root = Path(tempfile.gettempdir()) / "CryptoFiner-scratch-v1"
_marker = ".cryptofiner-v1"
_payload = {"prefix": r"prefix[0-9_-]*\.exr", "copy": r"graded\.png", "lut": r"bake\.png"}


def diagnostics():
    """Counters only. Never walk the output folder or read image data for reporting."""
    return dict(_COUNTS)


def _plain(path, kind):
    info = path.lstat()
    return kind(info.st_mode) and not getattr(info, "st_reparse_tag", 0)


def _lock(handle):
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _clean(folder, kind):
    for path in folder.iterdir():
        if path.name == _marker:
            continue
        if not re.fullmatch(_payload[kind], path.name) or not _plain(path, stat.S_ISREG):
            return
    for path in folder.iterdir():
        if re.fullmatch(_payload[kind], path.name) and _plain(path, stat.S_ISREG):
            size = path.stat().st_size
            path.unlink()
            _COUNTS["scratch_bytes_removed"] += size
    (folder / _marker).unlink()
    folder.rmdir()


class Scratch:
    """The OS releases the lease even if Blender crashes."""
    def __init__(self, kind):
        self.kind = kind
        _root.mkdir(mode=0o700, exist_ok=True)
        if not _plain(_root, stat.S_ISDIR):
            raise OSError("Unsafe CryptoFiner scratch directory")
        self.name = tempfile.mkdtemp(prefix=kind+"-", dir=_root)
        self.lease = (Path(self.name) / _marker).open("x+b")
        self.lease.write(b"1")
        self.lease.flush()
        self.lease.seek(0)
        _lock(self.lease)

    def cleanup(self):
        if self.lease.closed:
            return
        self.lease.close()
        try:
            folder = Path(self.name)
            if _plain(_root, stat.S_ISDIR) and _plain(folder, stat.S_ISDIR):
                _clean(folder, self.kind)
        except OSError:
            _COUNTS["scratch_deferred"] += 1

    def __enter__(self):
        return self.name

    def __exit__(self, *exc):
        self.cleanup()


def recover():
    """One startup pass over this add-on's private namespace only."""
    try:
        if not _plain(_root, stat.S_ISDIR):
            return
        for folder in _root.iterdir():
            kind, _, token = folder.name.partition("-")
            if kind not in _payload or not re.fullmatch("[a-z0-9_]{8}", token):
                continue
            try:
                if not _plain(folder, stat.S_ISDIR):
                    continue
                marker = folder / _marker
                if not _plain(marker, stat.S_ISREG) or time.time()-marker.stat().st_mtime < 86400:
                    continue
                with marker.open("r+b") as lease:
                    _lock(lease)
                    if lease.read(2) != b"1":
                        continue
                _clean(folder, kind)
            except OSError:
                continue
    except OSError:
        pass


def start_recovery():
    threading.Thread(target=recover, name="CryptoFiner scratch recovery", daemon=True).start()


def generation(folder):
    return Path(folder) / "masks" / ("cf-" + uuid.uuid4().hex)


def _identity(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info,"st_reparse_tag",0):
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _retire(folder, files):
    try:
        if not _plain(folder.parent, stat.S_ISDIR) or not _plain(folder, stat.S_ISDIR):
            return
        for path, stamp in files.items():
            try:
                if stamp and _identity(path) == stamp:
                    path.unlink()
                    _COUNTS["masks_removed"] += 1
                    _COUNTS["mask_bytes_removed"] += stamp[2]
            except OSError:
                _COUNTS["masks_deferred"] += 1
        folder.rmdir()  # only when empty, never recursive
    except OSError:
        pass


def write_batch(scope, folder, jobs, encode):
    """Called serially by the existing PNG writer. Never infer ownership by name."""
    key = (scope, folder.parent)
    files = {}
    if jobs:
        folder.mkdir(mode=0o700)
        try:
            for job in jobs:
                path = Path(job[0])
                if path.parent != folder:
                    raise ValueError("Mask outside its generation")
                encode(*job)
                files[path] = _identity(path)
        except Exception:
            _retire(folder, files)
            raise
    old = _batches.pop(key, None)
    if jobs:
        _batches[key] = (folder, files)
        if len(_batches) > 64:
            _batches.popitem(last=False)  # forget, never purge an inactive scene
    if old:
        _retire(*old)
