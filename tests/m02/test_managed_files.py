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
    # Concurrent launches resolve the same scope before any lease is published.
    lookup = """
import managed_files as files, sys
from pathlib import Path
files._root = Path(sys.argv[1])
print(files._journal(("parallel.blend", "Scene"), Path(sys.argv[2])).name)
"""
    children = [subprocess.Popen([sys.executable, "-B", "-c", lookup, str(files._root), str(masks)],
                                 cwd=Path(files.__file__).parent, stdout=subprocess.PIPE, text=True)
                for _ in range(4)]
    results = [child.communicate(timeout=10)[0].strip() for child in children]
    assert all(child.returncode == 0 for child in children) and results == ["Mask set 01"] * 4
    scope = ("parallel.blend", "Scene")
    index = files._journal(scope, masks)
    assert index.name == "Mask set 01" and files._journal_key(scope, masks) in (index / ".scope").read_text()
    assert files._journal(("parallel.blend", "Other"), masks).name == "Mask set 02"
    assert files._journal(scope, root / "elsewhere") != index
    assert files._journal((None, 42), masks) == files._journal((None, 43), masks)
    assert files._journal(files.working_scope(*scope), masks) != index
    # An unrelated or interrupted allocation never gains ownership by its name.
    orphan = index.parent / "Mask set 06"
    orphan.mkdir()
    (orphan / ".scope").write_bytes((index / ".scope").read_bytes())
    assert files._journal(scope, masks) == index
    assert files._journal(("another.blend", "Scene"), masks).name == "Mask set 07"
    legacy_scope = ("previous.blend", "Scene")
    old_index = index.parent / files._journal_key(legacy_scope, masks)
    old_index.mkdir()
    assert files._journal(legacy_scope, masks) == old_index
    stamp = "2026-12-26-12.48.32"
    with patch.object(files.time, "strftime", return_value=stamp):
        occupied = masks / f"cf-{stamp}-CryptoFiner"
        occupied.mkdir()
        (occupied / "artist.txt").touch()
        a, b = files.generation(root), files.generation(root)
        assert a.name == f"cf-{stamp}-1-CryptoFiner" and b.name == f"cf-{stamp}-2-CryptoFiner"
        files.write_batch(0, a, [], encode)
        files.write_batch(0, b, [], encode)
        assert not a.exists() and not b.exists() and (occupied / "artist.txt").exists()
        pending = files.generation(root)
        pending.rename(masks / "moved")
        pending.mkdir()
        try:
            files.write_batch(0, pending, [(pending / "000_Cube.png",)], encode)
            raise AssertionError("Replaced generation accepted")
        except FileExistsError:
            pass
        assert pending.is_dir() and not list(pending.iterdir())
        assert not files._managed_name(f"cf-{stamp}", "cf", "[0-9a-f]{32}")
        with files.Scratch("copy") as one, files.Scratch("copy") as two:
            assert Path(one).name == f"copy-{stamp}-CryptoFiner"
            assert Path(two).name == f"copy-{stamp}-1-CryptoFiner"
    for suffix in ("", "-CryptoFiner"):
        legacy = masks / ("cf-" + "a"*32 + suffix)
        source = legacy / "000_Cube.png"
        files.write_batch((str(root / "old.blend"), "Scene"), legacy, [(source,)], encode)
        staged, stamps = files.stage_masks(root, [source])
        assert (staged / source.name).read_bytes() == b"mask"
        files._retire(staged, stamps)
        files.write_batch((str(root / "old.blend"), "Scene"), files.generation(root), [], encode)
        assert not legacy.exists()
        scratch = files._root / ("prefix-1234_abz" + suffix)
        scratch.mkdir()
        (scratch / files._marker).write_bytes(b"1")
        (scratch / "prefix0001.exr").touch()
        os.utime(scratch / files._marker, (1, 1))
        files.recover()
        assert not scratch.exists()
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
    script = """
import managed_files as files, sys
from pathlib import Path
files._root = Path(sys.argv[1])
folder = files.generation(Path(sys.argv[2]))
files.write_batch((sys.argv[3], "Scene"), folder,
                  [(folder / "000_Cube.png",), (folder / "001_Artist.png",)],
                  lambda p: p.write_bytes(b"mask"))
print(folder.name)
"""
    def other_process(code=script):
        name = subprocess.check_output([sys.executable, "-B", "-c", code, str(files._root), str(root), project],
                                       cwd=Path(files.__file__).parent, text=True)
        return masks / name.strip()
    previous = other_process()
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
    concurrent = other_process()
    assert (current / "000_Cube.png").exists()
    files.write_batch(scope, files.generation(root), [], encode)
    assert not current.exists() and not concurrent.exists()
    files.write_batch((project, "Other"), files.generation(root), [], encode)
    # Two live unsaved scenes must not retire each other's temporary masks.
    first, second = render((None, 17)), render((None, 42))
    assert first.name.endswith("-CryptoFiner") and first.exists() and second.exists()
    previous = other_process(script.replace("sys.argv[3]", "None"))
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
