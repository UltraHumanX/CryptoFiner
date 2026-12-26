"""Exercise the actual replay shader declarations without a Blender draw context."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def load(name, function, **env):
    source = Path(__file__).resolve().parents[2] / name
    body = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name == function]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), env)
    return env[function]


class PreviewConstants(unittest.TestCase):
    def test_all_replay_variants_fit_portable_push_limit(self):
        gpu = Mock()
        uv = SimpleNamespace(configure=load("uv_preview.py", "configure"), SOURCE="")
        raw = SimpleNamespace(shader_source=lambda *_: ("", []), gpu_resources=lambda _: {},
                              MASK_SOURCE="", SOURCE="")
        shader = load("drag_preview.py", "_shader", gpu=gpu, _RAMP_SOURCE="", uv_preview=uv,
                      _compile_preview=Mock(), batch_for_shader=Mock(), __package__="preview_fixture")
        sizes = {"VEC4": 16, "VEC2": 8, "FLOAT": 4, "INT": 4}
        with patch.dict("sys.modules", preview_fixture=SimpleNamespace(raw_preview=raw)):
            for image in (False, True):
                for space in (None, "raw"):
                    with self.subTest(uv=image, colorspace=space):
                        info = gpu.types.GPUShaderCreateInfo.return_value = Mock()
                        shader(False, image, space, indexed=False)
                        # Blender's constants_calc_size checks every prefix,
                        # charging extra padding when constant widths change.
                        previous = total = 0
                        for call in info.push_constant.call_args_list:
                            kind, name = call.args
                            width = sizes[kind]
                            if previous and width != previous:
                                align = 8 if width == 8 else 16
                                total += align-previous%align if previous < width else total%align
                            total += width
                            previous = width
                            self.assertLessEqual(total + total%16, 128, name)
