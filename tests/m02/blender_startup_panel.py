"""Run in a separate factory-startup Blender UI with the unpacked extension."""
import bpy
import importlib
import json
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace

root, out = map(Path, sys.argv[-2:])
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
ctx = bpy.context
scene = ctx.scene
assert not hasattr(scene.crypto_color, "workflow")
assert "set_workflow" not in dir(bpy.ops.crypto_color)
assert "send_graded" in dir(bpy.ops.crypto_color)
# Check the registered Blender surface, including dynamic menu and picker paths.
assert {"choose","edit_field","open_texture","enter_hex"} <= set(dir(bpy.ops.crypto_color))
assert not {"layer_action","enter_number"}.intersection(dir(bpy.ops.crypto_color))
for name in ("CCB_MT_choices","CCB_MT_layer_actions","CCB_MT_add_fill",
             "CCB_PT_image","CCB_PT_name","CCB_UL_masks","CCB_UL_rules","CCB_UL_grade",
             "CCB_MT_looks","CCB_MT_recipes","CCB_PT_image_main","CCB_PT_image_rules",
             "CCB_PT_image_output","CCB_PT_image_share","CCB_PT_image_settings"):
    assert not hasattr(bpy.types,name),name
assert bpy.types.CCB_PT_view3d_main.bl_space_type=="VIEW_3D"
assert hasattr(bpy.types.ViewLayer,"ccb_all_passes")
assert {"open_editor","preflight","enable_passes","apply_preset","save_preset","open_presets",
        "send_graded","ps_tag","ps_export","rule_add","rule_remove"} <= set(dir(bpy.ops.crypto_color))
assert hasattr(bpy.types,"CCB_MT_tokens")
assert not hasattr(bpy.types,"CCB_PT_picker")
assert callable(addon.panel._wheel_draw)
atlas=addon.panel.icons
assert len(atlas.NAMES)==len(atlas.INDEX)==28
assert {"eye","eye_closed"} <= set(atlas.NAMES)
assert len(atlas.pixels())==len(atlas.NAMES)*96*96
assert all(atlas.value(key)>0 for key in atlas._NATIVE)
assert set(atlas.NAMES)=={svg.stem for svg in (root/"resources/icons").glob("*.svg")}
window = ctx.window_manager.windows[0]
area = max(window.screen.areas, key=lambda a: a.width * a.height)
area.type = "IMAGE_EDITOR"
area.spaces.active.image = bpy.data.images["Render Result"]
area.spaces.active.show_gizmo = True
region = next(r for r in area.regions if r.type == "WINDOW")
panel = addon.panel
assert panel._width("Global",14)>0 and panel._percent_height(14)>0
for dpi in (1.,1.25,2.):
    mock=SimpleNamespace(preferences=SimpleNamespace(system=SimpleNamespace(ui_scale=dpi),addons={}))
    default=.85 if sys.platform=="darwin" else 1.
    assert abs(panel._panel_scale(mock,3840,2160)-dpi*default)<1e-6
    mock.preferences.addons[panel.__package__]=SimpleNamespace(preferences=SimpleNamespace(interface_scale=100))
    assert abs(panel._panel_scale(mock,3840,2160)-dpi)<1e-6
for name, code in zip(("INK","ON_WHITE","PANEL","PILL","TRACK","TEXT","TEXT_DOWN","ACCENT_HOT",
                       "FILLED","ACCENT_DOWN","ALERT","ALERT_DOWN"),
                      "121214 101012 1C1C1F 29292E 333338 F1F1F2 D8D8D9 8266FF 6E52ED 5F47CC D4233C B81F34".split(), strict=True):
    assert getattr(panel,name) == panel.hexc(code)
assert panel.PILL[0] < panel.DETAIL_ROW[0] < panel.TRACK[0] < panel.ROW[0] < panel.PILL_ON[0]
original = (scene.view_settings.view_transform, scene.view_settings.look)
result = {}


def spacing():
    try:
        assert abs(result["expanded_radius"]-result["folded_radius"])<1e-5,result
        assert result["body_edges"] == [0, 0], result
        assert result["insets"] == [16, 16, 16], result
        result["empty_inline"] = True
        result["ok"] = True
    except Exception:
        result["ok"] = False
        result["error"] = traceback.format_exc()
    out.write_text(json.dumps(result), encoding="utf-8")
    bpy.ops.wm.quit_blender()


