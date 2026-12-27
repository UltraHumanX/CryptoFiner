"""Factory-startup Blender integration for project-local mask storage."""
import bpy
import importlib
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import numpy as np

root = Path(sys.argv[-1])
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
ops = addon.ops
files = ops.managed_files


def current():
    it = bpy.context.scene.crypto_color.items[0]
    return Path(bpy.path.abspath(it.mask_file))


with tempfile.TemporaryDirectory(suffix="-CryptoFiner") as tmp, ExitStack() as cleanup:
    cleanup.callback(lambda: [lease.close() for lease in files._leases.values()])
    base = Path(tmp)
    files._root = base / "scratch"
    scene = bpy.context.scene
    item = scene.crypto_color.items.add()
    item.name = "Cube"
    source = files.generation(base)
    mask = source / "000_Cube.png"
    item.mask_file = str(mask)
    files.write_batch((None, scene.session_uid), source, [(mask,)], lambda p: p.write_bytes(b"mask"))
    for name in ("one", "two", "copy"):
        (base / name).mkdir()
    one = str(base / "one" / "scene.blend")
    two = str(base / "two" / "scene.blend")
    copy = str(base / "copy" / "scene.blend")
    ops._save_masks(one)
    staged = base / "one" / item.mask_file[2:]
    assert staged.is_file()
    ops._failed_masks(one)
    assert current() == mask and mask.exists() and not staged.parent.exists()
    beauty = base / "beauty.png"
    beauty.write_bytes(b"reference")
    ops._temporary_render[beauty] = files._identity(beauty)
    ops._mask_source = ops._source_key(scene)
    assert bpy.ops.wm.save_as_mainfile(filepath=one) == {"FINISHED"}
    destination = Path(ops.out_dir(scene.crypto_color))
    assert destination.parent == base / "one" / "CryptoFiner" / "Current"
    assert (destination / "beauty.png").read_bytes() == b"reference"
    assert not beauty.exists()
    beauty.write_bytes(b"other")
    files.transfer_render({beauty: files._identity(beauty)}, destination)
    assert beauty.read_bytes() == b"other" and (destination / "beauty.png").read_bytes() == b"reference"
    first = current()
    assert first.parent.parent == base / "one" / "CryptoFiner" / "Current" / "masks" and first.read_bytes() == b"mask"
    assert not source.exists() and item.mask_file.startswith("//")
    assert bpy.ops.wm.save_as_mainfile(filepath=copy, copy=True) == {"FINISHED"}
    assert current() == first and first.exists()
    assert bpy.ops.wm.save_as_mainfile(filepath=two) == {"FINISHED"}
    second = current()
    assert second.parent.parent == base / "two" / "CryptoFiner" / "Current" / "masks" and first.exists()
    assert bpy.ops.wm.save_as_mainfile(filepath=two) == {"FINISHED"}
    assert current() == second
    for name in (one, two, copy):
        bpy.ops.wm.open_mainfile(filepath=name)
        assert current().parent.parent == Path(name).parent / "CryptoFiner" / "Current" / "masks", current()
        assert current().read_bytes() == b"mask"
    bpy.ops.wm.open_mainfile(filepath=two)
    scene = bpy.context.scene
    item = scene.crypto_color.items[0]

    def render_mask():
        plane = np.ones((8, 8), np.float32)
        mask = dict(name="Cube", mask=plane, window=np.s_[:, :], frame_shape=plane.shape)
        _, jobs = ops._mask_jobs(scene, base, [mask])
        ops.masks_written()
        item.mask_file = str(jobs[0][0])
        return current()

    working = render_mask()
    assert second.exists() and working.is_file()
    ops._save_masks(two)
    ops._failed_masks(two)
    assert current() == working and working.exists() and second.exists()
    latest = render_mask()
    assert second.exists() and latest.exists() and not working.exists()
    assert bpy.ops.wm.save_as_mainfile(filepath=two) == {"FINISHED"}
    assert latest == current() and item.mask_file.startswith("//")
    if Path(two + "1").is_file():
        assert second.read_bytes() == b"mask"
    unsaved = render_mask()
    assert latest != unsaved and latest.exists()
    bpy.ops.wm.open_mainfile(filepath=two)
    assert current() == latest and current().read_bytes().startswith(b"\x89PNG")

addon.unregister()
print("PASS save failure, first save, Save As, Save a Copy, repeated save, unsaved render and reopen")
