"""Factory-startup Blender, -- <add-on directory>. No external applications."""
from contextlib import ExitStack
import importlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np

root = Path(sys.argv[-1]).resolve()
sys.path.insert(0, str(root.parent))
cf = importlib.import_module(root.name)
cf.register()
ops, presets, tokens = cf.ops, cf.presets, cf.tokens
files = ops.managed_files
scene = bpy.context.scene
st = scene.crypto_color


def apply(kind, data, valid=True):
    path = Path(presets.path_of(kind, "test"))
    presets._write(path, data)
    try:
        result = bpy.ops.crypto_color.apply_preset(kind=kind, name="test")
    except RuntimeError as exc:
        assert not valid and "Invalid preset" in str(exc), exc
    else:
        assert valid and result == {"FINISHED"}, result


def texture(folder, color):
    folder.mkdir()
    path = folder / "stamp.png"
    image = bpy.data.images.new(folder.name, width=2, height=2)
    image.pixels[:] = color * 4
    image.filepath_raw = str(path)
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)
    return path


def check_presets(folder):
    st.g_exposure = .25
    layer = st.layers.add()
    layer.label = "Keep"
    layer.paint = "SOLID"
    look = presets._plain(presets._look_values(st))
    for bad in ({"layers": [{"paint": "INVALID"}]}, {"grad1": {"stops": [{}]}},
                {"curves": "[[]]"}, {"out_dir": "unrelated"}, {"g_exposure": float("inf")}):
        data = {"g_exposure": 1.5, **bad}
        if bad.get("g_exposure"):
            # JSON from an external editor can contain an overflowing number.
            Path(presets.path_of("LOOK", "test")).write_text('{"g_exposure": 1e500}')
            try:
                bpy.ops.crypto_color.apply_preset(kind="LOOK", name="test")
                raise AssertionError("Infinite exposure accepted")
            except RuntimeError as exc:
                assert "Invalid preset" in str(exc)
        else:
            apply("LOOK", data, False)
        assert presets._plain(presets._look_values(st)) == look and st.look == ""
    apply("LOOK", look)
    assert st.look == "test" and st.layers[0].label == "Keep"
    with patch.object(cf.grade, "sync", side_effect=[RuntimeError("forced sync failure"), None]):
        apply("LOOK", {"g_exposure": 2., "layers": []}, False)
    assert presets._plain(presets._look_values(st)) == look and st.look == "test"
    old = Path(presets.path_of("LOOK", "test"))
    original = old.read_bytes()

    def fail(_data, stream, **kwargs):
        stream.write('{"g_')
        raise OSError("forced write failure")

    for failure in (patch.object(json, "dump", fail),
                    patch.object(presets.os, "replace", side_effect=OSError("locked"))):
        with failure:
            try:
                presets._write(old, {"g_exposure": 1.5})
                raise AssertionError("Write failure lost")
            except OSError:
                pass
        assert old.read_bytes() == original and list(old.parent.iterdir()) == [old]

    a = texture(folder / "A", [1, 0, 0, 1])
    b = texture(folder / "B", [0, 0, 1, 1])
    other = bpy.data.images.load(str(b))
    ref = {"paint": "IMAGE", "image_path": str(a), "image_name": other.name}
    apply("LOOK", {"layers": [ref]})
    assert st.layers[0].image != other and st.layers[0].image.pixels[0] == 1.
    apply("LOOK", {"layers": [dict(ref, image_path=str(folder / "missing.png"))]}, False)
    assert Path(st.layers[0].image.filepath) == a
    for name in ("One", "Two"):
        item = st.items.add()
        item.name, item.exposure, item.marked = name, .75, True
        item.layers.add().label = name
    recipe = presets._plain(presets._recipe_values(st.items[0]))
    setter = ops._set_mask_values

    def fail_second(item, values):
        setter(item, values)
        if item.name == "Two" and "recipe" not in values:
            raise RuntimeError("forced assignment failure")

    with patch.object(ops, "_set_mask_values", fail_second):
        apply("RECIPE", dict(recipe, exposure=2.), False)
    assert all(it.exposure == .75 and it.layers[0].label == it.name and it.marked
               and not it.recipe for it in st.items)
    apply("RECIPE", dict(recipe, exposure=2.))
    assert all(it.exposure == 2. and it.recipe == "test" and not it.marked for it in st.items)
    assert not cf.props.muted


def check_writes(folder):
    def partial(path, *_):
        Path(path).write_bytes(b"partial")
        raise OSError("incomplete PNG")

    a = np.ones((8, 8), np.float32)
    scope = (str(folder / "project.blend"), "Scene")
    first = files.generation(folder)
    old = first / "000_One.png"
    files.write_batch(scope, first, [(old,)], lambda p: p.write_bytes(b"original"))
    for fault in (patch.object(ops.crypto, "write_png", partial),
                  patch.object(files, "_publish", side_effect=OSError("journal unavailable"))):
        generation = files.generation(folder)
        with fault:
            ops._write_masks(scope, generation, [(generation / old.name, a, np.s_[:, :], a.shape)])
            try:
                ops.masks_written()
                raise AssertionError("Worker error was lost")
            except OSError as exc:
                assert str(exc) in ("incomplete PNG", "journal unavailable")
        assert not generation.exists() and old.read_bytes() == b"original"
    generation = files.generation(folder)
    batch = ops._write_masks(scope, generation, [(generation / old.name, a, np.s_[:, :], a.shape)], staged=True)
    ops.masks_written(batch, discard=True)
    assert not generation.exists() and old.exists()


def check_tokens():
    second = bpy.data.scenes.new("Second")
    second.view_layers[0].name = "SecondLayer"
    assert tokens.resolve("$take-$pass-$userpass", second) == "Second-SecondLayer-SecondLayer"
    path = "//output/$take/$frame"
    scene.render.filepath = second.render.filepath = path
    tokens._on_render_init(scene)
    tokens._on_render_init(second)
    assert scene.render.filepath != path and second.render.filepath != path
    tokens.unregister()
    try:
        assert all(sc.render.filepath == path and tokens.KEY not in sc for sc in (scene, second))
    finally:
        tokens.register()


def check_psd(folder):
    callbacks = []
    job = SimpleNamespace(done=True, result="", error="")
    primary = folder / "main.psd"
    alternate = folder / "other.psd"
    alternate.write_bytes(b"test")
    work = tempfile.TemporaryDirectory(dir=folder)
    with patch.object(ops.photoshop, "run", return_value=job), \
            patch.object(bpy.app.timers, "register", side_effect=lambda fn, **kw: callbacks.append(fn)):
        ops.run_in_photoshop(bpy.context, "test.jsx", "test",
                             build=(work, {"primary": str(primary), "alternate": str(alternate)}))
        assert not st.psd_path and callbacks[0]() == .5
        (Path(work.name) / "saved.txt").write_text("alternate")
        assert callbacks[0]() is None and st.psd_path == str(alternate)


with tempfile.TemporaryDirectory() as temp, ExitStack() as cleanup:
    folder = Path(temp)
    files._root = folder / "private"
    cleanup.callback(cf.unregister)
    cleanup.callback(lambda: [lease.close() for lease in files._leases.values()])
    with patch.object(presets, "root", return_value=temp):
        check_presets(folder)
    check_writes(folder)
    check_tokens()
    check_psd(folder)
    print("PASS preset validation, rollback, atomic save, texture identity, PNG errors, tokens, PSD receipt")