def notifications():
    ui=panel.ui
    missing, offer = panel.ops.missing_passes, panel.updates.offer
    try:
        # Sample a push, overshoot, and interrupted exit without frame-rate assumptions.
        feedback = ui.feedback
        weights=ui.anim.pass_weights
        prior = ui.anim.notice_motion
        ui.anim.notice_motion = {}
        try:
            a = ("Render", "", False, "render_now", None)
            b = ("Update", "", False, "install_update", "1.2.3")
            slots = lambda rows,t:list(panel._notice_slots(rows,t))
            single=("Missing render passes","Object",False,"passes",None)
            both=("Missing render passes","Object · UV",False,"passes",None)
            slots([single],0.)
            slots([both],.5)
            partial=ui.anim.pass_frame(both[1],.54)
            assert partial[:4]==[0.,1.,0.,0.] and 0.<partial[-1]<1.
            slots([single],.54)
            assert ui.anim.pass_frame(single[1],.54)==partial
            assert ui.anim.pass_frame(single[1],1.)==[0.,1.,0.,0.,0.]
            assert not ui.anim.notice_motion["passes"][0].moving
            ui.anim.notice_motion={}
            assert slots([a],0.)[0][1] == 0.
            assert slots([a],1.)[0][1] == 1.
            # Short toggles do not flash a second row.
            for i in range(100):
                t=1.+i*.01
                rows=slots([single if i%2==0 else a],t)
                assert [(msg,p) for msg,p,_ in rows if p>0.] == [(a,1.)]
                assert len(rows)<=2
            slots([single],2.)
            rows=slots([single],2.12)
            assert rows[0][0]==single and 0.<rows[0][1]<1. and rows[0][2]
            assert rows[1]==(a,1.,False)
            assert slots([single],2.5)==[(single,1.,True)]
            slots([a],2.51)
            assert slots([a],3.)==[(a,1.,True)]
            assert slots([a,b],3.01)[0][0] == b
            assert 0. < slots([a,b],3.04)[0][1] < 1.
            assert 1. < slots([a,b],3.245)[0][1] < 1.02
            slots([a],3.26)
            closing = slots([a],3.31)[0]
            assert not closing[2] and slots([a,b],3.31)[0][1] == closing[1]
            slots([a],3.32)
            assert slots([a],4.) == [(a,1.,True)]
        finally:
            ui.anim.notice_motion = prior
            ui.feedback = feedback
            ui.anim.pass_weights=weights
        panel.ops.missing_passes = lambda ctx, *, offer_uv: ["Object"]
        area.tag_redraw()
        yield .45
        fixed_box=ui.notice_boxes[0]
        panel.ops.missing_passes = lambda ctx, *, offer_uv: ["Object","UV"]
        area.tag_redraw()
        yield .12
        assert ui.notice_boxes[0]==fixed_box
        panel.ops.missing_passes = lambda ctx, *, offer_uv: ()
        panel.updates.offer = lambda ctx: "1.2.3"
        panel._feedback("A01")
        ctx.scene.crypto_color.status = "Press F12 to render"
        stable = None
        for folded in (True, False):
            ui.folded = folded
            for tab in ("picture", "mask", "layers"):
                ui.tab = tab
                area.tag_redraw()
                yield .5 if stable is None else .3
                keys = [k[0] for k,*_ in ui.hits]
                assert {"render_now", "install_update", "dismiss_version"} <= set(keys), keys
                assert len(ui.notice_boxes) == 3, ui.notice_boxes
                if stable is None:
                    stable = ui.notice_boxes[:]
                    assert len({(w,h) for x,y,w,h in stable}) == 1
                assert ui.notice_boxes == stable
                # Notices are pinned to the editor even during panel rebound.
                top = region.height - panel.EDITOR_MARGIN * ui.overlay_scale
                assert abs(ui.notice_boxes[0][0] - (region.height-top)) < .1
                assert abs(ui.notice_boxes[0][1]+ui.notice_boxes[0][3]-top)<.1
                for x,y,w,h in ui.notice_boxes:
                    assert y+h <= top+.1 and y>=0, ui.notice_boxes
                    top=y
        ui.feedback = ()
        ui.pointer = (ui.box[0]+40,ui.box[1]+35)
        panel._menu(("more",),"Actions",[("copy","Duplicate"),("delete","Delete")])
        area.tag_redraw()
        yield .45
        assert ui.sheet and ui.notice_boxes == stable[:2], ui.notice_boxes
        key,x,y,w,h,_ = next(hit for hit in ui.hits if hit[0]==("render_now",))
        assert panel._find(x+w/2,y+h/2)[0] == key
        ui.sheet = None
        panel._feedback("A01")
        area.tag_redraw()
        yield .5
        assert ui.notice_boxes == stable
        assert next(hit for hit in ui.hits if hit[0]==("render_now",))[2] < y
        panel._feedback("A03")
        area.tag_redraw()
        yield .5
        assert [row[4] for row in ui.feedback][:2]==["A03","A01"]
        assert len(ui.notice_boxes)==4
        assert ui.notice_boxes[:3]==stable
        first,second=list(ui.anim.notice_motion.values())[:2]
        assert first[1][4]=="A03" and second[1][4]=="A01"
        assert addon.icons.value("CHECKMARK") > 0
        layer = addon.grade.view_layer(ctx.scene,ctx.view_layer)
        ctx.scene.crypto_color.layer = "CryptoMaterial"
        for name in addon.ops.PASS_PROPS.values():setattr(layer,name,False)
        layer.use_pass_uv = True
        assert missing(ctx) == ["Material"]
        assert bpy.ops.crypto_color.enable_passes() == {"FINISHED"}
        assert not layer.ccb_all_passes and not missing(ctx)
        assert layer.use_pass_combined and layer.use_pass_uv and layer.use_pass_cryptomatte_material
        assert not layer.use_pass_cryptomatte_object and not layer.use_pass_cryptomatte_asset
        assert ctx.scene.crypto_color.status == "Press F12 to render"
        layer.use_pass_cryptomatte_material = False
        layer.ccb_all_passes = True
        assert layer.ccb_all_passes and all(getattr(layer, p) for p in addon.ops.PASS_PROPS.values())
        layer.ccb_all_passes = False
        assert layer.use_pass_uv and missing(ctx) == ["Material"]
        assert not any(getattr(layer, p) for p in addon.ops.PASS_PROPS.values())
        result["passes"] = result["notices"] = True
    finally:
        panel.ops.missing_passes, panel.updates.offer = missing, offer
        ui.feedback = feedback
        ctx.scene.crypto_color.status = ""


