"""Private scratch space and generation-scoped mask cleanup. No Blender API."""
from collections import OrderedDict, Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import shutil
import tempfile
import threading
import time

_COUNTS = Counter()
_batches = OrderedDict()
_leases = {}
_SUFFIX = "-CryptoFiner"
_root = Path(tempfile.gettempdir()) / "CryptoFiner-scratch-v1"
_marker = ".cryptofiner-v1"
_payload = {"prefix": r"prefix[0-9_-]*\.exr", "copy": r"graded\.png", "lut": r"bake\.png"}
_dated = r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2}\.[0-9]{2}\.[0-9]{2}(?:-[1-9][0-9]*)?"
_reserved = {}


def _allocate(parent, kind, *, avoid=()):
    """Reserve a human-readable name atomically, including across Blender processes."""
    stamp = time.strftime("%Y-%m-%d-%H.%M.%S")
    number = 0
    while True:
        suffix = f"-{number}" if number else ""
        path = parent / f"{kind}-{stamp}{suffix}{_SUFFIX}"
        if any(os.path.lexists(other / path.name) for other in avoid):
            number += 1
            continue
        try:
            path.mkdir(mode=0o700)
            return path
        except FileExistsError:
            number += 1


def _managed_name(name, kind, legacy):
    return (re.fullmatch(kind + "-" + legacy, name.removesuffix(_SUFFIX)) is not None
            or re.fullmatch(kind + "-" + _dated + _SUFFIX, name) is not None)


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
        if kind not in _payload:
            raise ValueError("Unknown scratch kind")
        self.kind = kind
        _root.mkdir(mode=0o700, exist_ok=True)
        if not _plain(_root, stat.S_ISDIR):
            raise OSError("Unsafe CryptoFiner scratch directory")
        self.name = str(_allocate(_root, kind))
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
            kind = folder.name.partition("-")[0]
            if kind not in _payload or not _managed_name(folder.name, kind, "[a-z0-9_]{8}"):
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
    parent = Path(folder) / "masks"
    parent.mkdir(mode=0o700, exist_ok=True)
    if not _plain(parent, stat.S_ISDIR):
        raise OSError("Unsafe CryptoFiner mask directory")
    path = _allocate(parent, "cf")
    _reserved[path] = path.lstat()
    return path


def _identity(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info,"st_reparse_tag",0):
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _retire(folder, files):
    complete = True
    try:
        if not _plain(folder.parent, stat.S_ISDIR) or not _plain(folder, stat.S_ISDIR):
            return
        for path, stamp in files.items():
            try:
                if stamp and _identity(path) == stamp:
                    path.unlink()
                    _COUNTS["masks_removed"] += 1
                    _COUNTS["mask_bytes_removed"] += stamp[2]
            except FileNotFoundError:
                continue
            except OSError:
                complete = False
                _COUNTS["masks_deferred"] += 1
        try:
            folder.rmdir()  # only when empty, never recursive
        except OSError:
            # Leave any unrelated files or edited masks in place.
            if not any(folder.iterdir()):
                return False
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return complete


def _journal_key(scope, parent):
    # Private metadata only. Never read deletion instructions from a .blend or output.
    project, scene = scope
    # Private temporary renders share an index across restarts. Each live
    # scene still holds a separate lock, including in the same process.
    if project is None:
        project, scene = "", None
    key = json.dumps([os.path.normcase(project), scene, os.path.normcase(str(parent))])
    return hashlib.sha256(key.encode()).hexdigest()


def _journal(scope, parent):
    """Resolve the same private scope across processes without renaming live leases."""
    digest = _journal_key(scope, parent)
    base = _root / "masks"
    for path in (_root, base):
        path.mkdir(mode=0o700, exist_ok=True)
        if not _plain(path, stat.S_ISDIR):
            raise OSError("Unsafe mask journal directory")
    legacy = base / digest
    if os.path.lexists(legacy):
        if not _plain(legacy, stat.S_ISDIR):
            raise OSError("Unsafe legacy mask journal")
        return legacy

    # Serialize only lookup/allocation. Each generation keeps its own OS lease.
    gate = base / ".allocation.lock"
    if os.path.lexists(gate) and not _identity(gate):
        raise OSError("Unsafe mask journal lock")
    with gate.open("a+b") as handle:
        handle.seek(0)
        for attempt in range(101):
            try:
                _lock(handle)
                break
            except OSError:
                if attempt == 100:
                    raise
                time.sleep(.005)
        number = 1
        found = None
        for path in base.iterdir():
            if not re.fullmatch(r"Mask set [0-9]{2,}", path.name):
                continue
            number = max(number, int(path.name[9:]) + 1)
            if not _plain(path, stat.S_ISDIR):
                continue
            marker = path / ".scope"
            # A crash before publication or an unrecognised folder never
            # grants permission to use its records. Bind the key to its name.
            if not os.path.lexists(marker):
                continue
            expected = f"CryptoFiner v1 {path.name}\n{digest}\n".encode()
            stamp = _identity(marker)
            if stamp and stamp[2] == len(expected) and marker.read_bytes() == expected:
                if found is not None:
                    raise OSError("Ambiguous mask journal")
                found = path
        if found is not None:
            return found
        path = base / f"Mask set {number:02d}"
        path.mkdir(mode=0o700)
        with (path / ".scope").open("xb") as marker:
            marker.write(f"CryptoFiner v1 {path.name}\n{digest}\n".encode())
        return path


