"""Opt-in visual walk. Capture the real editor apart from timing benchmarks."""
import json
import time
import numpy as np

import blender_rapid_tabs as f


def capture(name, delay=.55):
    p, ui = f.p, f.p.ui
    f.area.tag_redraw()
    yield delay
    states = f.result.setdefault("ux", [])
    name = f"{len(states)+1:02d}-{name}"
    path = f.output.with_suffix(f".{name}.png")
    assert f.bpy.ops.screen.screenshot(filepath=str(path)) == {"FINISHED"}
    assert path.is_file() and path.stat().st_size
    record = dict(shot=path.name, tab=ui.tab, folded=ui.folded, scale=ui.overlay_scale,
                  hits=sorted({key[0] for key,*_ in ui.hits}), scroll=ui.scroll,
                  scroll_max=ui.scroll_max, boxes=[ui.box,ui.side_box,ui.advanced_box,ui.settings_box,ui.sheet_box])
    states.append(record)
    with f.output.with_suffix(".ux.jsonl").open("a",encoding="utf8") as file:
        file.write(json.dumps(record,default=str)+"\n")


def fold_check():
    """Compare the painted card (excluding the footer) with its fold spring."""
    p, ui = f.p, f.p.ui
    frames = []
    original = p.Canvas.shape
    def trace(c,x,y,w,h,fill,*args,**kwargs):
        if not c.dry and fill is p.PANEL and ui.box and 0<c.fold<1:
            left,bottom,width,height = ui.box
            if abs(w-width)<.1 and abs(x-left)<.1 and abs(y+h-bottom-height)<.1:
                frames.append((1000*(time.perf_counter()-start),c.fold,h))
        return original(c,x,y,w,h,fill,*args,**kwargs)
    u = ui.overlay_scale
    full = ui.box[3]-(p.design.FOOTER_HEIGHT+p.design.OPTION_GAP)*u
    cap = p.design.HEADER_HEIGHT*u
    p.Canvas.shape = trace
    try:
        for target in (True,False):
            frames.clear()
            start = time.perf_counter()
            f.click(("fold",))
            if target:yield from capture("compact")
            else:yield .55
            assert ui.folded == target and frames
            error = max(abs(h-(full+(cap-full)*phase)) for _,phase,h in frames)
            f.result.setdefault("panel_fold",[]).append(dict(folded=target, frames=len(frames),
                first_ms=round(frames[0][0],2), max_error_px=round(error,3)))
            assert error < .5, f.result["panel_fold"]
    finally:
        p.Canvas.shape = original


def swatch_check():
    """Measure the rim independently of the fill on the actual GPU."""
    import gpu
    from types import SimpleNamespace
    p=f.p
    off=gpu.types.GPUOffScreen(144,48,format="RGBA32F")
    blend=gpu.state.blend_get()
    try:
        with off.bind():
            fb=gpu.state.active_framebuffer_get()
            fb.clear(color=(0.,0.,0.,0.))
            c=p.Canvas(SimpleNamespace(width=144,height=48),1.)
            c.dry=False
            for i,phase in enumerate((0.,.5,1.)):
                p._swatch_shape(c,(12+48*i,12,25,25),p.PANEL,phase)
            samples=np.array(fb.read_color(0,0,144,48,4,0,"FLOAT"))
            fb.clear(color=(1.,1.,1.,1.))
            p._swatch_shape(c,(12,12,25,25),(1.,1.,1.,1.),handle=True)
            white=np.array(fb.read_color(24,24,16,1,4,0,"FLOAT"))[0,:,0]
            fb.clear(color=(0.,0.,0.,0.))
            # Only red and green match in the off-white rim (#F1F1F2).
            # Compare those channels through the entire circle, including the rim.
            p._swatch_shape(c,(12,12,25,25),(1.,0.,0.,1.),1.,end=(0.,1.,0.,1.),split=True)
            split=np.array(fb.read_color(0,0,48,48,4,0,"FLOAT"))
    finally:
        off.free()
        gpu.state.blend_set(blend)
    np.testing.assert_allclose(samples[24,24::48,:3],np.tile(np.array(p.PANEL[:3])**2.2,(3,1)),atol=1e-5)
    alpha=samples[:,:,3].reshape(48,3,48).transpose(1,0,2)
    # The first outer pixel has identical coverage on four sides. The peak
    # must move to the next pixel while the fill stays put.
    for row in alpha:
        assert np.isfinite(row).all()
        np.testing.assert_allclose(row,row.T,atol=.002)
    idle,mid,active=alpha[:,24,37:40]
    assert 0<idle[0]<.3 and active[1]>active[0] and mid[1]>idle[1]
    assert np.argmax(active)==np.argmax(idle)+1
    assert white[0]>.999 and white[-1]>.999 and white.min()<.90,white
    np.testing.assert_allclose(split[29,19],(1,0,0,1),atol=1.e-5)
    np.testing.assert_allclose(split[19,29],(0,1,0,1),atol=1.e-5)
    np.testing.assert_allclose(split[:,:,3],alpha[2],atol=.002)
    np.testing.assert_allclose(split[:,:,0],split[:,:,1].T,atol=.002)
    assert 0.<split[24,24,0]<1., "Expected a smooth diagonal without a gap"
    f.result["swatch_edge"]=dict(offset_px=1,opacity=alpha[:,24,37:40].round(4).tolist(),
                                 white_handle_contrast=float(1-white.min()),diagonal_split=True)