def collapsed():
    try:
        with ctx.temp_override(window=window, area=area, region=region):
            panel._here(ctx)
            ui = panel.ui
            assert not any(hit[0][0] == "slider" for hit in ui.hits)
            key, x, y, w, h, _ = next(hit for hit in ui.hits if hit[0] == ("passes",))
            assert x+w < ui.box[0] and y+h < ui.box[1]+ui.box[3]
            assert panel._find(x + w/2, y + h/2)[0] == key
            heights=result.pop("fold_heights")
            positions=result.pop("tab_positions")
            assert len(positions)>2 and len(set(positions))==1,positions
            # The logical capsule stops at 72. Its painted surface rebounds
            # around the stable hit box instead of shrinking the hit target.
            assert heights and all(abs(height-72.)<.01 for height in heights),heights
            assert max(result["rebound"])>72.25
            result["fold_range"]=[min(heights),max(heights)]
            assert abs(result["folded_radius"]-36.)<1e-5,result
            result["folded_notice"] = True
            checks=notifications()
            def advance():
                try:return next(checks)
                except StopIteration:
                    measure()
                except Exception:
                    result["error"]=traceback.format_exc()
                    out.write_text(json.dumps(result), encoding="utf-8")
                    bpy.ops.wm.quit_blender()
            bpy.app.timers.register(advance, first_interval=.05)
            return
    except Exception:
        result["error"] = traceback.format_exc()
        out.write_text(json.dumps(result), encoding="utf-8")
        bpy.ops.wm.quit_blender()