def _publish(index, folder, files, *, owner=None):
    if not _plain(index, stat.S_ISDIR):
        raise OSError("Unsafe mask journal")
    lease = (index / folder.name).open("x+b")
    try:
        _lock(lease)
        data = {p.name: stamp for p, stamp in files.items()}
        if owner is not None:
            data = {"owner": owner, "files": data}
        lease.write(json.dumps(data).encode())
        lease.flush()
        return lease
    except Exception:
        lease.close()
        raise


def _collect(index, parent, current, protected=()):
    # A live writer keeps its record locked until the next successful generation.
    for record in index.iterdir():
        if record.name == current or not _managed_name(record.name, "cf", "[0-9a-f]{32}"):
            continue
        try:
            if not _identity(record):
                continue
            with record.open("r+b") as lease:
                _lock(lease)
                data = json.load(lease)
                if not isinstance(data, dict) or not data or not all(
                    re.fullmatch(r"[0-9]{3,}_[\w.-]*\.png", name)
                    and isinstance(stamp, list) and len(stamp) == 5
                    and all(type(n) is int for n in stamp)
                    for name, stamp in data.items()
                ):
                    continue
                folder = parent / record.name
                if folder in protected:
                    continue
                if not _retire(folder, {folder / n: tuple(v) for n, v in data.items()}):
                    continue
            record.unlink()
        except (OSError, ValueError):
            continue  # in use, incomplete or unreadable


def _encode(folder, jobs, encode):
    files = {}
    reservation = _reserved.pop(folder, None)
    if reservation is not None:
        if (not _plain(folder.parent, stat.S_ISDIR) or not _plain(folder, stat.S_ISDIR)
                or not os.path.samestat(reservation, folder.lstat()) or any(folder.iterdir())):
            raise FileExistsError(folder)
        if not jobs:
            folder.rmdir()
    elif jobs:
        folder.parent.mkdir(mode=0o700, exist_ok=True)
        folder.mkdir(mode=0o700)
    if jobs:
        try:
            for job in jobs:
                path = Path(job[0])
                if path.parent != folder:
                    raise ValueError("Mask outside its generation")
                if path in files or os.path.lexists(path):
                    raise FileExistsError(path)
                try:
                    encode(*job)
                    files[path] = _identity(path)
                    if not files[path] or not files[path][2]:
                        raise OSError("Empty or invalid mask file")
                except Exception:
                    # The encoder can create a partial PNG before raising.
                    try:
                        files[path] = _identity(path)
                    except OSError:
                        pass
                    raise
        except Exception:
            _retire(folder, files)
            raise
    return files


def _copy_new(dest, source):
    with source.open("rb") as src:
        dst = dest.open("xb")
        try:
            with dst:
                shutil.copyfileobj(src, dst)
        except OSError:
            dest.unlink(missing_ok=True)
            raise


def stage_masks(target, sources):
    """Make an independent generation without retiring anything before Save succeeds."""
    sources = tuple(sources)
    for path in sources:
        if (path.parent.parent.name != "masks"
                or not _managed_name(path.parent.name, "cf", "[0-9a-f]{32}")
                or not re.fullmatch(r"[0-9]{3,}_[\w.-]*\.png", path.name)
                or not _plain(path.parent, stat.S_ISDIR) or not _identity(path)):
            raise ValueError("Unmanaged mask path")
    folder = generation(target)
    jobs = [(folder / path.name, path) for path in sources]
    return folder, _encode(folder, jobs, _copy_new)


