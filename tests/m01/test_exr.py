import importlib.util
import pathlib
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zlib

root = pathlib.Path(__file__).resolve().parents[2]
pkg = types.ModuleType('_exr_test_package')
pkg.__path__ = [str(root)]
sys.modules[pkg.__name__] = pkg
native = types.ModuleType(pkg.__name__ + '.native')
native.lib = None
sys.modules[native.__name__] = native
spec = importlib.util.spec_from_file_location(pkg.__name__ + '.exr', root / 'exr.py')
exr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exr)


def attr(name, kind, value):
    return name.encode() + b'\0' + kind.encode() + b'\0' + struct.pack('<i', len(value)) + value


def sample(ptype=2, xs=1, compression=0):
    channel = b'R\0' + struct.pack('<iB3xii', ptype, 0, xs, 1) + b'\0'
    head = (struct.pack('<II', exr.MAGIC, 2) + attr('channels', 'chlist', channel)
            + attr('compression', 'compression', bytes([compression]))
            + attr('dataWindow', 'box2i', struct.pack('<iiii', 0, 0, 1, 0)) + b'\0')
    data = struct.pack('<ff', 1.0, 2.0)
    return head + struct.pack('<Q', len(head) + 8) + struct.pack('<ii', 0, len(data)) + data


class ExrTests(unittest.TestCase):
    def test_none_and_raw_zip(self):
        for compression in (0, 2, 3):
            _, channels = exr.read_channels(None, buf=sample(compression=compression))
            self.assertEqual(channels['R'].tolist(), [[1.0, 2.0]])

    def test_invalid_windows_and_lengths(self):
        source = sample()
        window = struct.pack("<iiii", 0, 0, 1, 0)
        for right in (-1, 131072, 2**31-1):
            with self.assertRaises(exr.ExrError):
                exr.read_header(source.replace(window, struct.pack("<iiii",0,0,right,0)))
        with self.assertRaises(exr.ExrError):
            exr.read_header(source[:-12]+struct.pack("<i",7)+source[-8:])
        with self.assertRaises(exr.ExrError):
            exr._undo_zip(zlib.compress(b"abc"), 8)

    def test_bad_channel(self):
        for args in ({'ptype': 99}, {'xs': 2}):
            with self.assertRaises(exr.ExrError):
                exr.read_header(sample(**args))

    def test_bad_offset_and_truncation(self):
        data = sample()
        for invalid in (data[:-1], data[:-24] + struct.pack('<Q', 0) + data[-16:]):
            with self.assertRaises(exr.ExrError):
                exr.read_header(invalid)

    def test_bounded_decompression(self):
        with self.assertRaises(exr.ExrError):
            exr._undo_zip(zlib.compress(b'a' * 10000), 8)

    def test_allocation_and_file_limits(self):
        import tempfile
        old_output, old_file = exr.MAX_OUTPUT_BYTES, exr.MAX_FILE_BYTES
        try:
            exr.MAX_OUTPUT_BYTES = 7
            with self.assertRaises(exr.ExrError):
                exr.read_channels(None, buf=sample())
            with tempfile.TemporaryDirectory() as folder:
                path = pathlib.Path(folder) / 'input.exr'
                path.write_bytes(sample())
                exr.MAX_FILE_BYTES = len(sample()) - 1
                with self.assertRaises(exr.ExrError):
                    exr.read_file(path)
        finally:
            exr.MAX_OUTPUT_BYTES, exr.MAX_FILE_BYTES = old_output, old_file

    def test_zip_corruption(self):
        payload = zlib.compress(b'12345678')
        for bad in (payload[:-1], payload + b'junk'):
            with self.assertRaises(exr.ExrError):
                exr._undo_zip(bad, 8)

    def test_cancel(self):
        def stop():
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            exr.read_channels(None, buf=sample(), check=stop)


def pass_file(*, dx=0, display=7, dtype=1, extra=b'', value=0x80000000):
    """Two scanline parts. HALF and FLOAT have deliberately distinct bit patterns."""
    heads = []
    chunks = []
    for i, groups in enumerate((("Combined",), ("DiffDir", "MyDiffDir"))):
        names = [f"Beauty.{group}.{c}" for group in groups
                 for c in ("RGBA" if not i else "RGB")]
        kind = dtype if i else 2
        channels = b''.join(n.encode() + b'\0' + struct.pack('<iB3xii', kind, 0, 1, 1)
                            for n in names)
        heads.append(attr('channels', 'chlist', channels + b'\0')
                     + attr('compression', 'compression', b'\0')
                     + attr('type', 'string', b'scanlineimage')
                     + attr('chunkCount', 'int', struct.pack('<i', 1))
                     + attr('dataWindow', 'box2i', struct.pack('<iiii', 3+i*dx, -2, 4+i*dx, -2))
                     + attr('displayWindow', 'box2i', struct.pack('<iiii', 0, 0, display if i else 7, 7))
                     + extra + b'\0')
        data = b''.join(struct.pack('<HH', 0xC001+j, 0x0001) if kind == 1
                        else struct.pack('<II', value, 0x41800001+j) for j in range(len(names)))
        chunks.append(struct.pack('<iii', i, -2, len(data)) + data)
    head = struct.pack('<II', exr.MAGIC, 0x1002) + b''.join(heads) + b'\0'
    start = len(head) + 16
    return head + struct.pack('<QQ', start, start + len(chunks[0])) + b''.join(chunks)


class PassTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "passes.exr"
        self.path.write_bytes(pass_file())
        self.cache = exr.PassCache()

    def test_exact_planes_and_one_batch(self):
        names = ["MyDiffDir", "DiffDir"]
        with patch.object(exr, 'read_file', wraps=exr.read_file) as read, \
             patch.object(exr, 'read_header', wraps=exr.read_header) as parse, \
             patch.object(exr, '_read_part', wraps=exr._read_part) as parts:
            snap = self.cache.read(self.path, "Beauty", names)
            self.assertIs(snap, self.cache.read(self.path, "Beauty", reversed(names)))
            read.assert_called_once()
            parse.assert_called_once()
            self.assertEqual(parts.call_count, 2)
        self.assertEqual(snap.data_window, (3, -2, 4, -2))
        self.assertEqual(snap.display_window, (0, 0, 7, 7))
        self.assertEqual(len(snap.combined), 4)
        for i, plane in enumerate(snap.combined):
            self.assertEqual(plane.tobytes(), struct.pack('<II', 0x80000000, 0x41800001+i))
            self.assertFalse(plane.flags.writeable)
        for i, plane in enumerate(snap.passes["DiffDir"] + snap.passes["MyDiffDir"]):
            self.assertEqual(plane.tobytes(), struct.pack('<HH', 0xC001+i, 1))
            with self.assertRaises(ValueError):
                plane.setflags(write=True)
        with self.assertRaises(TypeError):
            snap.passes["new"] = ()

    def test_exact_selection_and_rejections(self):
        for layer, name in (("Beauty", "diffdir"), ("Beauty", "Dir"), ("Other", "DiffDir")):
            with self.assertRaisesRegex(exr.ExrError, "Missing pass channel"):
                self.cache.read(self.path, layer, [name])
        for args in (dict(dx=1), dict(display=8), dict(dtype=0),
                     dict(extra=attr("multiView", "stringvector", b"")),
                     dict(value=0x7f800000)):
            self.path.write_bytes(pass_file(**args))
            with self.subTest(args=args), self.assertRaises(exr.ExrError):
                self.cache.read(self.path, "Beauty", ["DiffDir"])
        self.path.write_bytes(pass_file().replace(b"Beauty.DiffDir.B", b"Others.DiffDir.B"))
        with self.assertRaisesRegex(exr.ExrError, "Beauty.DiffDir.B"):
            self.cache.read(self.path, "Beauty", ["DiffDir"])

    def test_limits_and_invalidation(self):
        args = self.path, "Beauty", ["DiffDir"]
        # 32 bytes Combined and 12 bytes selected RGB. Unrequested RGB stays unloaded.
        with patch.object(exr, 'MAX_OUTPUT_BYTES', 43), patch.object(exr, '_read_part') as decode:
            with self.assertRaises(exr.ExrError):
                self.cache.read(*args)
            decode.assert_not_called()
        with patch.object(exr, 'MAX_OUTPUT_BYTES', 44):
            cache = exr.PassCache(43)
            self.assertIsNot(cache.read(*args), cache.read(*args))
            cache = exr.PassCache(44)
            snap = cache.read(*args)
            self.assertIs(snap, cache.read(*args))
            cache.clear()
            self.assertIsNot(snap, cache.read(*args))
        new = self.path.with_suffix(".new")
        new.write_bytes(pass_file(value=0x40000000))
        new.replace(self.path)
        self.assertEqual(cache.read(*args).combined[0][0, 0], 2)
        self.assertEqual(snap.combined[0][0, 0], 0)
        self.assertEqual(set(cache.read(self.path, "Beauty", ["MyDiffDir"]).passes), {"MyDiffDir"})

    def test_cancel_and_source_change(self):
        args = self.path, "Beauty", ["DiffDir"]
        with patch.object(exr, '_source_stamp', side_effect=[1, 2]):
            with self.assertRaisesRegex(exr.ExrError, "changed"):
                self.cache.read(*args)
        def stop():
            raise InterruptedError()
        self.cache.read(*args)
        with self.assertRaises(InterruptedError):
            self.cache.read(*args, check=stop)
        self.cache.clear()
        with patch.object(exr, '_read_part', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.cache.read(*args)
        with patch.object(exr, 'read_file', wraps=exr.read_file) as read:
            self.cache.read(*args)
            read.assert_called_once()


def blender_multilayer():
    import bpy
    import tempfile
    import numpy as np
    scene = bpy.context.scene
    bpy.ops.object.camera_add(location=(0, 0, 5))
    scene.camera = bpy.context.object
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 1
    scene.render.resolution_x = 16
    scene.render.resolution_y = 16
    scene.render.resolution_percentage = 100
    group = bpy.data.node_groups.new('EXR test', 'CompositorNodeTree')
    scene.compositing_node_group = group
    layers = group.nodes.new('CompositorNodeRLayers')
    output = group.nodes.new('CompositorNodeOutputFile')
    output.file_output_items.new('RGBA', 'Combined')
    group.links.new(layers.outputs['Image'], output.inputs['Combined'])
    output.format.file_format = 'OPEN_EXR_MULTILAYER'
    output.format.color_depth = '32'
    with tempfile.TemporaryDirectory() as folder:
        decoded = {}
        for mode in ('NONE', 'ZIPS', 'ZIP'):
            output.format.exr_codec = mode
            output.directory = folder
            output.file_name = mode
            bpy.ops.render.render()
            path = str(pathlib.Path(folder) / (mode + '.exr'))
            _, decoded[mode] = exr.read_channels(path)
        assert decoded['NONE'], 'No channels found'
        for mode in ('ZIPS', 'ZIP'):
            assert decoded[mode].keys() == decoded['NONE'].keys()
            for name in decoded['NONE']:
                np.testing.assert_array_equal(decoded[mode][name], decoded['NONE'][name], err_msg=name)
    print('Blender multilayer NONE/ZIPS/ZIP channel comparison passed')

if __name__ == '__main__':
    if '--python' in sys.argv:
        blender_multilayer()
    else:
        unittest.main()
