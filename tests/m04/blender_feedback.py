"""Private UI Blender process. Use blender_rapid_tabs arguments."""
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m02"))
import blender_rapid_tabs as f


def disclosure_frames():
    """Measure painted frames, including the final part of each closing spring."""
    p, ui = f.p, f.p.ui
    ui.open.update(light=False, levels=False, gradients=False, effects=False, background=False,
                   preferences=False, render_passes=False, color_management=False, storage=False)
    f.area.tag_redraw()
    yield .55
    frames = []
    shape, main, settings = p.Canvas.shape, p._expanded_panel, p._draw_settings

    def paint(c, *args, **kwargs):
        if not c.dry and kwargs.get("dash") == -3 and frames:
            frames[-1]["fade"] = round(c.alpha, 4)
        return shape(c, *args, **kwargs)

    def panel(c, *args):
        frames.append(dict(fade=0.))
        main(c, *args)
        frames[-1]["scroll"] = round(ui.scroll_max/c.u, 2)

    def window(c, *args):
        settings(c, *args)
        if ui.settings_box and frames:
            frames[-1]["lag"] = round(abs((ui.settings_box[3]-ui.settings_room)/c.u
                                           - p.design.TOOL_HEADER_HEIGHT), 2)

    report = f.result["disclosures"] = {}
    try:
        p.Canvas.shape, p._expanded_panel, p._draw_settings = paint, panel, window
        for key in ("effects", "light", "preferences"):
            if key == "preferences":
                p._act(f.ctx, ("open_settings",))
                f.area.tag_redraw()
                yield .65
                report["height"] = round(ui.settings_box[3]/ui.overlay_scale, 2)
            for opened in (True, False):
                frames.clear()
                p._set_section_open(key, opened)
                f.area.tag_redraw()
                yield .5
                assert frames, key
                if key=="effects" and opened:
                    fits = frames[-1]["scroll"] == 0.
                report[key + ("_open" if opened else "_close")] = dict(
                    frames=len(frames), fade=max(row["fade"] for row in frames),
                    scroll=max(row["scroll"] for row in frames),
                    lag=max(row.get("lag", 0.) for row in frames))
        p._set_section_open("preferences", True)
        f.area.tag_redraw()
        yield .5
        speeds = report["speeds"] = []
        for value in ("2", "1.5", "1.25", "0.75", "0.5", "1"):
            f.click(("animation_speed",))
            yield .35 / ui.anim.speed
            assert tuple(ui.sheet[2]) == p.SPEED_OPTIONS
            f.click(("option", next(i for i, (v, _) in enumerate(p.SPEED_OPTIONS) if v == value)))
            yield .35 / float(value)
            assert not ui.sheet and ui.anim.speed == float(value)
            speeds.append(ui.anim.speed)
        p._act(f.ctx, ("close_settings",))
        f.area.tag_redraw()
        yield .45
    finally:
        p.Canvas.shape, p._expanded_panel, p._draw_settings = shape, main, settings
    for direction in ("open", "close"):
        assert report["preferences_" + direction]["lag"] < .5, report
        if fits:
            assert report["effects_" + direction]["fade"] == 0., report
    assert abs(report["height"]-282.) < .5, report
    assert report["light_open"]["scroll"] > 0., report