def write_batch(scope, folder, jobs, encode):
    """Synchronous counterpart of the staged writer."""
    publish_batch(scope, folder, _encode(folder, jobs, encode))


def publish_batch(scope, folder, files, *, protected=()):
    """Only retire an unpublished generation, never a saved project's files."""
    try:
        commit_masks(scope, folder, files, protected=protected)
    except Exception:
        _retire(folder, files)
        raise


def working_scope(project, scene):
    # Keep unsaved renders out of the saved project's journal, including
    # generations published by earlier versions of the add-on.
    return (project + "\0working", scene)


def protect_masks(project, scene, paths):
    """Detach this live render from automatic cleanup before Blender saves it."""
    folder = paths[0].parent
    index = _journal(working_scope(project, scene), folder.parent)
    owner = (index, scene)
    lease = _leases.get(owner)
    if not lease or Path(lease.name).name != folder.name:
        # A scene can be renamed between rendering and saving.
        for owner, lease in _leases.items():
            if (Path(lease.name).name == folder.name
                    and owner[0] == _journal(working_scope(project, owner[1]), folder.parent)):
                break
        else:
            return None
    if any(p.parent != folder for p in paths):
        raise ValueError("Mixed mask generations")
    lease.seek(0)
    stamps = json.load(lease)
    files = {path: tuple(stamps[path.name]) for path in paths if path.name in stamps}
    if len(files) != len(paths) or any(_identity(p) != stamp for p, stamp in files.items()):
        raise ValueError("Mask changed since the render")
    # Only the private record moves out of the collection namespace. The
    # PNGs keep their paths on Save, even if Blender exits during the save.
    # Invalidate the record while still holding the cross-process lock.
    # Another Blender process may begin a collection as soon as we close.
    lease.seek(0)
    lease.truncate()
    lease.flush()
    _leases.pop(owner).close()
    try:
        Path(lease.name).unlink()
    except OSError:
        _COUNTS["masks_deferred"] += 1
    return folder, files


def commit_masks(scope, folder, files, *, collect=True, protected=()):
    key = (scope, folder.parent)
    if isinstance(scope, tuple) and scope[0] != "":
        index = _journal(scope, folder.parent)
        owner = (index, scope[1])
        try:
            lease = _publish(index, folder, files) if files else None
        except OSError:
            _COUNTS["masks_deferred"] += 1
            raise
        try:
            previous = _leases.pop(owner, None)
            if lease:
                _leases[owner] = lease
            if previous:
                previous.close()
            if collect and index.exists():
                _collect(index, folder.parent, folder.name if files else None, protected)
                if not lease:
                    try:
                        index.rmdir()
                    except OSError:
                        pass  # another scene or pending retry
        except OSError:
            _COUNTS["masks_deferred"] += 1
        return

    old = _batches.pop(key, None)
    if files:
        _batches[key] = (folder, files)
        if len(_batches) > 64:
            _batches.popitem(last=False)  # forget, never purge an inactive scene
    if old and old[0] not in protected:
        _retire(*old)


def release_temp(uid, sources):
    """Only retire the private generation held by this exact live scene."""
    folder = sources[0].parent
    if any(path.parent != folder for path in sources):
        return
    index = _journal((None, uid), folder.parent)
    lease = _leases.get((index, uid))
    if lease and Path(lease.name).name == folder.name:
        commit_masks((None, uid), folder, {})


def transfer_render(files, destination):
    """Move only observed render inputs. Never replace existing project files."""
    destination = Path(destination)
    moved = {}
    for source, stamp in files.items():
        target = destination / source.name
        try:
            if not stamp or _identity(source) != stamp or target.exists():
                continue
            destination.mkdir(exist_ok=True, parents=True)
            if not _plain(destination, stat.S_ISDIR):
                continue
            if os.name == "nt":
                try:
                    source.rename(target)  # Windows refuses existing targets.
                except OSError:
                    pass  # The project can be on another volume.
                else:
                    moved[target] = _identity(target)
                    continue
            _copy_new(target, source)
            if _identity(source) == stamp:
                source.unlink()
                moved[target] = _identity(target)
        except OSError:
            _COUNTS["render_transfers_deferred"] += 1
    return moved


# Render sets are separate from masks. A saved .blend or its backups can
# reference masks indefinitely, so retention never moves or deletes them.
_render_names = {"render.exr", "beauty.png", "beauty_acescct.png"}
_render_leases = {}


