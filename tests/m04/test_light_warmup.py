"""Exercise idle cache decisions without a GPU or a live Blender graph."""
import ast
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def functions(filename, names, **env):
    source = Path(__file__).resolve().parents[2] / filename
    body = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), env)
    return env


class LightWarmup(unittest.TestCase):
    def test_idle_priority_fits_budget_and_retries_missing_inputs(self):
        inputs = OrderedDict()
        box = (0, 0, 1, 1)
        work = dict(targets=[object()])
        def upload(state, cache, session, index, key):
            for tag in ((index, box), (key, box)):
                inputs[tag] = True
                inputs.move_to_end(tag)
            while len(inputs) > 3:
                inputs.popitem(last=False)

        warm = Mock(side_effect=upload)
        prime = functions("light_preview.py", {"warm_next"}, _INPUT_BYTES=36,
                          _crop=lambda *_: box, warm=warm,
                          _resources=lambda *_: (dict(inputs=inputs), work))["warm_next"]
        def step(keys="abc"):
            return prime({}, {}, None, 1, keys)
        self.assertTrue(step())
        self.assertTrue(step())
        self.assertFalse(step())
        self.assertTrue(step("cab"))
        self.assertFalse(step("cab"))
        self.assertEqual(set(inputs), {(1, box), ("c", box), ("a", box)})
        del inputs[1, box]
        warm.side_effect = MemoryError
        with self.assertRaises(MemoryError):
            step("cab")
        warm.side_effect = upload
        self.assertTrue(step("cab"))
        self.assertFalse(step("cab"))
        inputs.clear()
        self.assertTrue(step())
        self.assertEqual(warm.call_count, 6)

    def test_rebase_and_refresh_prime_viewer_before_consuming_slots(self):
        viewer = SimpleNamespace(has_data=True, size=(1024, 1024))
        scene = SimpleNamespace(crypto_color=SimpleNamespace(light_pass=True, glare=False))
        context = SimpleNamespace(scene=scene, space_data=SimpleNamespace(image=viewer))
        source = SimpleNamespace(nbytes=16 << 20, shape=(1024, 1024, 4))
        read = Mock()
        ops = SimpleNamespace(raw_preview_source=source, rendering=lambda: False, viewer_image=lambda: viewer)
        env = functions("drag_preview.py", {"_prime_viewer", "warmup"}, _viewer_pixels=read,
                        _viewer_key=lambda *_: 9, ops=ops, grade=SimpleNamespace(busy=lambda: False),
                        _check_viewer=Mock(), _picked_fill=None, _deleted_fill=None,
                        _retain_siblings=Mock(), _refresh_global_gradient=Mock(), _prune_ready=Mock(),
                        _ready={}, _ready_key=Mock(return_value=9), _ready_slot=Mock(return_value="global"),
                        _needs_warm=Mock(return_value=True), _warm_attempt={}, __package__="warm_fixture")
        package = SimpleNamespace(raw_preview=SimpleNamespace(key=lambda _: "test"))
        with patch.dict("sys.modules", warm_fixture=package):
            for reuse, refresh in ((None, {}), ((None, {}), {}), (None, {"global": object()})):
                env.update(_reuse=reuse, _refresh=refresh, _viewer_cache=(8, None))
                self.assertTrue(env["warmup"](context, SimpleNamespace(press=None),
                                             {("drag_raw", False, "test"): True}, global_only=True))
                self.assertFalse(env["_warm_attempt"])
                self.assertIs(env["_reuse"], reuse)
                self.assertIs(env["_refresh"], refresh)
                env["_viewer_cache"] = (9, None)
                self.assertFalse(env["_prime_viewer"](scene, viewer))
        self.assertEqual(read.call_count, 3)

    def test_light_socket_uses_exact_single_precision(self):
        import numpy as np
        write = functions("grade.py", {"_set_light_weight"}, _writes=0)["_set_light_weight"]
        weight = SimpleNamespace(default_value=tuple(map(float, np.float32((.1, .2, .3)))))
        initial = weight.default_value
        write(weight, (.1, .2, .3))
        self.assertIs(weight.default_value, initial)
        next_value = float(np.nextafter(np.float32(.1), np.float32(1)))
        write(weight, (next_value, .2, .3))
        self.assertEqual(weight.default_value[0], next_value)