def measure():
    try:
        with ctx.temp_override(window=window, area=area, region=region):
            panel._here(ctx)
            ui=panel.ui
            ui.folded = False
            ui.tab = "mask"
            panel.ui.anim.reset()
            original_shape = panel.Canvas.shape
            def record(canvas, x, y, w, h, *args, **kwargs):
                if not canvas.dry and args and args[0] is panel.PANEL and ui.box:
                    px, py, pw, ph = ui.box
                    if abs(y + h - py - ph) < .1:
                        if canvas.fold==0.:result["expanded_radius"]=args[1]/canvas.u
                        result["body_edges"] = [round(v / canvas.u, 3) for v in (x - px, px + pw - x - w)]
                if not canvas.dry and ui.box:
                    # The empty state is an inline row. Measure its badge and
                    # action against the panel, including the floating tray.
                    u=canvas.u
                    px,py,pw,_=ui.box
                    if abs(h/u-84)<.1 and abs(w/u-328)<.1:
                        raise AssertionError("Unexpected empty-state backplate")
                    if abs(h/u-36)<.1 and abs(w/u-36)<.1 and abs((x-px)/u-16)<.1:
                        tray=panel.design.FOOTER_HEIGHT+panel.design.OPTION_GAP
                        result["insets"]=[round((x-px)/u),None,round((y-py)/u-tray-2)]
                    if ("insets" in result and abs(h/u-40)<.1 and 70<w/u<100
                            and abs((px+pw-x-w)/u-16)<.1):
                        result["insets"][1]=round((px+pw-x-w)/u)
                return original_shape(canvas, x, y, w, h, *args, **kwargs)
            panel.Canvas.shape = record
            area.tag_redraw()
            bpy.app.timers.register(spacing, first_interval=.7)
            return
    except Exception:
        result["error"] = traceback.format_exc()
    out.write_text(json.dumps(result), encoding="utf-8")
    bpy.ops.wm.quit_blender()


def check_palette_shaders():
    if "palette_shaders" in result:return
    try:
        assert panel._clip_shader()
        canvas=panel.Canvas(region,1.)
        canvas.dry=False
        panel._color_thumb(canvas,("layer",0),SimpleNamespace(paint="IMAGE",image=sample),-32,-32,24,0.)
        panel._image_thumb(canvas,sample,-48,-48,40,40,8,checker=True)
        assert "thumb" in panel._gpu
        result["palette_shaders"]=True
    except Exception:
        result["palette_shaders"]=traceback.format_exc()