def inline_check():
    """Measure the owner's copy with Blender's font, including the action gutter."""
    p=f.p
    labels=[(*p.notices.RENDER,""),
            ("No Cryptomatte Data","Enable missing passes","Enable"),
            ("No Objects in the Scene","Add a mesh to start","Add"),
            ("Light Passes Are Off","Enable before rendering","Enable"),
            ("UV Pass Is Off","Required for mapping","Enable"),
            ("Image Unavailable","Try a PNG, JPEG, or EXR","Browse")]
    widest=0.
    for scale in p.SCALE_OPTIONS:
        u=scale/100
        font=p.design.TYPE_BODY*u
        for title,hint,action in labels:
            button=p._width(action,font)/u+44 if action else 0
            width=max(p._width(text,font) for text in (title,hint))/u+button
            widest=max(widest,width)
            assert width<=p.WIDTH-2*p.design.HEADER_INSET-48,(title,scale,width)
    f.result["inline"]=dict(scales=list(p.SCALE_OPTIONS),max_width=widest)


def inline_gutters(key, box, bottom):
    p=f.p
    _,x,y,w,h,_=next(hit for hit in reversed(p.ui.hits) if hit[0]==key)
    left,base,width,_=box
    u=p.ui.overlay_scale
    right=(left+width-x-w)/u
    foot=(y-base)/u-bottom
    assert abs(right-16)<.1 and abs(foot-16)<.1,(key,right,foot)
    assert abs(h/u-40)<.1 and f.hit(key)
    f.result["inline"][key[0]+"-"+key[1] if len(key)>1 else key[0]]=[round(right,2),round(foot,2)]


def empty_object_notices():
    """Use a throwaway data source for the panel without clearing the render scene's masks."""
    p,bpy=f.p,f.bpy
    empty=bpy.data.scenes.new("Empty objects check")
    ctx=f.SimpleNamespace(scene=empty,view_layer=empty.view_layers[0])
    draw=p._expanded_panel
    try:
        setattr(ctx.view_layer,p.PASS_PROPS[empty.crypto_color.layer],False)
        p._expanded_panel=lambda c,context,settings,*args:draw(c,ctx,empty.crypto_color,*args)
        for name,key in (("empty-scene",("notice_action","add_mesh")),("missing-masks",("passes",))):
            if name=="missing-masks":
                empty.collection.objects.link(next(obj for obj in f.scene.objects if obj.type=="MESH"))
            f.area.tag_redraw()
            yield .7
            inline_gutters(key,p.ui.box,p.design.FOOTER_HEIGHT+p.design.OPTION_GAP)
            assert bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(f".{name}.png")))=={"FINISHED"}
    finally:
        p._expanded_panel=draw
        bpy.data.scenes.remove(empty)


