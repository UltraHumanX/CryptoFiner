"""Selection helper ownership and typed group interfaces without Blender RNA."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class Helper(dict):
    bl_idname = "CompositorNodeTree"
    library = override_library = None
    users = 0
    use_fake_user = asset_data = False

    def __init__(self, name):
        super().__init__()
        self.name = name
        self.interface = SimpleNamespace(items_tree=[], new_socket=self.socket)
        self.nodes = SimpleNamespace(new=lambda kind: SimpleNamespace(inputs=[], outputs=[]))

    def socket(self, name, *, in_out, socket_type):
        item = SimpleNamespace(name=name, item_type="SOCKET", in_out=in_out, socket_type=socket_type)
        sockets = self.interface.items_tree
        pos = sum(s.in_out == "OUTPUT" for s in sockets) if in_out == "OUTPUT" else len(sockets)
        sockets.insert(pos, item)


class Helpers(list):
    def remove(self, group, *, do_unlink):
        assert not do_unlink
        super().remove(group)

    def new(self, name, kind):
        if any(group.name == name for group in self):
            name += ".%03d" % len(self)
        tree = Helper(name)
        self.append(tree)
        return tree


class SelectionGroups(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((Path(__file__).resolve().parents[2] / "grade.py").read_text(encoding="utf-8"))
        body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name in {"_group", "_selection_group", "_selection_groups",
                                  "migrate_all", "_collect_unused_groups"}]
        self.groups = Helpers()
        self.env = dict(bpy=SimpleNamespace(data=SimpleNamespace(node_groups=self.groups)),
                        GROUP_KEY="owner", _SELECTION_SCHEMA="fixture",
                        _selection_root=Mock(), _selection_rule=Mock())
        exec(compile(ast.Module(body=body, type_ignores=[]), "<selection groups>", "exec"), self.env)
        self.build = self.env["_selection_groups"]

    def test_migration_keeps_only_active_lighting_helpers_until_disable(self):
        settings = SimpleNamespace(light_pass=True, is_property_set=lambda _: True)
        scene = SimpleNamespace(crypto_color=settings, is_editable=True)
        self.env["bpy"].data.scenes = [scene]
        self.env.update(migrate=Mock(), is_on=lambda _: True, tree_of=lambda _: None,
                        rebuild=lambda _: self.build(), migrate_fills=Mock(),
                        _generated_effect=lambda _: False)
        obsolete = self.groups.new("earlier helper", "CompositorNodeTree")
        obsolete["owner"] = obsolete.name
        self.env["migrate_all"]()
        self.assertEqual(len(self.groups), 2)
        self.env["migrate_all"]()
        self.env["_selection_root"].assert_called_once()
        self.env["_selection_rule"].assert_called_once()
        self.env["_collect_unused_groups"]()
        self.assertFalse(self.groups)
        settings.light_pass = False
        self.env["rebuild"] = Mock()
        self.env["migrate_all"]()
        self.assertFalse(self.groups)

    def test_user_name_collision_and_typed_reuse(self):
        user = self.groups.new("CF Selection Root fixture", "CompositorNodeTree")
        root, rule = self.build()
        self.assertNotEqual(user.name, root.name)
        self.assertFalse(user)
        self.assertFalse(user.interface.items_tree)
        again = self.build()
        self.assertIs(root, again[0])
        self.assertIs(rule, again[1])
        self.env["_selection_root"].assert_called_once()
        self.env["_selection_rule"].assert_called_once()
        shared = [(s.name, s.socket_type) for s in root.interface.items_tree if s.in_out == "OUTPUT"]
        self.assertEqual(shared, [("Root", "NodeSocketVector"), ("Negative", "NodeSocketVector"),
                                  ("Peak", "NodeSocketFloat")])
        self.assertEqual(shared, [(s.name, s.socket_type) for s in rule.interface.items_tree[1:4]])
        self.assertEqual(rule.interface.items_tree[0].socket_type, "NodeSocketVector")

    def test_foreign_incomplete_and_incompatible_groups_are_never_repaired_in_place(self):
        root, rule = self.build()
        for invalidate in (lambda tree: setattr(tree, "library", object()),
                           lambda tree: setattr(tree, "override_library", object()),
                           lambda tree: tree.pop("cf_selection_schema"),
                           lambda tree: tree.update(owner="another name"),
                           lambda tree: setattr(tree.interface.items_tree[0], "socket_type", "NodeSocketColor")):
            invalidate(root)
            original = dict(root), [(s.name, s.socket_type) for s in root.interface.items_tree]
            replacement, same = self.build()
            self.assertIsNot(replacement, root)
            self.assertIs(same, rule)
            self.assertEqual(original, (dict(root), [(s.name, s.socket_type) for s in root.interface.items_tree]))
            root = replacement
        self.env["_SELECTION_SCHEMA"] = "new"
        new_root, new_rule = self.build()
        self.assertIsNot(new_root, root)
        self.assertIsNot(new_rule, rule)


class LightBypass(unittest.TestCase):
    def test_only_complete_disabled_chain_with_current_passes_is_retained(self):
        tree = ast.parse((Path(__file__).resolve().parents[2] / "grade.py").read_text(encoding="utf-8"))
        body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name == "_bypassed_light_stack"]
        passes = {"diffuse_direct": ("Direct", "Color"), "transmission_direct": ("Glass", "Tint")}
        env = dict(__package__="bypass_fixture", LIGHT_PASSES=passes)
        exec(compile(ast.Module(body=body, type_ignores=[]), "<bypass>", "exec"), env)
        item = SimpleNamespace(enabled=True, light_enabled=False, light_diffuse_direct=125.,
                               light_color_diffuse_direct=(1.,)*3, light_transmission_direct=100.,
                               light_color_transmission_direct=(1., .5, 1.))
        settings = SimpleNamespace(light_pass=True, items=[item], id_data=object())
        render = SimpleNamespace(outputs={name: SimpleNamespace(enabled=True)
                                          for names in passes.values() for name in names})
        session = SimpleNamespace(transmission=True)
        ops = SimpleNamespace(lighting_for=Mock(return_value=session))
        original = repr([(0, key) for key in passes])
        def candidate(old=original):
            return env["_bypassed_light_stack"](settings, render, old)
        with patch.dict("sys.modules", bypass_fixture=SimpleNamespace(ops=ops)):
            retained = candidate()
            self.assertTrue(retained)
            self.assertNotEqual(retained, original)
            self.assertEqual(candidate(retained), retained)
            self.assertFalse(candidate(repr([(0, "selection", 1)])))
            self.assertFalse(candidate(repr([(0, "diffuse_direct"), (1, "transmission_direct")])))
            settings.compare = True  # Legacy saved value must be inert.
            self.assertEqual(candidate(retained), retained)
            for target, attr, value in ((settings, "light_pass", False),
                                        (item, "enabled", False), (item, "light_enabled", True),
                                        (item, "light_diffuse_direct", 100.), (session, "transmission", False),
                                        (render.outputs["Tint"], "enabled", False)):
                with patch.object(target, attr, value):
                    self.assertFalse(candidate(retained), attr)
            settings.items.append(item)
            self.assertFalse(candidate())
            settings.items.pop()
            ops.lighting_for.return_value = None
            self.assertFalse(candidate(retained))