def exercise():
    p, bpy, ops, st = f.p, f.bpy, f.ops, f.settings
    ui, ctx = p.ui, f.ctx
    # Reversing the Object switch must never dim the two unchanged labels.
    drawn = {}
    canvas = f.SimpleNamespace(u=1., x0=0., pw=360., y=0.,
                               text=lambda x,y,name,ink,*a,**kw: drawn.update({name:ink[3]}))
    animation = ui.anim
    try:
        ui.anim = p.motion.Runtime(p.native, lambda _:None)
        for frame in range(120):
            now = frame/120.
            detail = ("Object · " if frame//9%2 and frame<70 else "") + "Material · UV"
            message = ("Missing Render Passes",detail,True,"passes",None)
            list(ui.anim.notice_slots([message],now,p._PASS_NAMES))
            drawn.clear()
            p._pass_line(canvas,detail,now,192.)
            assert drawn["Material"] == drawn["UV"] == p.NOTICE_DETAIL[3], drawn
        assert ui.anim.pass_weights is None
        f.result["pass_frames"] = 120
    finally:
        ui.anim = animation
    f.area.spaces.active.show_gizmo = True
    f.area.spaces.active.show_region_ui = False
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    ui.folded = False
    ui.tab = "picture"
    layer = ctx.view_layer
    layer.use_pass_cryptomatte_object = False
    layer.use_pass_cryptomatte_material = True
    layer.use_pass_uv = True
    st.layer = "CryptoMaterial"
    st.min_pixels = 21
    layer.update_render_passes()
    yield .45
    assert bpy.ops.render.render() == {"FINISHED"}
    deadline = time.monotonic() + 55
    while not ops.read_count or f.grade.busy() or ops.reading:
        assert time.monotonic() < deadline, st.status
        yield .08
    f.area.spaces.active.image = ops.viewer_image()
    yield .65
    assert st.items and ops.owners_of(f.scene) is not None
    st.status = ops.NO_RENDER
    assert not any(m[0] == ops.NO_RENDER for m in p._notices(ctx))
    st.status = ""
    f.result["live_viewer"] = True
    yield from disclosure_frames()

    # Actual press/release pairs. A second press on a stopped thumb must
    # not reset the value and successive clicks must remain responsive.
    key = ("slider", "picture", "g_exposure")
    ui.open["light"] = True
    f.area.tag_redraw()
    yield .55
    positions = []
    for fraction in (.8, .8, .25, .75, .25, .8, .2, .8, .2, .8, .8):
        xy = f.hit(key, fraction)
        f.g.invoke(None, ctx, f.event(*xy))
        f.g.exit(None, ctx, False)
        positions.append(st.g_exposure)
        yield .04
    assert all(x>0 if v>.5 else x<0 for x,v in zip(positions,(.8,.8,.25,.75,.25,.8,.2,.8,.2,.8,.8))), positions
    yield .55
    assert positions[0] == positions[1] == positions[-1] == st.g_exposure
    f.result["slider"] = positions
    st.index = len(st.items)-1
    item = st.items[st.index]
    item.exposure = .75
    item.layers.add()
    expected = (st.layer, st.min_pixels, st.index, st.out_dir, ops.read_count,
                ops.mask_map_version, [i.mask_file for i in st.items])
    for key in (("reset","color_management"), ("resetall",)):
        p._act(ctx, key)
        yield .55
        assert expected == (st.layer, st.min_pixels, st.index, st.out_dir, ops.read_count,
                            ops.mask_map_version, [i.mask_file for i in st.items])
        assert layer.use_pass_cryptomatte_material and not layer.use_pass_cryptomatte_object
        assert ops.owners_of(f.scene) is not None and not ops.reading
        assert not any(m[3] in ("passes","render_now") for m in p._notices(ctx)), (key,list(p._notices(ctx)),st.status,ops.pass_status(ctx),ops.has_render(f.scene),ops.viewer_image().has_data)
    assert not st.g_exposure and not item.exposure and not item.layers
    f.result["reset"] = True
    assert ops.pass_status(ctx)[0]=="READY",ops.pass_status(ctx)
    layer.use_pass_cryptomatte_material=False
    layer.use_pass_uv=False
    assert ops.pass_status(ctx)[0]=="MISSING"
    assert [row[1] for row in p._notices(ctx) if row[3]=="passes"] == ["Material · UV"]
    f.area.tag_redraw()
    yield .55
    f.click(("passes",))
    yield .45
    assert layer.use_pass_cryptomatte_material and layer.use_pass_uv
    assert ops.pass_status(ctx)[0]=="READY" and ops.read_count==expected[4]
    assert not any(hit[0]==("passes",) for hit in ui.hits)
    assert not any("updated" in row[0].lower() for row in ui.feedback)
    assert not list(row for row in p._notices(ctx) if row[3]=="render_now")
    f.result["restore_existing_pass"]=True
    for target in (1, 2, 0):
        f.click(("tab",target))
        yield .09
        assert ui.anim.pills[("tab",)].preset == p.motion.INSPECTOR_OPEN
        assert ui.anim.preset((ui.region,"height")) == p.motion.INSPECTOR_OPEN
        yield .4
    f.result["tabs"] = True
    layer.use_pass_uv = False
    path = ("picture", "layer:0")
    g = st.layers.add()
    g.paint = "IMAGE"
    g.enabled = True
    ui.open["gradients"] = True
    p._inspect(st,path)
    f.area.tag_redraw()
    yield .65
    deadline=time.monotonic()+2.
    while ui.anim.moving("inspector") or ui.anim.moving("side_fold"):
        assert time.monotonic()<deadline, "Image Fill failed to finish opening"
        yield .02
    assert f.hit(("enableuv",)) and f.hit(("image",)+path)
    def check_insets(key):
        _,x,y,w,h,_=next(hit for hit in ui.hits if hit[0]==key)
        left,bottom,width,_=ui.side_box
        u=width/p.WIDTH
        edge=x-left
        f.result.setdefault("image_insets",[]).append((edge,left+width-x-w,y-bottom,h,width))
        assert abs(edge-(left+width-x-w))<1, (key,edge,left+width-x-w,ui.side_box)
        assert abs(edge+h/2-p.design.PANEL_RADIUS*u)<1, (key,edge,h,u)
        if not g.image:assert abs(y-bottom-edge)<1, (key,edge,y-bottom)
    check_insets(("image",)+path)
    g.image = bpy.data.images.new("Test map",width=32,height=32)
    f.area.tag_redraw()
    yield .65
    assert f.hit(("enableuv",))
    check_insets(("image",)+path)
    def placement_controls():
        assert f.hit(("reset_image",)+path)
        assert not any(h[0][0] in {"transform","placement","move_image"} for h in ui.hits)
        for prop in ("image_x","image_y","image_scale","image_rotation"):
            assert f.hit(("slider",)+path+(prop,))
    placement_controls()
    assert not ui.image_move and ui.uv_hit is None
    f.result["placement"] = True
    f.click(("enableuv",))
    yield .55
    assert layer.use_pass_uv and ops.read_count == expected[4]
    assert not ops.rendering()
    f.result["uv"] = True
    assert ui.image_move==path and ui.uv_hit is not None, (ops.pass_status(ctx),ui.image_move)
    placement_controls()
    assert sum(h[0]==("uvscale",)+path for h in ui.hits)==4
    assert any(h[0]==("uvrotate",)+path for h in ui.hits)
    assert not any("UV enabled" in m[0] for m in ui.feedback)
    p._close_inspector()
    yield .5
    # Inject safe sample events through the production feedback path, then
    # click the actual animated card. No clipboard or application launch.
    p._feedback("O09")
    p._feedback("O09")
    yield .6
    review=("notice_action","review")
    assert sum(hit[0]==review for hit in ui.hits)==1
    f.click(review)
    yield .5
    assert ui.tab=="mask"
    p._feedback("G10")
    yield .6
    f.click(("notice_action","duplicate"))
    yield .5
    assert ui.tab=="picture" and ui.entry and ui.entry["kind"]=="preset"
    assert ui.entry["target"]=="LOOK"
    p._finish_entry(ui)
    yield .4
    f.result["notice_actions"]=["Enable", "Review", "Duplicate"]
    folder = Path(f.folder.name)
    before = set(folder.glob("*.png"))
    for key in (("save",),("notice_action","save_as")):
        if key[0]=="notice_action":
            p._feedback("A06")
            yield .55
        f.click(key)
        yield .9
        browsers = [(w,a) for w in ctx.window_manager.windows for a in w.screen.areas if a.type=="FILE_BROWSER"]
        assert len(browsers)==1 and set(folder.glob("*.png"))==before, (browsers,ui.feedback)
        win, area = browsers[0]
        with ctx.temp_override(window=win,area=area,region=next(r for r in area.regions if r.type=="WINDOW")):
            browser=area.spaces.active
            assert browser.params.filename.endswith(".png")
            operator=browser.active_operator
            assert operator.file_format=="PNG" and operator.color_depth=="16"
            assert operator.color_mode=="RGBA"
            formats=bpy.ops.crypto_color.save_as.get_rna_type().properties["file_format"]
            f.result["save_formats"]=[v.identifier for v in formats.enum_items]
            assert {"OPEN_EXR","JPEG","PNG","TIFF"} <= set(f.result["save_formats"])
            bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".save.png")))
            operator.file_format="JPEG"
            assert operator.color_mode=="RGB" and operator.color_depth=="8"
            operator.file_format="OPEN_EXR"
            assert operator.color_depth=="32"
            bpy.ops.file.cancel()
        yield .45
        assert set(folder.glob("*.png"))==before
    f.result["notice_actions"].append("Save")
    yield 2.8
    assert not any(hit[0] in {review,("notice_action","duplicate"),("notice_action","save_as")} for hit in ui.hits)
    assert not any(row[4] in {"O09","G10","A06"} for row in ui.feedback)
    f.result["notice_expiry"]=True
    dest=folder/"chosen"/"custom"
    assert bpy.ops.crypto_color.save_as(filepath=str(dest)) == {"FINISHED"}, ui.feedback
    assert dest.with_suffix(".png").read_bytes()[:8]==b"\x89PNG\r\n\x1a\n"
    assert st.out_dir==expected[3]
    f.result.update(save=True,ok=True)


f.steps = exercise()
