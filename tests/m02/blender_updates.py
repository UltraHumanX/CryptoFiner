"""Run only with an isolated user profile and a local test catalog."""
import addon_utils
import bpy
from pathlib import Path
import sys
from types import SimpleNamespace

profile, catalog = map(Path, sys.argv[-2:])
assert Path(bpy.utils.user_resource("CONFIG")).resolve() == (profile / "config").resolve()
assert (profile / "test-profile").is_file()
ctx = bpy.context
prefs = ctx.preferences
local = "bl_ext.user_default.crypto_color_bridge"
managed = "bl_ext.cryptofiner.crypto_color_bridge"
if managed in prefs.addons:
    assert local not in prefs.addons and managed in sys.modules
    settings = prefs.addons[managed].preferences
    assert settings.photoshop_path == "sample.exe" and settings.presets_path == str(profile)
    assert sys.modules[managed].updates.local_preferences(ctx) is None
    print("PASS managed restart and paths")
else:
    addon = addon_utils.enable(local, default_set=True)
    settings = prefs.addons[local].preferences
    settings.photoshop_path, settings.presets_path = "sample.exe", str(profile)
    addon.updates.URL = catalog.resolve().as_uri()
    p = addon.panel
    layer = addon.grade.view_layer(ctx.scene, ctx.view_layer)
    setattr(layer, addon.ops.PASS_PROPS[ctx.scene.crypto_color.layer], False)
    layer.use_pass_uv = False
    hits, shapes, texts = [], [], []
    c = SimpleNamespace(u=1, width=1200, height=800, fit=lambda s,*a:s,
                        text=lambda x,y,s,*a,**kw:texts.append(s),
                        hit=lambda k,*a:hits.append(k), shape=lambda *a:shapes.append(a))
    original = p.ui, p._icon, p._elastic, p._hover
    p.ui = SimpleNamespace(feedback=(), hits=[], anim=SimpleNamespace(channels={}, pass_weights=None),
                           folded=False, box=(800,400,358,300))
    p._icon = lambda *a, **kw: None  # No GPU in the background profile.
    p._elastic = lambda *a:shapes.append(a[2:])
    p._hover = lambda c,k,base,hot:base
    p._notice(c,ctx)
    assert hits == [("passes",)] and "Missing Render Passes" in texts
    assert shapes[0][4] == p.hexc("D4233C") and shapes[1][4] == p.hexc("FFFFFF")
    ctx.scene.crypto_color.layer = "CryptoMaterial"
    for prop in addon.ops.PASS_PROPS.values():setattr(layer,prop,False)
    assert bpy.ops.crypto_color.enable_passes() == {"FINISHED"}
    assert not layer.ccb_all_passes and not layer.use_pass_uv
    assert layer.use_pass_combined
    for kind, prop in addon.ops.PASS_PROPS.items():
        assert getattr(layer, prop) == (kind == "CryptoMaterial")
    assert ctx.scene.crypto_color.status == "Press F12 to render"
    ctx.scene.crypto_color.status += " with Cryptomatte"
    assert not addon.ops.missing_passes(ctx)
    hits.clear()
    shapes.clear()
    p._notice(c,ctx)
    assert hits == [("render_now",)] and "Render" in texts
    assert "Render First (F12)" in texts and all("with Cryptomatte" not in label for label in texts)
    assert shapes[0][4] == p.PANEL and shapes[1][4] == p.hexc("FFFFFF")
    addon.updates.available = "1.2.3"
    hits.clear()
    shapes.clear()
    p._notice(c,ctx)
    assert hits == [("install_update","1.2.3"), ("dismiss_version","1.2.3"), ("render_now",)]
    assert "Update" in texts and "Skip" in texts and "×" not in texts
    assert "Check for updates" not in texts
    assert "Update Available" in texts and shapes[1][4] == p.hexc("FFFFFF")
    update, skip = shapes[1:3]
    assert skip[0]+skip[2] < update[0] and skip[1] == update[1]
    assert skip[3] == update[3] == 40 and skip[5] == update[5] == 20
    assert skip[4] == p.hexc("000000",.13)
    assert p._begin_panel_edit(ctx,hits[0]) and not addon.grade.is_on(ctx.scene)
    p._hover = lambda c,k,base,hot:hot
    hits.clear()
    shapes.clear()
    p._notice(c,ctx)
    assert shapes[1][4] == p.hexc("D8D8D9")
    assert shapes[2][4] == p.hexc("000000",.22)
    p._act(ctx, hits[1])
    assert not addon.updates.offer(ctx)
    addon.updates.available = "1.2.4"
    assert addon.updates.offer(ctx) == "1.2.4"
    addon.updates.available = ""
    p.ui, p._icon, p._elastic, p._hover = original
    print("PASS notices, white Update, hover, Skip and per-version dismissal before first render")
    addon.updates.connect(ctx)
    assert managed in prefs.addons and local not in prefs.addons
    assert addon.ops.photoshop_path(ctx) == "sample.exe"
    assert addon.presets.root() == str(profile)
    print("PASS migration and active session paths")
