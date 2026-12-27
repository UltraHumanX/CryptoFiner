"""Exercise section transitions and menus on a moved main panel."""
from pathlib import Path
import sys
import traceback

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"m02"))
import blender_rapid_tabs as f

errors=[]
original=f.p._draw_panel
def watch(context):
    try:
        original(context)
    except Exception:
        errors.append(traceback.format_exc())
        raise
f.p._draw_panel=watch
header=f.p._header
pixels=[]
def check_surface(c,settings,compact=False):
    gpu=f.p.gpu
    x,y,w,h=f.p.ui.box
    ox,oy,_,_=gpu.state.viewport_get()
    # Blender 5.3 Vulkan can crash on RGB readback. Read RGBA and compare RGB only.
    buf=gpu.state.active_framebuffer_get().read_color(ox+int(x+w*.5),oy+int(y+h-8*c.u),1,1,4,0,"FLOAT")
    pixels.append(tuple(round(float(buf[0][0][i]),4) for i in range(3)))
    return header(c,settings,compact)
f.p._header=check_surface


def exercise():
    p=f.p
    ui=p.ui
    ui.tab="picture"
    ui.folded=False
    ui.open["gradients"]=False
    ui.open["light"]=True
    f.area.tag_redraw()
    yield .6
    for location in ("default","corner"):
        if location=="corner":
            # Offset now takes one more row. Reveal the first section after
            # editing a layer, just as a user would scroll back to the top.
            ui.scroll=0
            f.area.tag_redraw()
            yield .45
            f.click(("section","light"))
            yield .55
            ui.main_position=(f.region.width-ui.box[2]-8*ui.overlay_scale,f.region.height-8*ui.overlay_scale)
            f.area.tag_redraw()
            yield .3
        for delay in (.48,.12,.08,.52):
            f.click(("section","gradients"))
            yield delay
            assert not errors,errors[:1]
            assert ui.box and f.hit(("fold",))
        f.click(("section","gradients"))
        yield .55
        if location=="default":
            f.click(("addlayer","picture"))
            yield .4
            assert ui.sheet and ui.sheet_box
            f.click(("option",1))
            yield .7
            assert f.settings.layers[0].paint=="GRADIENT"
            f.settings.layers[0].opacity=50.
            f.click(("close_inspector",))
            yield .45
        assert not errors,errors[:1]
        assert len(f.settings.layers)
        key=("choice","mode","picture","layer:0")
        f.click(key)
        yield .45
        assert ui.sheet and ui.sheet_box
        f.click(("option",1))
        yield .45
        assert not errors and not ui.sheet and f.hit(("fold",)),errors[:1]
        f.click(("section","gradients"))
        yield .55
        assert not errors and not ui.open["gradients"],errors[:1]
    f.click(("section","light"))
    yield .55
    ui.main_position=(ui.box[0]-80,ui.box[1]+ui.box[3])
    f.area.tag_redraw()
    yield .4
    for name in ("light","gradients","levels","effects","settings","light"):
        key=("open_settings",) if name=="settings" else ("section",name)
        if not any(k==key for k,*_ in ui.hits):
            ui.scroll=0 if name=="light" else ui.scroll_max
            f.area.tag_redraw()
            yield .3
        f.click(key)
        gen=ui.anim.generation
        yield .14
        assert ui.anim.generation>gen and ui.box and f.hit(("fold",)),name
        yield .46
        if name=="settings":
            f.click(("close_settings",))
            yield .45
    f.click(("looks",))
    yield .35
    assert ui.sheet and ui.sheet_box
    assert not errors,errors[:1]
    f.result["samples"]=len(pixels)
    f.result["colors"]=list(set(pixels))[:10]
    assert len(pixels)>20 and max(pixels[0])<.15 and all(max(abs(a-b) for a,b in zip(rgb,pixels[0]))<.01 for rgb in pixels),f.result
    f.result["ok"]=True


f.steps=exercise()
