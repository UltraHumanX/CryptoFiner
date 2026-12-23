import importlib.util
import pathlib
import struct
import sys
import types
import unittest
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
