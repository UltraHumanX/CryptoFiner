"""Exercise ambiguous orphan effects without touching linked or user graphs."""
import bpy
import importlib
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
grade = addon.grade
scene = bpy.context.scene
if not grade.is_on(scene):
    grade.enter(scene)
grade.migrate_all()
tree = grade.tree_of(scene)
copies = [tree.copy() for _ in range(3)]
kept = tree.copy()
kept.use_fake_user = True
custom = tree.copy()
custom.nodes.new("NodeFrame").name = "Artist"
foreign = bpy.data.node_groups.new("Crypto Color.099", "CompositorNodeTree")
scene.compositor_effects.remove(grade._effect(scene))
assert all(t.users == 0 for t in copies)
grade.migrate_all()
active = grade.tree_of(scene)
assert active and active.users
def check():
    assert "Artist" in custom.nodes and kept.use_fake_user and foreign.name in bpy.data.node_groups
    assert not [t.name for t in bpy.data.node_groups
                if t.get(grade.EFFECT_KEY) and not t.users and t != custom]
check()
for _ in range(3):
    addon.unregister()
    check()
    addon.register()
    grade.migrate_all()
    check()
    assert len([e for e in scene.compositor_effects if e.node_group and e.node_group.get(grade.EFFECT_KEY)]) == 1
addon.unregister()
print("PASS orphan effects, three re-enables, fake user, artist node and unmarked graph")