def working_folder(root, name):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _plain(root, stat.S_ISDIR):
        raise OSError("Unsafe CryptoFiner working directory")
    folder = root / name
    folder.mkdir(mode=0o700, exist_ok=True)
    if not _plain(folder, stat.S_ISDIR):
        raise OSError("Unsafe CryptoFiner " + name + " directory")
    return folder


def _render_index(root):
    return _journal(("CryptoFiner renders", "v1"), root)


def new_render(root):
    current = working_folder(root, "Current")
    previous = working_folder(root, "Previous")
    return _allocate(current, "Render", avoid=(previous, _render_index(root)))


def _records(root, location, protected, owner):
    """Yield only complete unmodified sets while holding each private lease."""
    parent = root / location
    if not parent.exists() or not _plain(root, stat.S_ISDIR) or not _plain(parent, stat.S_ISDIR):
        return
    index = _render_index(root)
    for record in index.iterdir():
        if not re.fullmatch("Render-" + _dated + _SUFFIX, record.name):
            continue
        folder = parent / record.name
        try:
            if folder in protected or not _plain(folder, stat.S_ISDIR) or not _identity(record):
                continue
            with record.open("r+b") as lease:
                _lock(lease)
                data = json.load(lease)
                if not isinstance(data, dict) or not owner or data.get("owner") != owner:
                    continue
                files = data.get("files")
                if not isinstance(files, dict) or not files or not files.keys() <= _render_names:
                    continue
                if set(p.name for p in folder.iterdir()) != files.keys():
                    continue
                stamps = {folder / name: _identity(folder / name) for name in files}
                if all(stamp and list(stamp) == files[p.name] for p, stamp in stamps.items()):
                    yield folder, stamps, record
        except (OSError, ValueError):
            continue


def render_preview(root, protected, owner):
    return tuple(pair for _, files, _ in _records(Path(root), "Previous", protected, owner)
                 for pair in files.items())


def clear_renders(root, preview, protected, owner):
    """Revalidate the exact confirmed identities, even if a new render finished."""
    confirmed = dict(preview)
    removed = 0
    obsolete = []
    for folder, files, record in _records(Path(root), "Previous", protected, owner):
        if not all(confirmed.get(p) == stamp for p, stamp in files.items()):
            continue
        for path, stamp in files.items():
            if _identity(path) != stamp:
                break
            path.unlink()
            removed += stamp[2]
        else:
            folder.rmdir()
            obsolete.append(record)
    for record in obsolete:
        try:
            record.unlink()
        except OSError:
            _COUNTS["render_cleanup_deferred"] += 1
    return removed


def publish_render(owner, folder, files, keep, protected=()):
    """Rotate only this project and scene's inactive sets after a successful read."""
    root = folder.parent.parent
    index = _render_index(root)
    lease = _publish(index, folder, files, owner=owner)
    old = _render_leases.pop(owner, None)
    _render_leases[owner] = lease
    if old:
        old.close()
    previous = working_folder(root, "Previous")
    for path, _, _ in _records(root, "Current", protected, owner):
        target = previous / path.name
        if not os.path.lexists(target):
            path.rename(target)
    archived = [(record.stat().st_mtime_ns, path, stamps)
                for path, stamps, record in _records(root, "Previous", protected, owner)]
    archived.sort(reverse=True)
    expired = [item for _, _, stamps in archived[max(0, min(2, keep)):] for item in stamps.items()]
    if expired:
        clear_renders(root, expired, protected, owner)


def release_renders():
    for lease in _render_leases.values():
        lease.close()
    _render_leases.clear()


def working_size(root):
    """Count files only within the known layout, never recurse into user folders."""
    root = Path(root)
    if not root.exists() or not _plain(root, stat.S_ISDIR):
        return 0
    total = 0
    for name in ("Current", "Previous", "Photoshop"):
        parent = root / name
        if not parent.exists() or not _plain(parent, stat.S_ISDIR):
            continue
        for folder in parent.iterdir():
            try:
                if not _plain(folder, stat.S_ISDIR):
                    continue
                if name == "Current" and folder.name == "masks":
                    groups = (p for p in folder.iterdir()
                              if _managed_name(p.name, "cf", "[0-9a-f]{32}"))
                elif re.fullmatch(("Job" if name == "Photoshop" else "Render") + "-" +
                                  _dated + _SUFFIX, folder.name):
                    groups = (folder,)
                else:
                    continue
                for group in groups:
                    if _plain(group, stat.S_ISDIR):
                        total += sum(p.lstat().st_size for p in group.iterdir()
                                     if _plain(p, stat.S_ISREG))
            except OSError:
                continue
    return total
