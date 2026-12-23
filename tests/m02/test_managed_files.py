"""Run with plain Python. All file operations are confined to a temporary fixture."""
from pathlib import Path
import os
import sys
import subprocess
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import managed_files as files


def encode(path):
    path.write_bytes(b"mask")


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    files._root = root / "scratch"
    masks = root / "masks"
    masks.mkdir()
    foreign = masks / "000_Cube.png"
    foreign.write_bytes(b"artist")
    folder = files.generation(root)
    own, modified, replaced = [folder / f"{i}.png" for i in range(3)]
    files.write_batch(1, folder, [(own,), (modified,), (replaced,)], encode)
    modified.write_bytes(b"user edit")
    foreign_copy = folder / "note.png"
    foreign_copy.write_bytes(b"user")
    foreign_copy.replace(replaced)
    other = files.generation(root)
    files.write_batch(2, other, [(other / "0.png",)], encode)
    failure = files.generation(root)
    try:
        files.write_batch(1, failure, [(failure / "valid.png",), (foreign,)], encode)
        raise AssertionError("Escaped batch")
    except ValueError:
        pass
    assert own.exists() and not failure.exists()
    again = files.generation(root)
    files.write_batch(1, again, [(again / "0.png",)], encode)
    assert not own.exists() and foreign.read_bytes() == b"artist"
    assert modified.read_bytes() == b"user edit" and replaced.read_bytes() == b"user"
    assert (other / "0.png").exists()
    files.write_batch(1, files.generation(root), [], encode)
    assert not again.exists()
    # A previous Blender process rendered the same saved scene.
    project = str(root / "test.blend")
    scope = (project, "Scene")
    previous = files.generation(root)
    script = """
import managed_files as files, sys
from pathlib import Path
files._root = Path(sys.argv[1])
folder = Path(sys.argv[2])
files.write_batch((sys.argv[3], "Scene"), folder,
                  [(folder / "000_Cube.png",), (folder / "001_Artist.png",)],
                  lambda p: p.write_bytes(b"mask"))
"""
    subprocess.run([sys.executable, "-c", script, str(files._root), str(previous), project],
                   cwd=Path(files.__file__).parent, check=True)
    edited = previous / "001_Artist.png"
    edited.write_bytes(b"hand painted")
    def render(key):
        dest = files.generation(root)
        files.write_batch(key, dest, [(dest / "000_Cube.png",)], encode)
        return dest
    separate = render((project, "Other"))
    assert (previous / "000_Cube.png").exists()
    current = render(scope)
    assert not (previous / "000_Cube.png").exists()
    assert edited.read_bytes() == b"hand painted" and separate.exists()
    concurrent = files.generation(root)
    subprocess.run([sys.executable, "-c", script, str(files._root), str(concurrent), project],
                   cwd=Path(files.__file__).parent, check=True)
    assert (current / "000_Cube.png").exists()
    files.write_batch(scope, files.generation(root), [], encode)
    assert not current.exists() and not concurrent.exists()
    files.write_batch((project, "Other"), files.generation(root), [], encode)
    # Two live unsaved scenes must not retire each other's temporary masks.
    first, second = render((None, 17)), render((None, 42))
    assert first.name.endswith("-CryptoFiner") and first.exists() and second.exists()
    previous = files.generation(root)
    subprocess.run([sys.executable, "-c", script.replace("sys.argv[3]", "None"),
                    str(files._root), str(previous)], cwd=Path(files.__file__).parent, check=True)
    assert first.exists() and second.exists() and previous.exists()
    # Simulate Windows temporarily holding an empty generation open.
    original_rmdir = Path.rmdir
    def busy(path):
        if path == first:
            raise PermissionError("in use")
        original_rmdir(path)
    with patch.object(Path, "rmdir", busy):
        replacement = render((None, 17))
    assert first.exists() and not list(first.iterdir()) and not previous.exists()
    assert second.exists() and replacement.exists()
    fresh = render((None, 17))
    assert not first.exists() and not replacement.exists() and second.exists()
    for uid in (17, 42):
        files.write_batch((None, uid), files.generation(root), [], encode)
    assert not fresh.exists() and not second.exists()
    active = files.Scratch("prefix")
    assert Path(active.name).name.endswith("-CryptoFiner")
    folder = Path(active.name)
    (folder / "prefix0001.exr").write_bytes(b"busy")
    old = time.time() - 172800
    os.utime(folder / files._marker, (old, old))
    files.recover()
    assert (folder / "prefix0001.exr").exists()
    active.lease.close()  # simulate crash
    files.recover()
    assert not folder.exists()
    stale = files.Scratch("copy")
    stale.lease.close()
    folder = Path(stale.name)
    (folder / "graded.png").touch()
    files.recover()
    assert folder.exists()
    (folder / "foreign.png").touch()
    os.utime(folder / files._marker, (old, old))
    files.recover()
    assert (folder / "foreign.png").exists() and (folder / "graded.png").exists()
    with files.Scratch("lut") as work:
        (Path(work) / "bake.png").touch()
    assert not Path(work).exists()
    print("PASS masks, ownership, failure, active lease, crash, foreign files", files.diagnostics())