def verify():
    try:
        bpy.types.SpaceImageEditor.draw_handler_remove(probe,"WINDOW")
        bpy.data.images.remove(sample)
        assert result.get("palette_shaders") is True,result
        with ctx.temp_override(window=window, area=area, region=region):
            panel._here(ctx)
            ui = panel.ui
            keys = [hit[0] for hit in ui.hits]
            assert isinstance(ui.hits,tuple) and ui.anim.generation>0
            frame=ui.presented
            assert frame.generation==ui.anim.generation and frame.hits is ui.hits
            assert frame.notice_boxes is ui.notice_boxes and panel._panel_ready(ctx)
            before=ui.hits,ui.box,ui.notice_boxes,ui.anim.generation
            original_draw=panel._draw_panel
            def interrupted(_context):
                ui.hits=[]
                ui.box=ui.notice_boxes=None
                assert not panel._panel_ready(ctx) and ui.presented is frame
                raise RuntimeError("interrupted presentation")
            try:
                panel._draw_panel=interrupted
                panel.draw(ctx)
            except RuntimeError as error:
                assert str(error)=="interrupted presentation"
            else:
                raise AssertionError("Expected failed presentation")
            finally:
                panel._draw_panel=original_draw
            assert before==(ui.hits,ui.box,ui.notice_boxes,ui.anim.generation)
            assert ui.anim.frame_time is None
            assert ui.presented is frame and panel._panel_ready(ctx)
            # A resize or another generation cannot consume the old hit map.
            size=panel._panel_size
            try:
                panel._panel_size=lambda context:(1,1)
                assert not panel._panel_ready(ctx)
            finally:
                panel._panel_size=size
            try:
                ui.presented=frame._replace(generation=frame.generation-1)
                assert not panel._panel_ready(ctx)
            finally:
                ui.presented=frame
            assert panel._panel_ready(ctx)
            result["stale_input_rejected"]=True
            result["frame_rollback"]=True
            result["hits"] = len(keys)
            result["tabs"] = [k[1] for k in keys if k[0] == "tab"]
            # Layers stays disabled until there is an active mask.
            assert not scene.crypto_color.items and result["tabs"] == [0, 1], keys
            assert {"slider", "section", "save", "passes"} <= {k[0] for k in keys}, keys
            assert (scene.view_settings.view_transform, scene.view_settings.look) == original
            assert not addon.grade.is_on(scene) and addon.grade.tree_of(scene) is None
            assert panel._begin_panel_edit(ctx, ("fold",))
            assert not addon.grade.is_on(scene)
            slider = next(k for k in keys if k[0] == "slider")
            _, x, y, w, h, _ = next(hit for hit in ui.hits if hit[0] == slider)
            event = SimpleNamespace(mouse_region_x=x+w*.5, mouse_region_y=y+h*.5,
                                    type="LEFTMOUSE", shift=False, alt=False, ctrl=False)
            gizmo = panel.CCB_GT_panel
            assert gizmo.invoke(None, ctx, event) == {"RUNNING_MODAL"}
            assert ui.press == slider
            gizmo.exit(None, ctx, False)
            assert addon.grade.is_on(scene)
            settings = scene.crypto_color
            assert (settings.grade_view, settings.grade_look) == ("ACES 2.0", "None")
            tree = addon.grade.tree_of(scene)
            assert tree and panel._begin_panel_edit(ctx, slider) and addon.grade.tree_of(scene) == tree
            original_shape=panel.Canvas.shape
            heights=[]
            positions=[]
            original_text=panel.Canvas.text
            def record_text(canvas,x,y,s,*args,**style):
                if not canvas.dry and s=="Global":
                    # Since 4bf7375 labels follow the fold pulse. The tab anchor
                    # and the logical hit centers must remain stationary.
                    left, part, _ = ui.tab_limits
                    center = left + part * .5
                    assert abs(x - (center - part * getattr(canvas, "tab_pulse", 0.))) < .01
                    positions.append((round(center),round(y)))
                return original_text(canvas,x,y,s,*args,**style)
            panel.Canvas.text=record_text
            result["tab_positions"]=positions
            result["rebound"]=[]
            def record_fold(canvas,x,y,w,h,fill,radius=0.,*args,**style):
                if not canvas.dry and fill is panel.PANEL and canvas.fold==1 and w>ui.box[2]:
                    assert abs(x+w/2-ui.box[0]-ui.box[2]/2)<.01
                    assert abs(y+h/2-ui.box[1]-ui.box[3]/2)<.01
                    result["rebound"].append(h/canvas.u)
                if not canvas.dry and fill is panel.PANEL and canvas.fold==1 and w>=ui.box[2]:
                    heights.append(ui.box[3]/canvas.u)
                    if (x,y,w,h)==ui.box:
                        result["folded_radius"]=radius/canvas.u
                return original_shape(canvas,x,y,w,h,fill,radius,*args,**style)
            panel.Canvas.shape=record_fold
            result["fold_heights"]=heights
            _,x,y,w,h,_=next(hit for hit in ui.hits if hit[0]==("fold",))
            event.mouse_region_x=x+w/2
            event.mouse_region_y=y+h/2
            assert gizmo.invoke(None,ctx,event)=={"RUNNING_MODAL"}
            gizmo.exit(None,ctx,False)
            assert ui.folded
            area.tag_redraw()
            bpy.app.timers.register(collapsed, first_interval=.95)
            return
    except Exception:
        result["error"] = traceback.format_exc()
    out.write_text(json.dumps(result), encoding="utf-8")
    bpy.ops.wm.quit_blender()


sample=bpy.data.images.new("Palette test",width=4,height=4,alpha=True)
probe=bpy.types.SpaceImageEditor.draw_handler_add(check_palette_shaders,(),"WINDOW","POST_PIXEL")
area.tag_redraw()
bpy.app.timers.register(verify, first_interval=2.0)
