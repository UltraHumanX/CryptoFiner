"""Opt-in visual walk. Capture the real editor apart from timing benchmarks."""
import json
import time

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
                  scroll_max=ui.scroll_max, boxes=[ui.box,ui.side_box,ui.advanced_box,ui.sheet_box])
    states.append(record)
    with f.output.with_suffix(".ux.jsonl").open("a",encoding="utf8") as file:
        file.write(json.dumps(record,default=str)+"\n")


def exercise():
    p, ui, scene, st, bpy = f.p, f.p.ui, f.scene, f.settings, f.bpy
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
    yield from capture("before-render")
    assert bpy.ops.render.render("INVOKE_DEFAULT") == {"RUNNING_MODAL"}
    yield from capture("rendering",1.)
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

    def section(*keys):
        for key in ("light","gradients","levels","effects","settings","background",
                    "mask_tune","mask_selection","mask_levels"):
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
        g.color_a=(.2,.36,.83)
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
        yield from capture(name)
        if index:
            f.click(("inspector_choice","mode",*path))
            yield from capture("blend-menu")
            assert ui.sheet
            action("dismiss")
            yield .4
        p._close_inspector()
        yield .45
    action("tab",0)
    section()
    yield from capture("global-folded-sections")
    for key in ("light","levels","effects","settings","background"):
        section(key)
        yield from capture("global-"+key)
        if ui.scroll_max>1:
            ui.scroll=ui.scroll_max
            yield from capture("global-"+key+"-end")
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
    action("fold")
    yield from capture("compact")
    action("fold")
    yield .5
    p._feedback("A06")
    yield from capture("save-notice")
    while f.grade.busy():
        assert time.monotonic()<deadline
        yield .05
    f.result.update(ok=True)


f.steps=exercise()