def exercise():
    p, ui, scene, st, bpy = f.p, f.p.ui, f.scene, f.settings, f.bpy
    swatch_check()
    inline_check()
    layer = f.ctx.view_layer
    scene.cycles.samples = 512
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    layer.use_pass_uv = layer.use_pass_cryptomatte_object = True
    st.layer = "CryptoObject"
    layer.update_render_passes()
    f.area.spaces.active.image = bpy.data.images["Render Result"]
    f.ctx.preferences.view.render_display_type = "NONE"
    ui.folded = False
    ui.tab = "mask"
    yield from empty_object_notices()
    yield from capture("before-render")
    ui.tab = "picture"
    assert bpy.ops.render.render("INVOKE_DEFAULT") == {"RUNNING_MODAL"}
    yield from capture("rendering",1.)
    ui.tab = "mask"
    deadline = time.monotonic()+120
    while not f.ops.read_count or f.ops.rendering() or f.grade.busy():
        assert time.monotonic()<deadline, "Waiting for render"
        yield .08
    f.area.spaces.active.image = f.ops.viewer_image()
    bpy.ops.image.view_all(fit_view=True)
    i=max(range(len(st.items)),key=lambda i:st.items[i].pixels)
    item=st.items[i]
    ui.list_top=max(0,i-1)
    p._select_mask(st,i)

    settings_groups=("preferences","render_passes","color_management","storage")

    def section(*keys):
        for key in ("light","gradients","levels","effects","background",
                    *settings_groups,"mask_tune","mask_selection","mask_levels"):
            ui.open[key]=key in keys
        ui.scroll=0.

    def action(*key):
        p._act(f.ctx,key)
        f.area.tag_redraw()

    section()
    ui.no_active=True
    yield from capture("objects-no-selection")
    ui.no_active=False
    yield from capture("objects-selected")
    action("mark_all")
    yield from capture("objects-multiple")
    action("mark_all")
    section("mask_levels")
    yield from capture("object-curves")
    ui.scroll=ui.scroll_max
    yield from capture("object-curves-end")
    section("mask_tune")
    yield from capture("object-light")
    ui.scroll=ui.scroll_max
    yield from capture("object-light-end")
    action("tab",2)
    yield from capture("layers-empty")
    for paint in ("SOLID","GRADIENT","IMAGE"):
        g=item.layers.add()
        g.paint=paint
        g.enabled=paint!="SOLID"
        g.opacity=75.
        g.color_a=p.PANEL[:3] if paint=="SOLID" else (.2,.36,.83)
    item.layer_index=2
    f.grade.request(scene)
    yield from capture("layers-filled")
    path=("mask",i,"layer:2")
    f.click(("more",)+path)
    yield from capture("layer-actions")
    assert ui.sheet
    action("dismiss")
    yield .4
    p._inspect(st,path)
    yield from capture("image-upload")
    ui.upload_error=path
    yield from capture("image-error")
    # A screenshot can land on the last fraction of a pixel of the rebound.
    # Measure resting margins only after the actual height spring stops.
    end=time.monotonic()+2.
    while ui.anim.moving(("inspector","height")):
        assert time.monotonic()<end,"Image warning did not settle"
        yield .02
    inline_gutters(("notice_action","browse",*path),ui.side_box,0)
    ui.upload_error=None
    layer.use_pass_uv=False
    yield from capture("uv-disabled")
    layer.use_pass_uv=True
    p._close_inspector()
    yield .45
    for index,name in ((0,"solid-disabled"),(1,"gradient")):
        item.layer_index=index
        path=("mask",i,f"layer:{index}")
        p._inspect(st,path)
        if index:
            yield .55
            f.click(("gcolor",*path,0))
            yield .35
            assert p._palette_index(st,path,p._colors(st))==0
        yield from capture(name)
        if index:
            f.click(("inspector_choice","mode",*path))
            yield from capture("blend-menu")
            assert ui.sheet
            old_mode=item.layers[index].mode
            p._image_key(f.ctx,"END")
            yield .3
            assert ui.image_cursor==len(ui.sheet[2])-1
            f.hit(("option",ui.image_cursor))
            p._image_key(f.ctx,"ESC")
            assert not ui.sheet and item.layers[index].mode==old_mode
            yield .4
        p._close_inspector()
        yield .45
    action("tab",0)
    section()
    yield from capture("global-folded-sections")
    section("gradients")
    f.area.tag_redraw()
    yield .6
    f.check_divider_gap(("addlayer","picture"),"levels")
    bpy.ops.screen.screenshot(filepath=str(f.output.with_suffix(".global-layers.png")))
    for key in ("light","levels","effects","settings",*settings_groups,"background"):
        if key=="settings":
            section()
            yield from capture("settings-button")
            action("open_settings")
        elif key in settings_groups:
            section(key)
            ui.settings_reveal=key
        else:
            if ui.settings_open:
                action("close_settings")
            section(key)
        yield from capture("global-"+key)
        if key=="effects" and not st.glare:
            f.check_divider_gap(("glare",),"background",p.design.SWITCH_INSET)
        if key=="storage":
            ui.settings_scroll=ui.settings_scroll_max
            yield from capture("global-storage-end")
            last=("clear_unused",) if ui.storage_snapshot and ui.storage_snapshot[1] else ("refresh_storage",)
            f.hit(last)
            bottom=next(y for k,x,y,*_ in ui.hits if k==last)
            gap=(bottom-ui.settings_box[1])/ui.overlay_scale
            assert abs(gap-p.design.SECTION_BOTTOM)<.1,gap
            f.result["scroll_end_gap"]=round(gap,2)
        elif not ui.settings_open and ui.scroll_max>1:
            ui.scroll=ui.scroll_max
            yield from capture("global-"+key+"-end")
        for first,second in {"preferences":[("compare_magnet","show_tooltips"),("show_tooltips","reduce_motion")],
                             "render_passes":[("uv_pass","light_setup"),("light_setup","shadow_pass")],
                             "background":[("bg_enable","bg_output")]}.get(key,()):
            positions={k[0]:y for k,x,y,*_ in ui.hits}
            delta=(positions[first]-positions[second])/ui.overlay_scale
            assert abs(delta-p.design.SWITCH_STEP)<.1,(first,second,delta)
            f.result.setdefault("switch_steps",{})[first]=round(delta,2)
    scene.ccb_preview.enabled=True
    yield from capture("background-on")
    scene.ccb_preview.enabled=False
    section("effects")
    action("glare")
    yield from capture("bloom")
    action("clip")
    yield from capture("clipping")
    action("clip")
    action("glare")
    yield .65
    p._toggle_wipe(scene)
    yield from capture("compare")
    p._toggle_wipe(scene)
    yield from fold_check()
    p._feedback("A06")
    yield from capture("save-notice")
    deadline=time.monotonic()+80
    while f.grade.busy():
        assert time.monotonic()<deadline
        yield .05
    def viewer():
        image=f.ops.viewer_image()
        pixels=np.empty(len(image.pixels),np.float32)
        image.pixels.foreach_get(pixels)
        return pixels
    reference=viewer()
    p._toggle_wipe(scene)
    yield .6
    assert ui.wipe == .5 and ui.wipe_zone and any(k == ("wipe",) for k,*_ in ui.hits)
    assert np.array_equal(reference, viewer())
    p._toggle_wipe(scene)
    assert ui.wipe is None and "wipe_texture" not in p._gpu
    action("tab",1)
    section("mask_levels")
    yield .7
    ui.scroll=ui.scroll_max
    f.area.tag_redraw()
    yield .5
    data=next(d for k,*_,d in ui.hits if k==("graph",))
    x,y,w,h=data[:4]
    q=round(x+.42*w),round(y+.57*h)
    assert p._find(*q)[0]==("graph",)
    ui.keep_hover=time.perf_counter()+2.5
    f.g.test_select(None,f.ctx,(q[0]-20,q[1]))
    yield p.motion.TIP_DELAY+.3
    assert ui.last_tip and "Right-click" in ui.last_tip[1]
    f.g.test_select(None,f.ctx,q)
    assert ui.tip_due is not None, "A moving pointer left stale help on the graph"
    yield .35
    assert not ui.last_tip
    yield p.motion.TIP_DELAY
    assert ui.last_tip and ui.last_tip[0]==q
    f.g.invoke(None,f.ctx,f.event(*q))
    f.g.exit(None,f.ctx,False)
    yield .5
    assert not ui.last_tip, "Curve help returned after the click without a new hover"
    ui.scroll=ui.scroll_max
    yield from capture("curve-coordinates")
    key=("curve_field",i,ui.curve_selection,1)
    f.hit(key)
    p._curve_press(scene,key)
    e=dict(kind="curve_field",key=key,target=ui.curve_edit,step_scene=scene,text="0.673",pos=5,anchor=0)
    p._curve_commit(scene,e,"0.673")
    yield .45
    p._curve_press(scene,key)
    e["target"]=ui.curve_edit
    saved=item.curves
    assert abs(ui.curve_edit["value"]-.673)<1e-6
    p._preview_entry_step(f.ctx,ui,e,1,True,False)
    assert item.curves!=saved
    p._end_entry_steps(ui,e,True)
    assert item.curves==saved
    ui.curve_edit=None
    assert "Right-click" in p._control_tip(("graph",),st)
    selected=ui.curve_selection
    f.right_click_point(i,0)
    assert item.curves==saved and ui.curve_selection==selected
    f.right_click_point(i,selected[3])
    yield .045
    assert not any(key[0]=="curve_field" for key,*_ in ui.hits)
    yield .45
    assert ui.curve_selection is None and ui.removed_point is None
    section()
    path=("mask",i,"layer:1")
    p._inspect(st,path)
    yield .65
    def layout():
        return (getattr(ui,"main_position",None),getattr(ui,"side_position",None),ui.inspector,ui.advanced,ui.scroll)
    before=layout()
    ui.inspecting=True
    yield from capture("panels-hidden")
    assert not ui.hits
    ui.inspecting=False
    yield from capture("panels-restored")
    assert before==layout()
    f.click(("inspector_choice","mode",*path))
    yield .5
    p._image_key(f.ctx,"END")
    p._image_key(f.ctx,"UP_ARROW")
    yield from capture("menu-keyboard")
    assert ui.image_cursor==len(ui.sheet[2])-2
    f.hit(("option",ui.image_cursor))
    selected=ui.sheet[2][ui.image_cursor][0]
    p._image_key(f.ctx,"RET")
    yield .4
    assert not ui.sheet and item.layers[1].mode==selected
    p._close_inspector()
    yield .45
    old_scale=p._scale_percent(f.ctx)
    try:
        p._set_scale(f.ctx,max(p.SCALE_OPTIONS))
        section("mask_tune")
        yield from capture("large-interface")
        assert ui.hits and not ui.size_hidden
    finally:p._set_scale(f.ctx,old_scale)
    action("tab",0)
    section("effects")
    if not st.glare:action("glare")
    yield .65
    ui.scroll=ui.scroll_max
    yield from capture("bloom-color")
    f.check_divider_gap(("glarepick",),"background")
    hit=next(h for h in ui.hits if h[0]==("glarepick",))
    assert abs(hit[3]-p.design.SETTING_WIDTH*ui.overlay_scale)<.01
    assert abs(hit[4]-p.design.FIELD_HEIGHT*ui.overlay_scale)<.01
    f.click(("glarepick",))
    yield from capture("bloom-picker")
    assert p._wheel_active(ui) and ui.sheet[3]["target"]==(("picture",),"glare_tint")
    f.hit(("wheel_hex",))
    original=tuple(st.glare_tint)
    p._wheel_write(st,ui.sheet[3],(.23,.42,.94))
    assert np.allclose(st.glare_tint,(.23,.42,.94))
    p._wheel_write(st,ui.sheet[3],original)
    f.click(("dismiss",))
    yield .4
    assert tuple(st.glare_tint)==original
    action("glare")
    while f.grade.busy():
        assert time.monotonic()<deadline
        yield .05
    action("tab",1)
    section()
    yield .55
    p._inspect(st,path)
    yield .55
    try:
        for scale in (100,max(p.SCALE_OPTIONS)):
            p._set_scale(f.ctx,scale)
            f.area.tag_redraw()
            yield .55
            f.click(("gpick",*path))
            yield from capture(f"add-color-{scale}")
            f.hit(("wheel_add",))
            assert not any(key==("wheel_reset",) for key,*_ in ui.hits)
            f.click(("wheel_fold",))
            yield .55
            assert not any(key==("wheel_add",) for key,*_ in ui.hits)
            f.click(("wheel_fold",))
            yield .55
            f.hit(("wheel_add",))
            f.click(("dismiss",))
            yield .5
    finally:
        p._set_scale(f.ctx,old_scale)
    f.result.update(ok=True)


f.steps=exercise()
