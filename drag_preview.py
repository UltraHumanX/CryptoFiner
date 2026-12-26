"""One full-resolution display-stack replay for all fill editing.

The native compositor supplies the straight display input and final Viewer.
Stationary fills are sampled once inside the affected region. Every preview
replays their ordered blend operations around the edited fill; native Blender
commits the final image when the edit ends.
"""
import sys
from types import SimpleNamespace

import numpy as np
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from . import grade, ops, gradient_mask, uv_preview

draws = 0
FILL_MODES = {name: i for i, name in enumerate(("NORMAL","SCREEN","SOFT_LIGHT","COLOR",
    "DARKEN","MULTIPLY","PLUS_DARK","BURN","LIGHTEN","ADD","DODGE","OVERLAY",
    "HARD","DIFFERENCE","EXCLUSION","HUE","SATURATION","LUM","VIVID"))}
LIMIT = (1024 if sys.platform == "darwin" else 512) * 1024**2
# Global, current object and one selected layer per scope. The four slots
# share stationary pixels. Keep the per-edit workspace cap independent.
_ready = {}
# Retired slots are never readable by input. Each may be refreshed once,
# in place of rebuilding that slot, during a settled layout.
_refresh = {}
_reuse = None
_viewer_cache = None
_warm_attempt = {}
_picked_fill = None
_deleted_fill = None


def clear_cache():
    global _reuse,_viewer_cache,_picked_fill,_deleted_fill
    _deleted_fill=None
    _picked_fill=None
    _ready.clear()
    _refresh.clear()
    _warm_attempt.clear()
    _reuse=_viewer_cache=None
    uv_preview.clear_sources()


def _edit_key(scene,path,g,adjustment,all_objects,targets):
    kind='fill' if g is not None else 'feather' if adjustment=='feather' else 'adjustment'
    return (scene.session_uid,ops.mask_map_version,tuple(path),kind,bool(all_objects),
            tuple(sorted(targets)) if all_objects or kind=='feather' else ())


def _ready_key(scene,path,g,adjustment,all_objects,targets):
    return (_edit_key(scene,path,g,adjustment,all_objects,targets),grade._compositing['started'],grade._compositing['finished'])


def _ready_slot(key):
    edit=key[0]
    path=edit[2]
    if path==("picture",) and edit[3]=="adjustment":return "global"
    if path[0]=="picture":return "global_layer"
    if len(path)>2:return "layer"
    if edit[3]=="feather":return "feather"
    return "local"


def is_global_adjustment(state):
    return state.get("raw_input") and state.get("edit_key", ())[2:4]==(("picture",),"adjustment")


def is_fill_preview(state):
    return state.get("edit_key", ())[3:4]==("fill",)


def _prune_ready(scene):
    generation=(scene.session_uid,ops.mask_map_version)
    revision=(grade._compositing['started'],grade._compositing['finished'])
    for slot,(key,_state) in tuple(_ready.items()):
        if key[0][:2]!=generation or key[1:]!=revision:
            _ready.pop(slot,None)
    for slot,key in tuple(_warm_attempt.items()):
        if key[0][:2]!=generation or key[1:]!=revision:
            _warm_attempt.pop(slot,None)


def _needs_warm(key):
    slot=_ready_slot(key)
    ready=_ready.get(slot)
    return (ready is None or ready[0]!=key) and _warm_attempt.get(slot)!=key


def _viewer_key(scene,viewer):
    return (scene.session_uid,ops.mask_map_version,grade._compositing['started'],
            grade._compositing['finished'],viewer.session_uid,tuple(viewer.size))


def _check_viewer(viewer):
    # Replacing or resizing the Viewer need not start a compositor job.
    if _viewer_cache is not None and _viewer_cache[0][-2:]!=(viewer.session_uid,tuple(viewer.size)):
        clear_cache()


def _viewer_pixels(scene,viewer):
    global _viewer_cache
    _check_viewer(viewer)
    key=_viewer_key(scene,viewer)
    if _viewer_cache is None or _viewer_cache[0]!=key:
        pixels=np.empty((viewer.size[1],viewer.size[0],4),np.float32)
        viewer.pixels.foreach_get(pixels.ravel())
        _viewer_cache=(key,pixels)
    return _viewer_cache[1]


def _signature(scene, moving=None):
    s=scene.crypto_color
    owners=[]
    for owner in (s,*s.items):
        data=ops.stack_values(owner)
        data.pop('layer_index',None)
        if moving is not None and owner == s:
            # Only these fields are baked into the gradient tile. Every
            # other dependency, including layer order and mode, must match.
            layer=data['layers'][moving]
            for field in ('angle','scale','offset','color_a','color_b','alpha_a','alpha_b',
                          'pos_a','pos_b','stops','opacity'):
                layer.pop(field)
        data.update(grad1=ops.gradient_values(owner.grad1),grad2=ops.gradient_values(owner.grad2))
        if owner!=s:
            data.update(name=owner.name,enabled=owner.enabled,feather=owner.feather,bbox=tuple(owner.bbox),
                        neutral=tuple(owner.neutral),typical=tuple(owner.typical),
                        color=tuple(owner.color),mix=owner.mix_mode,fill=owner.fill,hue=owner.hue,
                        saturation=owner.saturation,keep=owner.keep_light,fill_type=owner.fill_type,
                        ramp=ops.gradient_values(owner.ramp))
        owners.append(data)
    return (ops._prefix_signature(scene),s.grain,s.compare,s.scene_gamma,repr(owners))


def _replay_factors(scene, alpha, prefix):
    """Private per-build lookup. Native compositor masks take precedence."""
    factors = {}
    session = ops.lighting_for(scene) if scene.crypto_color.light_pass else None
    if (session is not None and session.mask_version == ops.mask_map_version
            and session.mixer.base.shape[:2] == alpha.shape and session.preview_factors):
        factors.update(session.preview_factors)
    if prefix is not None and prefix[0][0] == scene.session_uid and prefix[1].shape[:2] == alpha.shape:
        for item in scene.crypto_color.items:
            native = prefix[2].get(item.name)
            if native is not None and native[0] == item.feather:
                factors[item.name] = native
    return factors


def _coverage(item, alpha, factors):
    cached = factors.get(item.name)
    if cached is not None and cached[0] == item.feather:
        _, mask, window = cached
        if mask.shape == alpha[window].shape:
            return mask, window
    stored = ops.preview_masks.get(item.name)
    if stored is not None:
        coverage = gradient_mask.factor(*stored, alpha, item.feather)
        if coverage is not None:
            factors[item.name] = (item.feather, *coverage)
        return coverage


def _line(g, box, size):
    x,y,cs,sn,length,_ = grade.gradient_line(g, box, size)
    length = max(length,1.)
    return (x,y,cs/length,sn/length)


def _ramp(g):
    if g.paint == "IMAGE":
        return ((0.,0.,0.,0.,g.opacity/100),)
    points = grade.gradient_points(g)
    if g.paint == "SOLID":
        points = points[:1]
    return tuple((*color, pos, opacity*g.opacity/100) for _,pos,color,opacity in points)


def _sample_ramp(g, box, size, window, half, mask):
    y,x = window
    ramp = _ramp(g)
    shape = (y.stop-y.start,x.stop-x.start)
    color = np.broadcast_to(np.array(ramp[0][:3],np.float32),(*shape,3)).copy()
    opacity = np.full(shape,ramp[0][4],np.float32)
    if len(ramp) > 1:
        cx,cy,dx,dy = _line(g,box,size)
        u = np.arange(x.start,x.stop,dtype=np.float32)+.5
        v = size[1]-.5-np.arange(y.start,y.stop,dtype=np.float32)[:,None]
        if half:
            for coord,length in ((u,size[0]),(v,size[1])):
                coord /= length
                coord.view(np.uint32)[:] &= np.uint32(0xffffe000)
                coord *= length
        u -= cx
        v -= cy
        t = np.clip(np.hypot(u,v)*(2*np.hypot(dx,dy)) if g.kind == "RADIAL" else u*dx+v*dy+.5,0,1)
        for a,b in zip(ramp,ramp[1:]):
            part = np.clip((t-a[3])/max(b[3]-a[3],1e-4),0,1)
            color += part[...,None]*(np.asarray(b[:3],np.float32)-color)
            opacity += part*(b[4]-a[4])
    if mask is not None:
        opacity *= mask
    return np.ascontiguousarray(np.concatenate((color,opacity[...,None]),axis=2)[::-1])


def _intersection(coverage, window, active):
    if coverage is None:
        return None
    factor,(yy,xx) = coverage
    y,x = window
    top,bottom = max(y.start,yy.start),min(y.stop,yy.stop)
    left,right = max(x.start,xx.start),min(x.stop,xx.stop)
    if top >= bottom or left >= right:
        return False
    part = factor[top-yy.start:bottom-yy.start,left-xx.start:right-xx.start]
    selected = active[top-y.start:bottom-y.start,left-x.start:right-x.start]
    if not np.any((part != 0) & (selected != 0)):
        return False
    return part, (slice(top-y.start,bottom-y.start),slice(left-x.start,right-x.start))


def _tile_pixels(tile, bounds):
    """Only the moving fill and the current feather need padded rectangles."""
    if not tile:
        return tile
    part, region = tile
    if region == bounds:
        return part
    rows, cols = bounds
    result = np.zeros((rows.stop-rows.start, cols.stop-cols.start), part.dtype)
    src, dst = [], []
    for source, target in zip(region, bounds):
        begin, end = max(source.start,target.start), min(source.stop,target.stop)
        if begin >= end:
            return result
        src.append(slice(begin-source.start,end-source.start))
        dst.append(slice(begin-target.start,end-target.start))
    result[tuple(dst)] = part[tuple(src)]
    return result


def _raw_tile(coverage, window, active):
    # Share one exact, zero-copy intersection across both atlases and all layers.
    overlap = _intersection(coverage, window, active)
    if not overlap:
        return overlap
    part, (rows, cols) = overlap
    y, x = _tile_window(part)
    return part[y,x], (slice(rows.start+y.start,rows.start+y.stop),
                       slice(cols.start+x.start,cols.start+x.stop))


def _clean_base(settings):
    src = ops.preview_source
    if (src is None or grade.light_edits(settings) or src[0] != (settings.grade_view,settings.grade_look,settings.scene_exposure,settings.scene_gamma)
            or settings.g_temperature or settings.g_tint or settings.g_exposure or settings.g_hue
            or settings.g_saturation != 1 or settings.vignette or settings.glare or grade._tones_in_use(settings)):
        return None
    for item in settings.items:
        if item.enabled and (item.temperature or item.tint or item.exposure or
                item.mix_mode == "RAW" and (grade._material_tint(item) or item.fill or item.hue or item.saturation != 1)):
            return None
    return src[1]


def _mapped_image(settings, owner_index, layer_index):
    # Match grade._sync_layers. An unlinked Image Fill is dormant, e.g.
    # when Render Layers has no UV socket. A missing node is not evidence
    # that the layer is dormant: keep the normal preparation safeguards.
    tree = grade.tree_of(settings.id_data)
    key = "Global" if owner_index < 0 else str(owner_index)
    node = tree.nodes.get(grade.PREFIX + f"Layer {key} {layer_index}") if tree else None
    texture = node.inputs.get("Texture") if node else None
    return texture is None or texture.is_linked


def _operations(settings, selected, alpha, factors, window, active, raw_tiles=None):
    """Display order, including layer-group boundaries and actual intersections."""
    operations = []
    found = False
    for i,owner in enumerate((settings,*settings.items),-1):
        if i >= 0 and not owner.enabled:
            continue
        mask = domain = None
        if i >= 0:
            tile = _raw_tile(_coverage(owner,alpha,factors),window,active)
            if tile is False:
                continue
            if tile is None:
                return None
            mask,domain = tile
            if raw_tiles is not None:
                raw_tiles[owner.name] = tile
        box = (0.,0.,1.,1.) if i < 0 else tuple(owner.bbox)
        tint = grade._material_tint(owner) if i >= 0 else None
        if selected is not None and tint == selected:
            return None  # scene-linear material tint is upstream of the display cache
        if i >= 0 and owner.mix_mode != "RAW":
            amount = (tint.opacity*owner.stack_opacity/100 if tint.enabled else 0.) if tint else (0. if owner.fill_type == "GRADIENT" else owner.fill)
            if selected is None or amount or owner.hue or owner.saturation != 1:
                operations.append(dict(kind=4,mask=mask,domain=domain,amount=amount/100,brand=tuple(tint.color_a if tint else owner.color),
                                       hue=owner.hue,saturation=owner.saturation,neutral=tuple(owner.neutral),keep=owner.keep_light/100,owner=owner.name))
        legacy = [owner.grad1, owner.grad2]
        if i >= 0 and owner.fill_type == "GRADIENT":
            legacy.insert(0,owner.ramp)
        for g in legacy:
            if g == selected or (g.opacity and (g.enabled or i >= 0 and g == owner.ramp)):
                operations.append(dict(kind=int(g == selected),fill=g,box=box,mask=mask,domain=domain,owner=owner.name if i>=0 else ''))
                found |= g == selected
        layers = [g for j,g in enumerate(owner.layers) if g != tint and
                  (g == selected or g.enabled and g.opacity and
                   (g.paint != "IMAGE" or g.image and _mapped_image(settings,i,j)))]
        if not layers or not owner.stack_opacity and selected is not None:
            continue
        mode = -1 if owner.stack_mode == "PASS" else FILL_MODES[owner.stack_mode]
        operations.append(dict(kind=2,mode=mode))
        for g in layers:
            operations.append(dict(kind=int(g == selected),fill=g,box=box,mask=mask if mode == -1 else None,domain=domain,owner=owner.name if i>=0 else ''))
            found |= g == selected
        operations.append(dict(kind=3,mode=mode,amount=owner.stack_opacity/100,mask=mask if mode != -1 else None,domain=domain,owner=owner.name if i>=0 else ''))
    return operations if found or selected is None else None


def _tile_window(domain):
    # Only the extrema matter. Dense masks used to allocate two int64
    # arrays as long as the number of covered pixels for every layer.
    covered=domain!=0
    ys=np.flatnonzero(covered.any(axis=1))
    xs=np.flatnonzero(covered.any(axis=0))
    return slice(int(ys[0]),int(ys[-1])+1),slice(int(xs[0]),int(xs[-1])+1)


def _fits_replay(work, atlas, shared=None):
    """Charge each full precision atlas once across the four warm slots."""
    if work > LIMIT:
        return False
    used = work + atlas
    seen = set()
    textures = {id(shared)} if shared is not None else set()
    entries = [*_ready.values(), *_refresh.values()]
    if _reuse is not None:
        entries.append(_reuse)
    for _,state in entries:
        if id(state) in seen:
            continue
        seen.add(id(state))
        used += state.get('workspace_bytes', 0)
        texture = state.get('stationary_tex')
        if texture is not None and id(texture) not in textures:
            textures.add(id(texture))
            used += texture.width * texture.height * 16
    return used <= 4 * LIMIT


def _pack_tiles(tiles, shape):
    """Place only the affected part of each stationary fill in a single texture."""
    if not tiles:
        return (1,1),[]
    widths=[tile[1][1].stop-tile[1][1].start for tile in tiles]
    heights=[tile[1][0].stop-tile[1][0].start for tile in tiles]
    total=sum(w*h for w,h in zip(widths,heights))
    best=None
    for width in {max(widths),max(max(widths),int(np.ceil(np.sqrt(total)))),max(max(widths),4096),8192}:
        if width>8192:
            continue
        positions=[None]*len(tiles)
        x=y=row_height=used=0
        for i in sorted(range(len(tiles)),key=lambda i:heights[i],reverse=True):
            w,h=widths[i],heights[i]
            if x+w>width:
                x,y,row_height=0,y+row_height,0
            positions[i]=(x,y)
            x+=w
            used=max(used,x)
            row_height=max(row_height,h)
        height=y+row_height
        if height<=8192 and (best is None or used*height<best[0][0]*best[0][1]):
            best=((used,height),positions)
    # Wide repeated masks often fit side by side in vertical shelves. Fill
    # their gaps with smaller tiles without rotating any source pixels.
    # Bound first-fit work for large scenes and retain the row layout on ties.
    if len(tiles)<=64 and max(heights)<=8192:
        order=sorted(range(len(tiles)),key=widths.__getitem__,reverse=True)
        for limit in (max(heights),max(max(heights),int(np.ceil(np.sqrt(total)))),4096,8192):
            columns=[]
            positions=[None]*len(tiles)
            right=top=0
            for i in order:
                h=heights[i]
                for column in columns:
                    if column[1]+h<=limit:
                        break
                else:
                    if h>limit or right+widths[i]>8192:
                        break
                    column=[right,0]
                    columns.append(column)
                    right+=widths[i]
                positions[i]=tuple(column)
                column[1]+=h
                top=max(top,column[1])
            else:
                if best is None or right*top<best[0][0]*best[0][1]:
                    best=((right,top),positions)
    return best


def _handoff(scene,key,g,adjustment,control):
    """Carry one live fill across numeric edits on the full raw replay.

    The original atlas and prediction stay paired. Only the current operation
    table samples the live ramp. A second fill needs a new settled baseline.
    """
    signature,previous=_reuse
    edit=key[0]
    prior=previous['edit_key']
    if (prior[:2]!=edit[:2] or prior[3]=='feather' or edit[3]=='feather'
            or previous.get('adjustment')=='material_tint' or adjustment=='material_tint'
            or previous.get('curve_override') is not None or 'uv' in previous):
        return
    entering=edit[3]=='fill'
    if entering and prior==edit and not previous.get('live_fill'):
        return  # Keep the original cropped same-layer fast path.
    if not entering and prior[3]!='fill' and not previous.get('live_fill'):
        return
    path=edit[2] if entering else prior[2] if prior[3]=='fill' else previous['live_fill']
    if (not path or not str(path[-1]).startswith('layer:') or
            previous.get('live_fill',path)!=path or prior[3]=='fill' and prior[2]!=path):
        return
    settings=scene.crypto_color
    owner=settings
    if path[0]=='mask':
        if not 0<=path[1]<len(settings.items):return
        owner=settings.items[path[1]]
        if not owner.enabled:return
    index=int(path[-1][6:])
    if not 0<=index<len(owner.layers):return
    fill=owner.layers[index]
    if ((entering and fill!=g) or fill.paint not in {'SOLID','GRADIENT'} or not fill.enabled
            or not owner.stack_opacity or grade._material_tint(owner)==fill):
        return
    full=previous
    if not previous.get('live_fill') and not is_global_adjustment(previous):
        entry=_ready.get('global')
        if not entry or entry[0][0][:2]!=edit[:2] or entry[0][1]!=previous['revision']:return
        full=entry[1]
    if (not full.get('raw_input') or 'raw_previous_tex' not in full
            or full.get('curve_override') is not None or 'uv' in full
            or full.get('feather_tiles') or full['size']!=ops.preview_masks[None].shape[::-1]
            or full['offset']!=(0,0) or signature!=_signature(scene)):
        return
    slot=full['mode_slots'].get(fill.as_pointer())
    if slot is None or full['metadata'][0,slot,1]!=FILL_MODES.get(fill.mode):return
    mask=0
    if path[0]=='mask' and owner.stack_mode=='PASS':
        mask=next((i for i,(name,_,_) in enumerate(full['raw_masks'],1) if name==owner.name),0)
        if not mask:return
    if full is not previous:_ready.pop('global',None)
    if not full.get('live_fill'):
        full['metadata']=full['metadata'].copy()
        full['metadata'][0,slot]=(1,FILL_MODES[fill.mode],-1,0)
        full['metadata'][5,slot,2]=mask
        full['raw_revision']+=1
        full['live_fill']=path
        full.pop('fixed',None)
    box=tuple(owner.bbox) if path[0]=='mask' else (0.,0.,1.,1.)
    line=_line(fill,box,full['size'])
    full.pop('released',None)
    full.update(control=control,carry=True,prepared=True,shape=int(fill.kind=='RADIAL'),
                box=box,ramp=_ramp(fill),origin=line,current=line,adjustment=adjustment,
                path=edit[2],edit_key=edit)
    if full is not previous and prior[3]=='adjustment':
        # The last edit used a cropped object slot. Refresh only parameters.
        full['adjustment']='warm'
        adjust(scene,SimpleNamespace(drag_preview=full))
        full['adjustment']=adjustment
    return full


def _curve_target(state,settings,path):
    # A full-frame replay can carry a local gesture. Its edit_key and path
    # describe the cached framebuffer, not the owner of the moving point.
    state.pop('curve_override',None)
    state.pop('curve_draw',None)
    index=path[1] if state.get('adjustment')=='curves' and path[0]=='mask' else None
    state['curve_index']=index
    state['curve_target']=settings.items[index].name if index is not None else None


def prime_curve_light(scene,index,cache):
    """Upload the changed pass while the curve timer waits for the Viewer."""
    from . import light_preview
    session=ops.lighting_for(scene)
    if session is None:return
    entry=_ready.get('local') if index is not None else None
    if not entry or entry[0][0][2]!=('mask',index):
        entry=_ready.get('global')
    if not entry:return
    key,state=entry
    if (key[0][:2]!=(scene.session_uid,ops.mask_map_version) or not state.get('fixed')
            or not state.get('raw_input') or state.get('feather_tiles')):
        return
    for edit in grade.light_edits(scene.crypto_color):
        owner,term,_=edit
        if term!='selection' and edit not in state['light_edits']:
            state.setdefault('light_base_tex',state['under_tex'])
            return light_preview.warm(state,cache,session,owner,term,split=True)


def _curve_after_light(scene,viewer,key):
    """Recalibrate a warmed replay after a light-only commit, outside the draw callback."""
    from . import raw_preview
    if ops.raw_preview_source is None or not viewer.has_data or ops.lighting_for(scene) is None:
        return
    slots=('global',) if key[0][2]==('picture',) else ('local','global')
    for slot in slots:
        entry=_ready.get(slot)
        if entry is None:continue
        prior,state=entry
        # Blender 5.3 may run the additional settle job scheduled by grade.
        jobs=key[1]-prior[1]
        if (prior[0][:2]!=key[0][:2] or prior[0]!=key[0] and not is_global_adjustment(state)
                or jobs not in (1,2) or key[2]-prior[2]!=jobs or not state.get('fixed')
                or not state.get('raw_input') or state.get('feather_tiles') or 'released' in state
                or state.get('viewer_key',())[-2:]!=(viewer.session_uid,tuple(viewer.size))):
            continue
        signature=_signature(scene)
        # Light edits are the final prefix field. Everything baked into the
        # texture atlas, the curve tables and the numeric uniforms must match.
        prefix=signature[0]
        if (state.get('grade_prefix')!=prefix[:-1] or state['light_edits']==prefix[-1]
                or state['grain']!=signature[1]/100
                or state['fixed']!=_static_inputs(scene,raw_preview.key(scene),signature)):
            continue
        x,y=state['offset']
        w,h=state['output'].width,state['output'].height
        pixels=_viewer_pixels(scene,viewer)[y:y+h,x:x+w]
        del _ready[slot]
        state.pop('raw_previous_tex',None)
        state.pop('shown',None)
        state.update(base=pixels,light_start=prefix[-1],light_edits=prefix[-1],
                     revision=key[1],viewer_key=_viewer_key(scene,viewer),prepared=False,
                     current=None,control=True,adjustment='curves')
        return state


def begin(context, ui, g, path=None, *, adjustment=None, all_objects=False, targets=(), use_ready=True, ready_only=False):
    global _reuse
    ui.drag_preview = None
    scene = context.scene
    settings = scene.crypto_color
    control = path is not None
    path = path if control else ui.edit
    if (not path or path[0] not in {"mask","picture"} or g is not None and not g.enabled and path[-1] != "ramp"
            or path[0]=='mask' and (len(path)<2 or not 0<=path[1]<len(settings.items))
            or g is not None and g.paint == "GRADIENT" and g.kind not in {"LINEAR","RADIAL"}
            or not control and (g is None or g.paint != "GRADIENT")
            or settings.grain and scene.render.compositor_device != "GPU"
            or settings.compare or settings.scene_gamma != 1
            or ops.owners_of(scene) is None or scene.view_settings.view_transform != "Raw"
            or scene.view_settings.exposure != 0 or scene.view_settings.gamma != 1
            or scene.render.use_border and scene.render.use_crop_to_border
            or not grade.preview_stack_supported(scene) or context.space_data.display_channels != "COLOR_ALPHA"):
        return
    viewer = ops.viewer_image()
    alpha = ops.preview_masks.get(None)
    if viewer is None or context.space_data.image != viewer or alpha is None:
        return
    _check_viewer(viewer)
    size = alpha.shape[::-1]
    if size != (scene.render.resolution_x,scene.render.resolution_y) or alpha.size > 4096**2:
        return
    key=_ready_key(scene,path,g,adjustment,all_objects,targets)
    if use_ready:
        # A full-image raw replay can update every object's ordinary grading
        # parameters. During the previous commit, let that same prepared
        # replay handle a quick cross-tab grab instead of rebuilding an ROI.
        ready_now=_ready.get(_ready_slot(key))
        if _reuse is not None and (grade.busy() or ready_now is None or ready_now[0]!=key):
            shared=_handoff(scene,key,g,adjustment,control)
            if shared is not None:
                _reuse=None
                _curve_target(shared,settings,path)
                ui.drag_preview=shared
                return
            if _reuse[1].get('live_fill'):
                _reuse=None
        if (_reuse is not None and key[0][3]=="fill"
                and (grade.busy() or ready_now is None or ready_now[0]!=key)):
            signature,previous=_reuse
            if (previous.get('edit_key')==key[0] and previous['size']==size
                    and signature==_signature(scene)):
                # The original fill replay can represent further changes to
                # the same gradient while its preceding commit completes.
                _reuse=None
                previous.pop('released',None)
                previous.update(control=control,adjustment=adjustment,carry=True,prepared=True)
                ui.drag_preview=previous
                return
        if (_reuse is not None and key[0][3]=="adjustment" and len(path)<=2 and adjustment!="material_tint"
                and (grade.busy() or ready_now is None or ready_now[0]!=key)):
            signature,previous=_reuse
            full=previous if is_global_adjustment(previous) else None
            ready_global=_ready.get('global')
            if (full is None and ready_global is not None and previous['edit_key'][3]=='adjustment'
                    and len(previous['edit_key'][2])==2 and previous.get('adjustment')!='material_tint'
                    and ready_global[0][1]==previous['revision']):
                full=ready_global[1]
            if (full is not None and full['edit_key'][:2]==key[0][:2]
                    and full['size']==size and signature==_signature(scene)):
                _reuse=None
                if full is not previous:_ready.pop('global',None)
                full.pop('released',None)
                full.update(control=control,adjustment=adjustment,carry=True,prepared=True)
                _curve_target(full,settings,path)
                if full is not previous:
                    # A light drag updates only the underlay. Catch up the
                    # preceding cropped edit before that fast path runs.
                    from . import raw_preview
                    if previous.get('curve_override') is not None:
                        full['curve_values']=raw_preview.curve_table(scene,full)
                    full['raw_values']=raw_preview.parameters(scene,full)
                    full['raw_revision']+=1
                ui.drag_preview=full
                return
        if adjustment=='curves':
            # The curve timer retries when the Viewer settles. Do not evict
            # that gesture's immutable inputs while the job is in flight.
            if grade.busy():return
            if ready_now is None or ready_now[0]!=key:
                state=_curve_after_light(scene,viewer,key)
                if state is not None:
                    _reuse=None
                    _curve_target(state,settings,path)
                    ui.drag_preview=state
                    return
        _prune_ready(scene)
        slot=_ready_slot(key)
        ready=_ready.pop(slot,None)
        _warm_attempt.pop(slot,None)
        if not grade.busy() and ready is not None and ready[0]==key:
            _reuse=None
            state=ready[1]
            state.update(control=control,adjustment=adjustment,current=None,prepared=True)
            _curve_target(state,settings,path)
            ui.drag_preview=state
            return
        _reuse=None
    if ready_only or grade.busy() or not viewer.has_data or tuple(viewer.size)!=size:
        return
    if use_ready and g is not None and control and str(path[-1]).startswith('layer:'):
        # A newly selected layer may not have its own slot yet. Borrow the
        # current parent before attempting a second full atlas on press.
        from . import raw_preview
        promoted=_layer_from_parent(scene,key,g,raw_preview.key(scene))
        if promoted is not None:
            promoted.update(current=None,prepared=True)
            ui.drag_preview=promoted
            return
    prefix = ops.display_prefix
    raw_input=adjustment is not None
    if grade.light_edits(settings) and ops.lighting_for(scene) is None:
        return
    if not raw_input and prefix is not None and prefix[0] == ops._prefix_signature(scene):
        source = prefix[1]
    else:
        source = _clean_base(settings)
        if raw_input or source is None:
            from . import raw_preview
            colorspace=raw_preview.key(scene)
            if colorspace is None or ops.raw_preview_source is None:
                return
            source=ops.raw_preview_source
            raw_input=True
    if source is None or source.shape[:2] != alpha.shape:
        return
    owner = settings.items[path[1]] if path[0] == "mask" else settings
    feather_names=set(targets or (owner.name,)) if adjustment=='feather' and path[0]=='mask' else set()
    if not raw_input and prefix is not None and source is not prefix[1]:
        prefix = None
    factors = _replay_factors(scene, alpha, prefix)
    actual_factors=factors
    if feather_names:
        factors=dict(factors)
        for item in settings.items:
            if item.name in feather_names:
                stored=ops.preview_masks.get(item.name)
                coverage=gradient_mask.factor(*stored,alpha,12.) if stored is not None else None
                if coverage is None:
                    return
                factors[item.name]=(item.feather,*coverage)
    box = tuple(owner.bbox) if path[0] == "mask" else (0.,0.,1.,1.)
    if path[0] == "mask" and not all_objects and not (raw_input and settings.glare):
        coverage = _coverage(owner,alpha,factors)
        if coverage is None:
            return
        active,window = coverage
    else:
        active,window = np.ones_like(alpha), (slice(0,size[1]),slice(0,size[0]))
    if not active.any():
        return
    raw_domains = {} if raw_input else None
    full_domain = slice(0,active.shape[0]),slice(0,active.shape[1])
    operations = _operations(settings,g,alpha,factors,window,active,raw_domains)
    if operations is None:
        return
    if not operations:
        operations=[dict(kind=5,amount=0.)]
    for op in operations:
        op['dynamic_mask']=op.get('owner') in feather_names and op.get('mask') is not None
    # Blend mode is applied after sampling. Identical immutable UV inputs can
    # share one tile even when separate layers blend it in different ways.
    tiles=[]
    sources={}
    aliases={}
    for i,op in enumerate(operations):
        if op['kind']==0:
            fill=op['fill']
            # Uniform global fills need one RGBA texel even at full resolution.
            # Keep the ordinary atlas update path for sampled colour changes.
            if fill.paint=='SOLID' and op.get('domain') is None:
                op['uniform_fill']=True
                tiles.append((i,(slice(0,1),slice(0,1))))
                continue
            if fill.paint=='IMAGE' and fill.image:
                tile_key=(fill.image.as_pointer(),uv_preview.transform(fill),fill.opacity,
                          id(op.get('mask')),id(op.get('domain')),op['dynamic_mask'])
                first=sources.setdefault(tile_key,i)
                if first!=i:
                    aliases[i]=first
                    continue
        elif op['kind'] not in (3,4) or op.get('mask') is None:
            continue
        tiles.append((i,op['domain'] or full_domain))
    packed=_pack_tiles(tiles,active.shape)
    if packed is None:
        return
    atlas_size,locations=packed
    workspace=active.size*68
    atlas_bytes=atlas_size[0]*atlas_size[1]*16
    if not _fits_replay(workspace,atlas_bytes):
        return
    tile_map={i:(slot,window,locations[slot]) for slot,(i,window) in enumerate(tiles)}
    half = scene.render.compositor_precision == "AUTO" and scene.render.compositor_device == "GPU"
    y,x = window
    rows = slice(size[1]-y.stop,size[1]-y.start)
    pixels = _viewer_pixels(scene,viewer)
    ramp = _ramp(g) if g is not None else ((0.,0.,0.,0.,0.),)
    dimensions = 2
    tree = grade.tree_of(scene)
    view = tree.nodes.get(grade.PREFIX+'View') if tree else None
    bounded = bool(view and view.display_settings.display_device == 'sRGB' and not view.view_settings.is_hdr
                   and settings.grade_view == 'ACES 2.0')
    if settings.grain:
        noise = tree.nodes.get(grade.PREFIX+"Grain Noise") if tree else None
        if noise is None or noise.bl_idname != "ShaderNodeTexWhiteNoise" or noise.noise_dimensions not in {"2D","3D"}:
            return
        dimensions = int(noise.noise_dimensions[0])
    metadata = np.zeros((6,len(operations),4),np.float32)
    samples = []
    unit_weight = path[0] == "picture"
    weight = active
    post_indices={}
    stack_indices={}
    for i,op in enumerate(operations):
        kind = op['kind']
        mask = op.get('mask')
        if kind in (0,1):
            fill = op['fill']
            if fill.mode not in FILL_MODES or fill.paint == "GRADIENT" and fill.kind not in {"LINEAR","RADIAL"}:
                return
            if kind == 1:
                unit_weight = mask is None
                weight = _tile_pixels((mask,op['domain']),full_domain) if mask is not None else active
                metadata[0,i] = kind,FILL_MODES[fill.mode],-1,0
                continue
            if i in aliases:
                metadata[:,i]=metadata[:,aliases[i]]
                metadata[0,i,1]=FILL_MODES[fill.mode]
                continue
            slot,(ty,tx),(ax,ay)=tile_map[i]
            tile_shape=(ty.stop-ty.start,tx.stop-tx.start)
            tile_window=(slice(y.start+ty.start,y.start+ty.stop),slice(x.start+tx.start,x.start+tx.stop))
            tile_mask=None if op['dynamic_mask'] else mask
            metadata[0,i] = kind,FILL_MODES[fill.mode],slot,0
            metadata[4,i] = ax,ay,tx.start,active.shape[0]-ty.stop
            metadata[5,i,:2] = tile_shape[1],tile_shape[0]
            metadata[5,i,3] = op.get('uniform_fill',False)
            if fill.paint == 'IMAGE':
                sample = dict(size=size,box=op['box'],offset=(x.start+tx.start,rows.start+active.shape[0]-ty.stop),
                              weight=active[ty,tx],half_coords=half,
                              uv=uv_preview.transform(fill),amount=fill.opacity/100,
                              mask=np.ascontiguousarray(tile_mask[::-1]) if tile_mask is not None else None)
                if not uv_preview.prepare(sample,fill):
                    return
                samples.append((sample,(ax,ay)))
            else:
                samples.append((_stationary_ramp(fill,op['box'],size,tile_window,half,tile_mask),(ax,ay)))
        elif kind == 2:
            metadata[0,i] = kind,op['mode'],-1,0
        else:
            slot = -1
            if mask is not None:
                slot,(ty,tx),(ax,ay)=tile_map[i]
                value = np.zeros((ty.stop-ty.start,tx.stop-tx.start,4),np.float32)
                value[...,3] = mask[::-1]
                metadata[4,i] = ax,ay,tx.start,active.shape[0]-ty.stop
                metadata[5,i,:2] = value.shape[1],value.shape[0]
                samples.append((value,(ax,ay)))
            metadata[0,i] = kind,op.get('mode',-1),slot,op['amount']
            if kind == 4:
                metadata[1,i] = (*op['brand'],op['hue'])
                metadata[2,i] = (*op['neutral'],op['saturation'])
                metadata[3,i,0] = op['keep']
                post_indices[op['owner']]=i
            elif kind == 3:
                stack_indices[op['owner']]=i
    state = dict(control=control,path=tuple(path),version=ops.mask_map_version,scene=scene.session_uid,
        revision=grade._compositing['started'],half_coords=half,box=box,size=size,offset=(x.start,rows.start),
        unit_weight=unit_weight,base=pixels[rows,x],under=np.ascontiguousarray(source[window][::-1]),weight=weight[::-1],
        shape=int(g is not None and g.kind == 'RADIAL'),grain=settings.grain/100,grain_dimensions=dimensions,origin=_line(g,box,size) if g is not None else (0.,0.,0.,0.),
        original_ramp=ramp,ramp=ramp,current=None,operations=metadata,stationary=samples,atlas_size=atlas_size,bounded=bounded)
    if g is not None and g.paint == 'IMAGE':
        if not g.image or not uv_preview.prepare(state,g):
            return
        state['uv'] = state['original_uv'] = uv_preview.transform(g)
    if raw_input:
        from . import raw_preview
        colorspace=raw_preview.key(scene)
        raw_tiles=[]
        feather_tiles={}
        for name,(mask,tile) in raw_domains.items():
            if name in feather_names:
                actual=_intersection(_coverage(settings.items[name],alpha,actual_factors),window,active)
                if actual is None:return
                mask=np.zeros_like(mask) if actual is False else _tile_pixels(actual,tile)
            raw_tiles.append((name,mask,tile))
        pack=_pack_tiles([(name,tile) for name,_,tile in raw_tiles],active.shape)
        if pack is None:
            return
        (rw,rh),positions=pack
        workspace=active.size*84+rw*rh*4
        if not _fits_replay(workspace,atlas_bytes):
            return
        raw_masks=[]
        raw_atlas=np.zeros((rh,rw),np.float32)
        for (name,mask,(ty,tx)),(ax,ay) in zip(raw_tiles,positions):
            w,h=tx.stop-tx.start,ty.stop-ty.start
            raw_atlas[ay:ay+h,ax:ax+w]=mask[::-1]
            raw_masks.append((name,(ax,ay,tx.start,active.shape[0]-ty.stop),(w,h)))
            if name in feather_names:
                feather_tiles[name]=(ax,ay,ty,tx)
        mask_slots={name:i for i,(name,_,_) in enumerate(raw_masks,1)}
        for i,op in enumerate(operations):
            if op['dynamic_mask']:
                metadata[5,i,2]=mask_slots[op['owner']]
        state['light_start']=state['light_edits']=grade.light_edits(settings)
        state.update(raw_input=True,adjustment=adjustment,colorspace=colorspace,raw_masks=raw_masks,
                     raw_atlas=raw_atlas,post_indices=post_indices,stack_indices=stack_indices,metadata=metadata.copy(),raw_revision=0,
                     mode_slots={op['fill'].as_pointer():i for i,op in enumerate(operations) if op['kind']==0},
                     feather_tiles=feather_tiles,mask_window=window,mask_active=active)
        if feather_tiles:
            state['raw_atlas_current']=raw_atlas.copy()
        state['bloom']=state['bloom_old']=raw_preview.bloom_values(settings)
        _curve_target(state,settings,path)
        state['curve_old']=state['curve_values']=raw_preview.curve_table(scene,state)
        state['raw_old']=state['raw_values']=raw_preview.parameters(scene,state)
    state['workspace_bytes']=workspace
    state['edit_key']=key[0]
    ui.drag_preview = state


def adjust(scene,ui,*,curve=None):
    state=getattr(ui,'drag_preview',None)
    if not state or state.get('adjustment') is None or 'released' in state or state['scene']!=scene.session_uid:
        return False
    if state['version']!=ops.mask_map_version or (not state.get('carry') and
            (grade.busy() or state['revision']!=grade._compositing['started'])):
        ui.drag_preview=None
        return False
    if state['adjustment']=='light':
        if ops.lighting_for(scene) is None or not state.get('raw_input'):
            ui.drag_preview=None
            return False
        state['light_edits']=grade.light_edits(scene.crypto_color)
        # Keep grading, atlas and curve textures intact. During the gesture
        # only the per-pass RGB multiplier changes.
        revision=state['raw_revision']
        if state.get('raw_uploaded')==revision:state['raw_uploaded']=revision+1
        state['raw_revision']=revision+1
        state['current']=state['origin']
        return True
    from . import raw_preview
    if curve is not None:
        index=state.get('curve_index')
        if index is not None and (not 0<=index<len(scene.crypto_color.items)
                or scene.crypto_color.items[index].name!=state['curve_target']):
            ui.drag_preview=None
            return False
        state['curve_override']=curve
        state['curve_values']=raw_preview.curve_table(scene,state)
    state['raw_values']=raw_preview.parameters(scene,state)
    state['bloom']=raw_preview.bloom_values(scene.crypto_color)
    for item in scene.crypto_color.items:
        i=state['post_indices'].get(item.name)
        if i is not None:
            tint=grade._material_tint(item)
            amount=(tint.opacity*item.stack_opacity/100 if tint.enabled else 0.) if tint else (0. if item.fill_type=='GRADIENT' else item.fill)
            state['metadata'][0,i,3]=amount/100.
            state['metadata'][1,i]=(*tuple(tint.color_a if tint else item.color),item.hue)
            state['metadata'][2,i]=(*item.neutral,item.saturation)
            state['metadata'][3,i,0]=item.keep_light/100
        end=state['stack_indices'].get(item.name)
        if end is not None:
            state['metadata'][0,end,3]=item.stack_opacity/100
        tile=state['feather_tiles'].get(item.name)
        if tile is not None:
            stored=ops.preview_masks.get(item.name)
            if stored is None:return False
            changed=gradient_mask.factor(*stored,ops.preview_masks[None],item.feather)
            ax,ay,ty,tx=tile
            mask=_tile_pixels(_intersection(changed,state['mask_window'],state['mask_active']),(ty,tx))
            if mask is None:
                return False
            w,h=tx.stop-tx.start,ty.stop-ty.start
            state['raw_atlas_current'][ay:ay+h,ax:ax+w]=0. if mask is False else mask[::-1]
    end=state['stack_indices'].get('')
    if end is not None:
        state['metadata'][0,end,3]=scene.crypto_color.stack_opacity/100
    state['raw_revision']+=1
    state['current']=state['origin']
    return True


def move(scene, ui, g, *, stop=False):
    state = getattr(ui,"drag_preview",None)
    if state is None:
        return False
    if ("released" in state or (not state["control"] and state["path"] != ui.edit) or state["scene"] != scene.session_uid
            or state["version"] != ops.mask_map_version or (not state.get('carry') and
            (grade.busy() or state["revision"] != grade._compositing["started"]))):
        ui.drag_preview = None
        return False
    if stop or state["control"]:
        state["ramp"] = _ramp(g)
    if "uv" in state:
        from . import uv_preview
        state["uv"] = uv_preview.transform(g)
    state["current"] = _line(g,state["box"],state["size"])
    return True


def finish(scene, ui, *, request=True):
    global _reuse
    state = getattr(ui,"drag_preview",None)
    ui.drag_preview = None
    if (state and state.get('prepared') and state['current'] is None
            and state['scene']==scene.session_uid and state['version']==ops.mask_map_version
            and not grade.busy() and state['revision']==grade._compositing['started']):
        key=(state['edit_key'],grade._compositing['started'],grade._compositing['finished'])
        _ready[_ready_slot(key)]=(key,state)
        return
    if state and "released" not in state and state["current"] is not None and state["scene"] == scene.session_uid:
        if ('output' in state and (is_global_adjustment(state) or is_fill_preview(state) or
                state.get('shown')==(state['current'],state['ramp'],state.get('uv'),state.get('raw_revision',0)))):
            _reuse=(_signature(scene),state)
        if request:
            if state["control"] or state["original_ramp"] != state["ramp"]:
                # Commit the same single stack as the non-preview slider.
                # A handle shared with another edit falls back to full sync
                # in grade.request, as do tint and topology changes there.
                path=state["path"]
                if (is_fill_preview(state) and not state["edit_key"][4]
                        and str(path[-1]).startswith("layer:")):
                    grade.request_fill(scene,path)
                elif state.get("adjustment")=="light":
                    grade.request(scene,("light",))
                else:
                    grade.request(scene)
            else:
                grade.request_handle(scene,state["path"])
        # Bridge the first compositor job after release without flashing the old frame.
        if grade.busy():
            state["released"] = grade._compositing["finished"]
            ui.drag_preview = state



_RAMP_SOURCE = """
        vec4 ramp(vec2 pixel, vec4 line, int row, int count) {
            vec2 q = pixel-line.xy;
            float t = clamp(dot(q,line.zw)+.5,0.,1.);
            if (params.z == 1.) t = clamp(length(q)*length(line.zw)*2.,0.,1.);
            vec4 a = texelFetch(ramps,ivec2(0,row),0);
            vec3 color = a.rgb;
            float alpha = texelFetch(ramps,ivec2(0,row+2),0).r;
            float prev = alpha;
            for (int i=1;i<count;++i) {
                vec4 b = texelFetch(ramps,ivec2(i,row),0);
                float part = clamp((t-a.a)/max(b.a-a.a,1e-4),0.,1.);
                color = mix(color,b.rgb,part);
                float nextAlpha = texelFetch(ramps,ivec2(i,row+2),0).r;
                alpha += part*(nextAlpha-prev);
                prev = nextAlpha;
                a = b;
            }
            return vec4(color,alpha);
        }
        """


_TILE = 32
_TILE_BYTES = 2 * 1024**2


def _tile_index(meta, masks, width, height):
    """Extra rows of the operations texture. All coordinates are ROI-local."""
    cols = meta.shape[1]
    nx, ny = (width+_TILE-1)//_TILE, (height+_TILE-1)//_TILE
    n = nx*ny
    entries = cols + masks.shape[1]-1
    if (cols < 8 or entries < 24 or n < 4 or n*entries > 8*1024**2
            or n*16 > _TILE_BYTES):
        return None
    xx = np.arange(nx, dtype=np.int32)*_TILE
    yy = np.arange(ny, dtype=np.int32)*_TILE

    def cover(origin, extent):
        x,y = origin.astype(np.int32).T
        w,h = extent.astype(np.int32).T
        across = (xx[:,None] < x+w) & (xx[:,None]+_TILE > x) & (w > 0)
        down = (yy[:,None] < y+h) & (yy[:,None]+_TILE > y) & (h > 0)
        return (down[:,None,:] & across[None,:,:]).reshape(n,len(x))

    ops = cover(meta[4,:,2:],meta[5,:,:2])
    hits = cover(masks[8,1:,2:],masks[9,1:,:2])
    start = None
    for i,(kind,mode,slot,amount) in enumerate(meta[0]):
        if kind == 2:
            if start is not None:return None
            start = i
        elif kind == 3:
            if start is None or meta[0,start,1] != mode:return None
            # A fractional pass-through mix may round even if A and B match.
            used = True if mode == -1 and amount not in (0,1) else ops[:,start+1:i].any(axis=1)
            ops[:,start] = ops[:,i] = used
            start = None
        elif kind not in (0,4) or slot < 0 or meta[5,i,2] or meta[5,i,3]:
            # Live fill, dynamic mask, global operation or single-texel solid.
            ops[:,i] = True
    if start is not None:return None
    total = np.count_nonzero(ops)+np.count_nonzero(hits)
    rows = (4*n+total+4*cols-1)//(4*cols)
    if total*2 >= n*entries or rows*cols*16 > _TILE_BYTES or rows+6 > 4096:
        return None
    table = np.zeros((rows,cols,4),np.float32)
    flat = table.ravel()
    head = flat[:4*n].reshape(n,4)
    offset = 4*n
    for j,active in enumerate((ops,hits)):
        counts = active.sum(axis=1,dtype=np.int32)
        head[:,2*j] = offset + np.cumsum(counts)-counts
        head[:,2*j+1] = counts
        # Row-major order retains all intersections. Mask column 0 is Global.
        if active.shape[1]:
            indices = np.flatnonzero(active)%active.shape[1]+j
            flat[offset:offset+indices.size] = indices
            offset += indices.size
    return table


def _operation_texture(state, meta, params, size):
    """Cache immutable index rows separately from mutable blend/grade values."""
    if not _use_tiles() or meta.shape[1] < 8 or meta.shape[1]+params.shape[1]-1 < 24:
        return _texture(meta)
    try:
        groups = meta[0,(meta[0,:,0]==2)|(meta[0,:,0]==3)]
        fractional = (groups[:,3]!=0)&(groups[:,3]!=1)
        key = (size,meta[0,:,0].tobytes(),meta[0,:,2].tobytes(),meta[4:].tobytes(),
               groups[:,1].tobytes(),fractional.tobytes(),params[8:10,1:].tobytes())
        if state.get('tile_key') != key:
            state['tile_rows'] = _tile_index(meta,params,*size)
            state['tile_key'] = key
        rows = state['tile_rows']
        if rows is not None:
            return _texture(np.concatenate((meta,rows)))
    except (MemoryError,RuntimeError,ValueError,OverflowError,BufferError):
        state['tile_rows'] = None
    return _texture(meta)


def _use_tiles():
    return gpu.platform.backend_type_get() in {'VULKAN', 'METAL'}


_TILE_SOURCE = """
ivec4 cfRanges(ivec2 q) {
    ivec2 dims=textureSize(operations,0);
    if(dims.y==6) return ivec4(-1,dims.x,-1,textureSize(rawParameters,0).x-1);
    int nx=(textureSize(picture,0).x+CF_BLOCK-1)/CF_BLOCK;
    int k=(q.y/CF_BLOCK)*nx+q.x/CF_BLOCK;
    return ivec4(texelFetch(operations,ivec2(k%dims.x,6+k/dims.x),0));
}
int cfEntry(int offset,int index) {
    if(offset<0) return index;
    int cols=textureSize(operations,0).x;
    int k=offset+index;
    int j=k/4;
    return int(texelFetch(operations,ivec2(j%cols,6+j/cols),0)[k%4]);
}
""".replace("CF_BLOCK",str(_TILE))


_METAL_TILE_SOURCE = """
ivec2 cfTileRange(ivec2 pixel, bool masks, int total) {
    ivec2 size=textureSize(operations,0);
    if(size.y==6) return ivec2(-1,total);
    int columns=(textureSize(picture,0).x+31)/32;
    int index=(pixel.y/32)*columns+pixel.x/32;
    ivec4 ranges=ivec4(texelFetch(operations,ivec2(index%size.x,6+index/size.x),0));
    return masks ? ranges.zw : ranges.xy;
}
int cfTileEntry(int start,int offset,int first) {
    if(start<0)return offset+first;
    int address=start+offset;
    int pos=address/4;
    int width=textureSize(operations,0).x;
    vec4 ids=texelFetch(operations,ivec2(pos%width,6+pos/width),0);
    return int(ids[address&3]);
}
"""


def _compile_preview(info):
    try:
        return gpu.shader.create_from_info(info)
    except Exception as exc:
        # Blender raises plain Exception on Metal compilation failures.
        raise RuntimeError(f"Preview shader compilation failed: {exc}") from exc


def _shader(display, uv=False, colorspace=None, *, indexed=None):
    if indexed is None:
        indexed = colorspace is not None and _use_tiles()
    info = gpu.types.GPUShaderCreateInfo()
    info.vertex_in(0,"VEC2","pos")
    info.fragment_out(0,"VEC4","frag")
    info.push_constant("VEC4","rect")
    info.sampler(0,"FLOAT_2D","picture")
    info.vertex_source("void main(){ gl_Position=vec4(rect.xy+pos*rect.zw,0.,1.); }")
    if display:
        info.push_constant("VEC4","mapping")
        info.push_constant("VEC4","dark")
        info.push_constant("VEC4","light")
        info.fragment_source("""
        void main() {
            // Rasterized quad vertices can round to the next texel on thin
            // crops. Use the same full-image transform as the Image Editor.
            ivec2 at = ivec2(floor((gl_FragCoord.xy-mapping.xy)/mapping.zw));
            if (any(lessThan(at,ivec2(0))) || any(greaterThanEqual(at,textureSize(picture,0)))) discard;
            vec4 p = texelFetch(picture,at,0);
            vec2 cell = floor(gl_FragCoord.xy / dark.a);
            vec3 bg = mod(cell.x + cell.y, 2.) < 0.5 ? dark.rgb : light.rgb;
            vec3 behind = mix(bg/12.92,pow((bg+.055)/1.055,vec3(2.4)),step(.04045,bg));
            // The Raw Viewer displays premultiplied RGB over its checker.
            vec3 fg = pow(max(p.rgb,vec3(0.)),vec3(2.2));
            frag = vec4(fg + behind * (1.-clamp(p.a,0.,1.)),1.);
        }""")
    else:
        info.sampler(1,"FLOAT_2D","weightMap")
        info.sampler(2,"FLOAT_2D","ramps")
        info.sampler(5,"FLOAT_2D","underlay")
        info.sampler(7,"FLOAT_2D","stationary")
        info.sampler(8,"FLOAT_2D","operations")
        info.sampler(9,"FLOAT_2D","rawGlow" if colorspace is not None else "correctionMap")
        # Declare wide vectors first. Blender checks the padded push constant
        # size after every declaration, including UV and raw replay variants.
        for key in ("firstLine","lastLine","params"):
            info.push_constant("VEC4",key)
        info.push_constant("VEC2","imageSize")
        if colorspace is not None:
            info.push_constant('VEC2','fullSize')
        info.push_constant("FLOAT","grainAmount")
        info.push_constant("INT","grainDimensions")
        info.push_constant("INT","newCount")
        info.push_constant("INT","calibrate")
        info.push_constant("INT","bounded")
        ramp_source = _RAMP_SOURCE
        if uv:
            uv_preview.configure(info)
            ramp_source = uv_preview.SOURCE + """
            vec4 ramp(vec2 pixel, vec4 line, int row, int count) {
                vec4 value = sampleFill(ivec2(gl_FragCoord.xy),line);
                value.a *= texelFetch(ramps,ivec2(0,row+2),0).r;
                return value;
            }
            """
        fragment = ramp_source + """
        const vec3 LUMA = vec3(.3,.59,.11);
        float minimum(vec3 c){ return min(c.r,min(c.g,c.b)); }
        float maximum(vec3 c){ return max(c.r,max(c.g,c.b)); }
        float saturation(vec3 c){ return maximum(c)-minimum(c); }
        vec3 overlay(vec3 a,vec3 b){ return mix(1.-2.*(1.-a)*(1.-b),2.*a*b,lessThan(a,vec3(.5))); }
        vec3 burn(vec3 a,vec3 b){ return clamp(1.-(1.-a)/max(b,vec3(1e-8)),0.,1.); }
        vec3 dodge(vec3 a,vec3 b){ return clamp(a/max(1.-b,vec3(1e-8)),0.,1.); }
        vec3 blendLayer(vec3 a,vec3 b,int mode) {
            if(mode==0) return b;
            if(mode==1) return 1.-(1.-a)*(1.-b);
            if(mode==2) return a*(a+2.*b*(1.-a));
            if(mode==4) return min(a,b);
            if(mode==5) return a*b;
            if(mode==6) return clamp(a+b-1.,0.,1.);
            if(mode==7) return burn(a,b);
            if(mode==8) return max(a,b);
            if(mode==9) return clamp(a+b,0.,1.);
            if(mode==10) return dodge(a,b);
            if(mode==11) return overlay(a,b);
            if(mode==12) return overlay(b,a);
            if(mode==13) return abs(a-b);
            if(mode==14) return a+b-2.*a*b;
            if(mode==18) return mix(clamp(a/max(2.-2.*b,vec3(1e-4)),0.,1.),
                                    clamp(1.-(1.-a)/max(2.*b,vec3(1e-4)),0.,1.),lessThan(b,vec3(.5)));
            vec3 color = mode==3 || mode==15 ? b : a;
            float lum = dot(mode==17 ? b : a,LUMA);
            float mean = dot(color,LUMA);
            float low = max(mean-minimum(color),1e-8);
            float high = max(maximum(color)-mean,1e-8);
            float scale = 1.;
            if(mode==15 || mode==16) {
                float denom = saturation(color);
                scale = denom==0. ? 0. : saturation(mode==15 ? a : b)/denom;
            }
            scale = min(scale,min(lum/low,(1.-lum)/high));
            return (color-mean)*scale+lum;
        }
        vec3 hsvAdjust(vec3 color,float shift,float sat) {
            float hi=maximum(color),lo=minimum(color),d=hi-lo;
            float h=0.;
            if(d>0.) {
                if(hi==color.r) h=(color.g-color.b)/d;
                else if(hi==color.g) h=2.+(color.b-color.r)/d;
                else h=4.+(color.r-color.g)/d;
            }
            h=fract(h/6.+shift);
            float s=hi==0. ? 0. : d/hi*sat;
            vec3 wave=clamp(abs(fract(h+vec3(0.,2./3.,1./3.))*6.-3.)-1.,0.,1.);
            return max(hi*mix(vec3(1.),wave,s),vec3(0.));
        }
        vec3 postColor(vec3 base,float mask,vec4 brand,vec4 neutral,float keep,float amount) {
            base=mix(base,hsvAdjust(base,brand.a,neutral.a),mask);
            float light=clamp(dot(base,LUMA),0.,1.);
            vec3 moved=(base-light-neutral.rgb)*keep+brand.rgb+light-dot(brand.rgb,LUMA);
            float u=light-minimum(moved),v=maximum(moved)-light;
            float under=u==0. ? 0. : clamp(light/u,0.,1.);
            float over=v==0. ? 0. : clamp((1.-light)/v,0.,1.);
            return mix(base,(moved-light)*under*over+light,mask*amount);
        }
        vec4 layerSample(ivec2 pixel,int operation){
            ivec4 rect=ivec4(texelFetch(operations,ivec2(operation,4),0));
            ivec4 tile=ivec4(texelFetch(operations,ivec2(operation,5),0));
            if(tile.w!=0) return texelFetch(stationary,rect.xy,0);
            ivec2 extent=tile.xy;
            ivec2 local=pixel-rect.zw;
            if(any(lessThan(local,ivec2(0)))||any(greaterThanEqual(local,extent))) return vec4(0.);
            return texelFetch(stationary,rect.xy+local,0);
        }
        vec3 replay(vec3 base,vec4 edited,ivec2 pixel,vec3 correction) {
            vec3 groupBase=base;
            float groupAlpha=0.;
            int groupMode=-2;
#ifdef CF_INDEXED
            ivec4 ranges=cfRanges(pixel);
            for(int j=0;j<ranges.y;++j) {
                int i=cfEntry(ranges.x,j);
#else
            int count=textureSize(operations,0).x;
#ifdef CF_TILE_SCAN
            ivec2 opsRange=cfTileRange(pixel,false,count);
            for(int opIndex=0;opIndex<opsRange.y;++opIndex) {
                int i=cfTileEntry(opsRange.x,opIndex,0);
#else
            for(int i=0;i<count;++i) {
#endif
#endif
                vec4 op=texelFetch(operations,ivec2(i,0),0);
                int kind=int(op.x),mode=int(op.y),slot=int(op.z);
                if(kind==2){ groupBase=base; groupAlpha=0.; groupMode=mode; continue; }
                if(kind==3){
                    if(groupMode==-1) base=mix(groupBase,base,op.w);
                    else {
                        float mask=slot<0 ? 1. : layerSample(pixel,i).a;
                        base=mix(groupBase,blendLayer(groupBase,base,groupMode),mask*groupAlpha*op.w);
                    }
                    groupMode=-2;
                    continue;
                }
                if(kind==4){
                    float mask=slot<0 ? 1. : layerSample(pixel,i).a;
                    base=postColor(base,mask,texelFetch(operations,ivec2(i,1),0),
                                   texelFetch(operations,ivec2(i,2),0),texelFetch(operations,ivec2(i,3),0).x,op.w);
                    continue;
                }
                vec4 fill=kind==1 ? edited : layerSample(pixel,i);
                if(kind==1) base+=correction;
                if(fill.a==0.) continue;
                vec3 top=blendLayer(base,fill.rgb,mode);
                if(groupMode>=0){
                    float total=groupAlpha+(1.-groupAlpha)*fill.a;
                    base=mix(base,mix(fill.rgb,top,groupAlpha),fill.a/max(total,1e-8));
                    groupAlpha=total;
                } else base=mix(base,top,fill.a);
            }
            return base;
        }
        vec3 calibrateLayer(vec3 source,vec3 target,vec4 old,ivec2 pixel) {
            // A native render may have measured the mask colors again after
            // capturing the display input. Fit the cached source to the actual
            // settled Viewer using the same ordered forward replay, once per
            // edit. Damping preserves the recorded source in clipped colors.
            const float step=.002;
            vec3 correction=vec3(0.);
            for(int i=0;i<2;++i){
                vec3 value=replay(source,old,pixel,correction);
                vec3 residual=target-value;
                if(maximum(abs(residual))<.001) break;
                mat3 jacobian=mat3(
                    (replay(source,old,pixel,correction+vec3(step,0.,0.))-value)/step,
                    (replay(source,old,pixel,correction+vec3(0.,step,0.))-value)/step,
                    (replay(source,old,pixel,correction+vec3(0.,0.,step))-value)/step);
                if(abs(determinant(jacobian))<.05) break;
                mat3 jt=transpose(jacobian);
                vec3 adjustment=inverse(jt*jacobian+mat3(.002))*jt*residual;
                correction+=clamp(adjustment,vec3(-.05),vec3(.05));
            }
            return correction;
        }
        """ + """        uint rotateBits(uint value, uint count) {
            return (value << count) | (value >> (32u - count));
        }
        float grainNoise(vec2 pixel) {
            // Jenkins lookup3 hash, matching Blender 5.3 White Noise on its
            // integer pixel coordinates converted to floats (z is zero).
            uint seed = 0xdeadbeefu + (grainDimensions == 2 ? 21u : 25u);
            uvec3 words = floatBitsToUint(vec3(floor(pixel), 0.)) + uvec3(seed);
            const uint rotations[7] = uint[7](14u, 11u, 25u, 16u, 4u, 14u, 24u);
            for (int i=0; i<7; ++i) {
                int dst=(2+i)%3, src=(1+i)%3;
                words[dst]=(words[dst]^words[src])-rotateBits(words[src],rotations[i]);
            }
            return float(words.z) / 4294967295.;
        }
        vec2 grainSlopes(vec2 pixel) {
            if (grainAmount == 0.) return vec2(1.);
            float noise = grainNoise(pixel);
            float low = 1. - grainAmount + 2. * grainAmount * noise;
            float high = 1. - grainAmount + 2. * grainAmount * (1.-noise);
            return vec2(low,high);
        }
        vec3 removeGrain(vec3 display, vec2 slopes) {
            // Overlay is piecewise affine in the source color. Recover that
            // source and apply the same grain after the change in the fill.
            return mix(1. - (1. - display)/slopes.y, display/slopes.x,
                       lessThan(display,vec3(.5*slopes.x)));
        }
        vec3 applyGrain(vec3 base, vec2 slopes) {
            return mix(1. - (1. - base)*slopes.y, base*slopes.x, lessThan(base,vec3(.5)));
        }
""" + """
        void main(){
            ivec2 texel=ivec2(gl_FragCoord.xy);
            vec2 pixel=gl_FragCoord.xy+params.xy;
            vec4 p=texelFetch(picture,texel,0);
            vec3 source=texelFetch(underlay,texel,0).rgb;
            if(p.a<=0.){frag=calibrate!=0 ? vec4(0.) : p;return;}
            vec2 grainPixel=pixel;
            if(imageSize.x>0.){
                vec2 normalized=pixel/imageSize;
                pixel=uintBitsToFloat(floatBitsToUint(normalized)&uvec2(0xffffe000u))*imageSize;
            }
            float weight=texelFetch(weightMap,min(texel,textureSize(weightMap,0)-1),0).r;
            if(weight==0.){frag=calibrate!=0 ? vec4(0.) : p;return;}
            vec4 old=ramp(pixel,firstLine,0,int(params.w)); old.a*=weight;
            vec4 now=ramp(pixel,lastLine,1,newCount); now.a*=weight;
            vec2 curves=grainSlopes(grainPixel);
            vec3 native=removeGrain(p.rgb/p.a,curves);
            if(calibrate!=0){frag=vec4(calibrateLayer(source,native,old,texel),1.);return;}
            vec3 correction=texelFetch(correctionMap,texel,0).rgb;
            vec3 previous=replay(source,old,texel,correction), changed=replay(source,now,texel,correction);
            vec3 color=applyGrain(native+changed-previous,curves);
            if(bounded!=0) color=clamp(color,0.,1.);
            frag=vec4(p.a*color,p.a);
            if(imageSize.x>0.){
                frag.rg=unpackHalf2x16(packHalf2x16(frag.rg));
                frag.b=unpackHalf2x16(packHalf2x16(frag.ba)).x;
            }
        }"""
        ocio_textures=[]
        if colorspace is not None:
            from . import raw_preview
            info.sampler(10,'FLOAT_2D','rawParameters')
            info.sampler(11,'FLOAT_2D','rawMasks')
            info.sampler(12,'FLOAT_2D','rawCurve')
            info.sampler(13,'FLOAT_2D','rawPrevious')
            info.push_constant('INT','rawBaseline')
            ocio_code,ocio_textures=raw_preview.shader_source(info,colorspace)
            start=fragment.index('        void main(){')
            # Metal emits shader functions as class members. A forward
            # declaration followed by a definition redeclares that member.
            code=raw_preview.MASK_SOURCE+fragment[:start]
            code=code.replace('int kind=int(op.x),mode=int(op.y),slot=int(op.z);',
                'int kind=int(op.x),mode=int(op.y),slot=int(op.z); int dynamicMask=int(texelFetch(operations,ivec2(i,5),0).z);')
            code=code.replace('float mask=slot<0 ? 1. : layerSample(pixel,i).a;',
                'float mask=dynamicMask>0 ? rawMask(pixel,dynamicMask) : slot<0 ? 1. : layerSample(pixel,i).a;')
            code=code.replace('if(kind==1) base+=correction;',
                'if(dynamicMask>0) fill.a*=rawMask(pixel,dynamicMask); if(kind==1) base+=correction;')
            fragment=code+ocio_code+raw_preview.SOURCE+"""
            void main(){
                ivec2 texel=ivec2(gl_FragCoord.xy);
                vec2 pixel=gl_FragCoord.xy+params.xy;
                vec2 grainPixel=pixel;
                vec4 p=texelFetch(picture,texel,0);
                float w=texelFetch(weightMap,min(texel,textureSize(weightMap,0)-1),0).r;
                if(w==0.){frag=p;return;}
                if(imageSize.x>0.) pixel=uintBitsToFloat(floatBitsToUint(pixel/imageSize)&uvec2(0xffffe000u))*imageSize;
                vec4 inputColor=texelFetch(underlay,texel,0);
                vec4 glowAdjust=rawParam(0,9);
                vec3 glow=glowAdjust.a>0. ? hsvAdjust(texture(rawGlow,grainPixel/fullSize).rgb,0.,rawParam(0,7).w)*glowAdjust.rgb : vec3(0.);
                float alpha=max(inputColor.a,clamp(dot(glow,LUMA),0.,1.));
                vec3 source=alpha>0. ? (inputColor.rgb+glow)/alpha : vec3(0.);
                vec3 viewed=rawGrade(source,texel,pixel/fullSize);
                vec4 fill=rawBaseline!=0 ? ramp(pixel,firstLine,0,int(params.w)) : ramp(pixel,lastLine,1,newCount);
                fill.a*=w;
                vec3 color=applyGrain(replay(viewed,fill,texel,vec3(0.)),grainSlopes(grainPixel));
                vec4 result=vec4(alpha*color,alpha);
                if(rawBaseline!=0){frag=result;return;}
                frag=p+result-texelFetch(rawPrevious,texel,0);
                frag.a=clamp(frag.a,0.,1.);
                if(bounded!=0)frag.rgb=clamp(frag.rgb,0.,frag.a);
                if(imageSize.x>0.){
                    frag.rg=unpackHalf2x16(packHalf2x16(frag.rg));
                    frag.b=unpackHalf2x16(packHalf2x16(frag.ba)).x;
                }
            }"""
        if indexed and gpu.platform.backend_type_get()=="METAL":
            fragment="#define CF_TILE_SCAN 1\n"+_METAL_TILE_SOURCE+fragment
        elif indexed:
            fragment="#define CF_INDEXED 1\n"+_TILE_SOURCE+fragment
        info.fragment_source(fragment)
    try:
        shader=_compile_preview(info)
    except RuntimeError as exc:
        if not indexed:raise
        print("CryptoFiner indexed shader unavailable, using full replay:",exc)
        return _shader(display,uv,colorspace,indexed=False)
    quad=batch_for_shader(shader,"TRIS",{"pos":((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
    if colorspace is not None:
        return shader,quad,raw_preview.gpu_resources(ocio_textures)
    return shader,quad


def _texture(data,fmt='RGBA32F'):
    data=np.ascontiguousarray(data,np.float32)
    return gpu.types.GPUTexture((data.shape[1],data.shape[0]),format=fmt,
                                data=gpu.types.Buffer('FLOAT',data.size,data.ravel()))


def _fits_half(pixels):
    """Exact binary16 representability, including signed zeros and tiny values."""
    # Check blocks in cache. A normal half has 10 fraction bits vs 23 in
    # binary32. Below 2**-14 the spacing is fixed at 2**-24.
    for start in range(0,len(pixels),16):
        bits=pixels[start:start+16].view(np.uint32)
        if np.bitwise_or.reduce(bits,axis=None) & 0x1fff:
            return False
        magnitude=bits & np.uint32(0x7fffffff)
        if magnitude.max()>0x477fe000:  # 65504, also rejects Inf and NaN
            return False
        tiny=(magnitude-np.uint32(1))<np.uint32(0x387fffff)
        if tiny.any():
            values=magnitude[tiny].view(np.float32)
            if not np.array_equal(values.view(np.uint32),values.astype(np.float16).astype(np.float32).view(np.uint32)):
                return False
    return True


def _viewer_texture(pixels):
    # Only the immutable Viewer input is eligible. Never round the raw
    # source, baseline prediction, output alpha or stationary fill tiles.
    if _fits_half(pixels):
        try:
            return _texture(pixels,'RGBA16F')
        except (RuntimeError,ValueError):
            pass
    return _texture(pixels)


def _viewer_region(scene,viewer,x,y,w,h,*,full=False):
    """Share only a settled, immutable Viewer slice. Predictions stay private."""
    key=_viewer_key(scene,viewer)
    width,height=key[-1]
    if x<0 or y<0 or min(w,h)<=0 or x+w>width or y+h>height:
        raise ValueError("Preview region outside the Viewer")
    for _,state in _ready.values():
        if state.get('viewer_key')!=key or state['offset']!=(x,y):continue
        texture=state['base_tex']
        if (texture.width,texture.height)==(w,h):return texture
    pixels=_viewer_pixels(scene,viewer)[y:y+h,x:x+w]
    # Full precision is already charged in the replay workspace. Avoid a
    # second CPU pass over large light previews between consecutive edits.
    if full or scene.crypto_color.light_pass and w*h>=1024**2:
        return _texture(pixels)
    return _viewer_texture(pixels)


def _warm_target(settings,ui):
    hover=ui.hover or ()
    if hover and hover[0]=='slider' and len(hover)>2 and hover[1] in {'mask','picture'}:
        path=tuple(hover[1:-1])
        if (len(path)==(2 if path[0]=='mask' else 1) and
                (path[0]=='picture' and ui.tab=='picture' or path[0]=='mask' and ui.tab=='mask' and path[1]==settings.index and path[1]<len(settings.items))):
            targets=tuple(it.name for it in settings.items if it.marked) if path[0]=='mask' else ()
            if path[0]=='mask' and not targets:
                targets=(settings.items[path[1]].name,)
            return path,None,hover[-1],len(targets)>1,targets
    hover_path=None
    if hover and hover[0] in {'amount','uvdrag','uvrotate','uvscale'}:
        hover_path=hover[1:]
    elif hover and hover[0]=='slider':
        hover_path=hover[1:-3] if hover[-3:-2]==('stop',) else hover[1:-1]
    path=hover_path or ui.inspector or ui.edit or ui.image_move
    if path and path[-1] in {'ramp','grad1','grad2'} and path[0] in {'mask','picture'}:
        if path[0]=='picture' or path[1]==settings.index and path[1]<len(settings.items):
            owner=settings.items[path[1]] if path[0]=='mask' else settings
            gradient=getattr(owner,path[-1],None)
            if gradient is not None and (gradient.enabled or path[-1]=='ramp'):
                return tuple(path),gradient,None,False,()
    if path and path[0] in {'mask','picture'} and str(path[-1]).startswith('layer:'):
        if path[0]=='picture' and ui.tab=='picture' or path[0]=='mask' and ui.tab=='layers' and path[1]==settings.index and path[1]<len(settings.items):
            owner=settings.items[path[1]] if path[0]=='mask' else settings
            index=int(path[-1][6:])
            if index<len(owner.layers):
                g=owner.layers[index]
                if path[0]=='mask' and grade._material_tint(owner)==g:
                    return tuple(path),None,'material_tint',False,()
                return tuple(path),g,None,False,()
    if ui.tab=='picture':
        return ('picture',),None,'warm',False,()
    if ui.tab=='layers':
        target=_layer_warm_target(settings)
        if target is not None:return target
    return _object_warm_target(settings)


def _object_warm_target(settings):
    if not settings.items or settings.index>=len(settings.items):
        return None
    item=settings.items[settings.index]
    targets=tuple(it.name for it in settings.items if it.marked) or (item.name,)
    return ('mask',settings.index),None,'warm',len(targets)>1,targets


def _layer_warm_target(settings):
    if not settings.items or settings.index>=len(settings.items):return None
    item=settings.items[settings.index]
    if not item.layers:return None
    index=min(item.layer_index,len(item.layers)-1)
    path=('mask',settings.index,f'layer:{index}')
    g=item.layers[index]
    return (path,None,'material_tint',False,()) if grade._material_tint(item)==g else (path,g,None,False,())


def _global_layer_warm_target(settings):
    if not settings.layers:return None
    index=min(settings.layer_index,len(settings.layers)-1)
    return ('picture',f'layer:{index}'),settings.layers[index],None,False,()


def _rebase(scene,state,g,adjustment):
    if state.get('shown')!=(state['current'],state['ramp'],state.get('uv'),state.get('raw_revision',0)):
        return False
    if 'uv' in state:
        # Keep a stable texture during the gesture. Re-evaluate the size
        # band once the new placement scale has been committed.
        if g is None or not g.image or not all(g.image.size):return False
        target=uv_preview._preview_size(tuple(g.image.size),state['size'],state['box'],g.image_scale)
        if target!=(state.get('fill_proxy') or tuple(g.image.size)):return False
    viewer=ops.viewer_image()
    if viewer is None or not viewer.has_data or tuple(viewer.size)!=state['size']:
        return False
    x,y=state['offset']
    w,h=state['output'].width,state['output'].height
    state['base_tex']=_viewer_region(scene,viewer,x,y,w,h)
    state['revision']=grade._compositing['started']
    state.pop('released',None)
    state.pop('carry',None)
    state.pop('shown',None)
    state.pop('uploaded',None)
    state.pop('calibrated',None)
    state.pop('correction_tex',None)
    state.pop('raw_previous_tex',None)
    state['grain']=scene.crypto_color.grain/100
    if g is not None:
        state['origin']=_line(g,state['box'],state['size'])
        state['original_ramp']=state['ramp']=_ramp(g)
        if 'uv' in state:
            state['uv']=state['original_uv']=uv_preview.transform(g)
    if state.get('raw_input'):
        state.pop('curve_override',None)
        state.pop('curve_draw',None)
        state['light_start']=state['light_edits']=grade.light_edits(scene.crypto_color)
        state['raw_old']=state['raw_values']
        state['curve_old']=state['curve_values']
        state['bloom_old']=state['bloom']
        state['raw_old_tex']=state.get('raw_current_tex',state['raw_old_tex'])
        state['curve_old_tex']=state.get('curve_current_tex',state['curve_old_tex'])
        state['operations_tex']=state.get('operations_now_tex',state['operations_tex'])
        state['raw_masks_tex']=state.get('raw_masks_now_tex',state['raw_masks_tex'])
    state.update(adjustment=adjustment,current=state['origin'])
    return True


def _static_inputs(scene,colorspace,signature):
    """Only numeric raw grading can change without rebuilding the atlases."""
    s=scene.crypto_color
    images=[]
    for owner in (s,*s.items):
        ramp=(owner.ramp,) if owner!=s else ()
        for layer in (owner.grad1,owner.grad2,*ramp,*owner.layers):
            image=layer.image
            if image is None:continue
            if image.is_dirty:return None
            images.append((image.as_pointer(),tuple(image.size),image.colorspace_settings.name,image.alpha_mode))
    return (signature[0][:4],signature[2:],colorspace,s.glare,bool(s.grain),tuple(images),
            tuple(ops.raw_preview_source.shape),scene.render.resolution_x,scene.render.resolution_y)


def _refresh_global_gradient(scene,colorspace,cache):
    """Update one global ramp in the retired parent after an isolated edit."""
    if _reuse is None or 'global' not in _ready:return
    signature,edited=_reuse
    marker=edited.get('gradient_static')
    if marker is None or edited.get('live_fill'):return
    prior,parent=_ready['global']
    key=_ready_key(scene,('picture',),None,'warm',False,())
    if (prior==key or prior[0]!=key[0] or prior[1]!=edited['revision']
            or edited['edit_key'][:2]!=key[0][:2] or parent.get('released') is not None
            or parent['stationary_tex'] is not edited['stationary_tex']
            or not parent.get('fixed') or parent.get('feather_tiles')):return
    layers=scene.crypto_color.layers
    index=int(edited['edit_key'][2][-1][6:])
    if not 0<=index<len(layers):return
    g=layers[index]
    if (not g.enabled or not g.opacity or g.paint!='GRADIENT'
            or marker!=(g.as_pointer(),_signature(scene,index))
            or signature!=_signature(scene)):return
    fixed=_static_inputs(scene,colorspace,signature)
    old=parent['fixed']
    # The layer snapshot at fixed[1] was checked above, excluding just
    # the baked fields. Never reuse dirty images or a changed render setup.
    if not fixed or old[0]!=fixed[0] or old[2:]!=fixed[2:]:return
    i=parent['mode_slots'].get(g.as_pointer())
    if i is None:return
    data=parent['metadata']
    ax,ay,tx,ty=map(int,data[4,i])
    w,h=parent['size']
    if (tx,ty)!=(0,0) or tuple(data[5,i,:2])!=(w,h):return
    sample=_stationary_ramp(g,(0.,0.,1.,1.),(w,h),(slice(0,h),slice(0,w)),parent['half_coords'],None)
    if not _update_stationary_ramp(cache,parent['stationary_tex'],(ax,ay),sample):return
    # No stale sibling may become readable. The ordinary refresh path will
    # fetch the new Viewer and regenerate the prediction before publication.
    del _ready['global']
    parent['fixed']=fixed
    _refresh['global']=(key,parent)
    # A crop made from this exact parent already sees the updated tile.
    # Retire it until its own Viewer region and baseline have been refreshed.
    if 'local' in _ready:
        local_key,crop=_ready['local']
        if (local_key[0][:2]==prior[0][:2] and local_key[1:]==prior[1:]
                and crop.get('raw_input') and crop.get('fixed')==old
                and crop.get('stationary_tex') is parent['stationary_tex']
                and crop['mode_slots'].get(g.as_pointer())==i
                and not crop.get('feather_tiles') and 'released' not in crop):
            del _ready['local']
            crop['fixed']=fixed
            _refresh['local']=((local_key[0],*key[1:]),crop)


def _retain_siblings(scene,colorspace):
    revision=(grade._compositing['started'],grade._compositing['finished'])
    generation=(scene.session_uid,ops.mask_map_version)
    for slot,(key,_) in tuple(_refresh.items()):
        if key[0][:2]!=generation or key[1:]!=revision:
            del _refresh[slot]
    if not _ready:return
    if _reuse is None:
        # Bypass and Reset Light have no released slider to rebase. Keep only
        # the previous generation's immutable inputs. Warmup rechecks the full
        # static signature before rebuilding the prediction from new light values.
        entry=_ready.get("global")
        if entry is None:return
        key,state=entry
        if (key[0][:2]!=generation or key[1:]!=(revision[0]-1,revision[1]-1)
                or not is_global_adjustment(state) or not state.get("fixed")
                or state.get("feather_tiles") or "released" in state
                or state.get("light_edits",())==grade.light_edits(scene.crypto_color)):
            return
        _refresh["global"]=((key[0],*revision),state)
        del _ready["global"]
        return
    signature,edited=_reuse
    if (edited['edit_key'][3]!='adjustment' or edited['edit_key'][:2]!=generation
            or edited.get('adjustment')=='material_tint' or not edited.get('fixed')):return
    if not any(k[1:]!=revision for k,_ in _ready.values()):return
    if signature!=_signature(scene):return
    fixed=_static_inputs(scene,colorspace,signature)
    if fixed is None or fixed!=edited.get('fixed'):return
    for slot,(key,state) in tuple(_ready.items()):
        if (key[0][:2]!=generation or key[1:]==revision or key[1]!=edited['revision']
                or not state.get('raw_input') or state.get('fixed')!=fixed
                or state.get('feather_tiles') or 'released' in state):
            continue
        del _ready[slot]
        _refresh[slot]=((key[0],*revision),state)


def _refresh_parameters(scene,state,adjustment):
    """Keep immutable masks, UVs and stationary fills, refresh Viewer and grading."""
    from . import raw_preview
    viewer=ops.viewer_image()
    if not viewer or not viewer.has_data or tuple(viewer.size)!=state['size']:return False
    x,y=state['offset']
    w,h=state['output'].width,state['output'].height
    # The full-frame layer and its parent share one texture on rebase.
    # A single float32 upload costs at most the two former float16 copies
    # and avoids scanning all channels on the main thread between gestures.
    shared=(_reuse and _reuse[1].get('gradient_static') and is_global_adjustment(state)
            and state['stationary_tex'] is _reuse[1].get('stationary_tex'))
    state['base_tex']=_viewer_region(scene,viewer,x,y,w,h,full=shared)
    state.pop('curve_override',None)
    state['light_start']=state['light_edits']=grade.light_edits(scene.crypto_color)
    state.pop('raw_previous_tex',None)
    state.pop('shown',None)
    parent=_ready.get('global')
    if parent and parent[0]==_ready_key(scene,('picture',),None,'warm',False,()):
        # A cropped replay uses the same lookup rows as this settled frame.
        # The next curve edit replaces the table instead of mutating it.
        for field in ('curve_values','curve_old','curve_rows','curve_old_tex'):
            state[field]=parent[1][field]
    else:
        state['curve_values']=state['curve_old']=raw_preview.curve_table(scene,state)
        state['curve_old_tex']=_texture(state['curve_old'])
    state['raw_values']=state['raw_old']=raw_preview.parameters(scene,state)
    state['raw_old_tex']=_texture(state['raw_old'])
    state['bloom']=state['bloom_old']=raw_preview.bloom_values(scene.crypto_color)
    state['grain']=scene.crypto_color.grain/100
    state['raw_revision']+=1
    state.update(adjustment=adjustment,revision=grade._compositing['started'])
    return True


def _local_from_global(scene,key,adjustment,colorspace):
    """Crop the full replay by translating tile coordinates, never the atlas."""
    from . import raw_preview
    path=key[0][2]
    entry=_ready.get('global')
    if (key[0][4] or len(path)!=2 or adjustment=='material_tint' or not entry
            or entry[0]!=_ready_key(scene,('picture',),None,'warm',False,())):
        return
    full=entry[1]
    settings=scene.crypto_color
    owner=settings.items[path[1]]
    if (not owner.enabled or settings.glare or settings.compare or not _same_parent(scene,full,colorspace)):
        return
    factors=_replay_factors(scene,ops.preview_masks[None],ops.display_prefix)
    coverage=_coverage(owner,ops.preview_masks[None],factors)
    if coverage is None:return
    active,(ys,xs)=coverage
    if not active.any():return
    if not _fits_replay(active.size*84,0,full['stationary_tex']):return
    rows=slice(full['size'][1]-ys.stop,full['size'][1]-ys.start)
    x,y=xs.start,rows.start
    # Atlas origins stay absolute. Shader lookup subtracts the tile's
    # destination origin from the pixel in this smaller framebuffer.
    metadata=full['metadata'].copy()
    metadata[4,:,2:]-=(x,y)
    masks=[(name,(ax,ay,tx-x,ty-y),extent)
           for name,(ax,ay,tx,ty),extent in full['raw_masks']]
    state={k:full[k] for k in (
        'version','scene','revision','half_coords','size','grain','grain_dimensions','bounded',
        'raw_input','colorspace','post_indices','stack_indices','mode_slots','bloom','bloom_old',
        'curve_old','curve_values','curve_rows','stationary_tex','raw_masks_tex','curve_old_tex','ramp','original_ramp')}
    state.update(workspace_bytes=active.size*84,control=True,path=path,edit_key=key[0],adjustment=adjustment,feather_tiles={},
                 raw_revision=0,shape=0,origin=(0.,0.,0.,0.),box=tuple(owner.bbox),offset=(x,y),
                 mask_active=active,mask_window=(ys,xs),raw_masks=masks,metadata=metadata)
    state['raw_old']=state['raw_values']=raw_preview.parameters(scene,state)
    state['raw_old_tex']=_texture(state['raw_old'])
    state['base_tex']=_viewer_region(scene,ops.viewer_image(),x,y,active.shape[1],active.shape[0])
    state['light_start']=state['light_edits']=grade.light_edits(settings)
    state['under_tex']=_texture(ops.raw_preview_source[ys,xs][::-1])
    state['weight_tex']=_texture(active[::-1],'R32F')
    return _allocate_replay(state)


def _allocate_replay(state):
    state['operations_tex']=(_operation_texture(state,state['metadata'],state['raw_old'],state['mask_active'].shape[::-1])
                             if state.get('raw_input') else _texture(state['metadata']))
    state['output']=gpu.types.GPUTexture(state['mask_active'].shape[::-1],format='RGBA32F')
    state['fb']=gpu.types.GPUFrameBuffer(color_slots=(state['output'],))
    return state


def _same_parent(scene,parent,colorspace):
    # These callers already checked the exact compositor generation. Dirty
    # images invalidate all slots via _image_update, but must never qualify
    # for cross-generation parameter refresh through 'fixed'.
    signature=_signature(scene)
    if parent.get('fixed'):
        return parent['fixed']==_static_inputs(scene,colorspace,signature)
    return parent.get('snapshot')==(colorspace,signature)


def _layer_from_parent(scene,key,g,colorspace):
    """Promote a stationary fill without rebuilding the matching parent replay."""
    path=key[0][2]
    full=path[0]=='picture'
    if not str(path[-1]).startswith('layer:'):return
    entry=_ready.get('global' if full else 'local')
    if not entry or entry[0]!=_ready_key(scene,path[:-1],None,'warm',False,()):
        return
    local=entry[1]
    settings=scene.crypto_color
    owner=settings if full else settings.items[path[1]]
    if (local.get('feather_tiles') or settings.glare
            or (not full and (not owner.enabled or owner.stack_mode!='PASS')) or not owner.stack_opacity
            or not g.enabled or not g.opacity or g.mode not in FILL_MODES
            or settings.compare or not _same_parent(scene,local,colorspace)):
        return
    workspace=local['mask_active'].size*84
    if not _fits_replay(workspace,0,local['stationary_tex']):return
    prefix=ops.display_prefix
    display=prefix[1] if prefix is not None and prefix[0]==ops._prefix_signature(scene) else _clean_base(settings)
    i=local['mode_slots'].get(g.as_pointer())
    if i is None:return
    metadata=local['metadata'].copy()
    if i<1 or tuple(metadata[0,i,:2])!=(0,FILL_MODES[g.mode]):return
    metadata[:,i]=0
    metadata[0,i]=1,FILL_MODES[g.mode],-1,0
    # Share immutable inputs only. Each slot writes its own output, baseline
    # and parameter textures, so either can be refreshed or evicted first.
    state={k:local[k] for k in (
        'version','scene','revision','half_coords','box','size','offset','grain','grain_dimensions',
        'bounded','raw_input','colorspace','raw_masks','post_indices','stack_indices','mask_window',
        'mask_active','bloom','bloom_old','raw_old','raw_values','curve_old','curve_values','curve_rows',
        'base_tex','under_tex','weight_tex','stationary_tex','raw_masks_tex','raw_old_tex','curve_old_tex')}
    ramp=_ramp(g)
    state.update(workspace_bytes=workspace,control=True,path=path,edit_key=key[0],adjustment=None,feather_tiles={},raw_revision=0,
                 mode_slots={k:v for k,v in local['mode_slots'].items() if v!=i},
                 shape=int(g.kind=='RADIAL'),origin=_line(g,state['box'],state['size']),
                 ramp=ramp,original_ramp=ramp,metadata=metadata)
    if full and g.paint=='GRADIENT' and local.get('fixed'):
        index=int(path[-1][6:])
        state['gradient_static']=(g.as_pointer(),_signature(scene,index))
    if local.get('light_edits') and display is None:
        # Do not let a fill retain writable ping-pong targets from its parent.
        state['under_tex']=local['light_base_tex']
        state['light_start']=state['light_edits']=local['light_edits']
    if display is not None:
        # Match begin's display-space input while sharing the unchanged atlas.
        state['raw_input']=False
        state['under_tex']=_texture(display[state['mask_window']][::-1])
    if g.paint=='IMAGE':
        state['weight']=state['mask_active']
        if not uv_preview.prepare(state,g):return
        del state['weight']
        state['original_uv']=state['uv']=uv_preview.transform(g)
    return _allocate_replay(state)


def before_delete(scene,owner,index):
    """Capture only identities. Collection removal can invalidate every layer pointer."""
    global _deleted_fill
    _deleted_fill=None
    if grade.busy() or owner.stack_mode!='PASS' or not _ready:return
    if not index and hasattr(owner,'mix_mode') and grade._material_tint(owner):return
    revision=grade._compositing['started'],grade._compositing['finished']
    if not any(k[1:]==revision for k,_ in _ready.values()):return
    pointers=[g.as_pointer() for g in owner.layers]
    image=owner.layers[index].image
    return revision,pointers.pop(index),pointers,_signature(scene),image.as_pointer() if image else None


def after_delete(scene,owner,previous):
    global _deleted_fill
    if not previous or (hasattr(owner,'mix_mode') and grade._material_tint(owner)):return
    revision,pointer,remaining,before,image=previous
    remap=dict(zip(remaining,(g.as_pointer() for g in owner.layers)))
    _deleted_fill=revision,pointer,remap,before,_signature(scene),image


def _delete_inputs_match(old,fixed,before,image):
    """Only the stack signature and the removed image reference may differ."""
    if not old or old[1]!=before[2:]:return False
    images=old[5]
    if image is not None:
        # A texture can occur more than once, including nonadjacent layers.
        if not any(item[0]==image and images[:j]+images[j+1:]==fixed[5]
                   for j,item in enumerate(images)):return False
    elif images!=fixed[5]:return False
    return old[0]==fixed[0] and old[2:5]==fixed[2:5] and old[6:]==fixed[6:]


def _retain_after_delete(scene,colorspace):
    """Remove a stationary operation while preserving immutable atlas coordinates."""
    global _deleted_fill
    prior,pointer,remap,before,after,image=_deleted_fill
    _deleted_fill=None
    revision=grade._compositing['started'],grade._compositing['finished']
    if prior==revision or before[:-1]!=after[:-1] or after!=_signature(scene):return
    fixed=_static_inputs(scene,colorspace,after)
    if not fixed:return
    for slot in ('global','local'):
        if slot not in _ready:continue
        key,state=_ready[slot]
        old=state.get('fixed')
        if (key[1:]!=prior or key[0][:2]!=(scene.session_uid,ops.mask_map_version)
                or not _delete_inputs_match(old,fixed,before,image)
                or state.get('feather_tiles') or 'released' in state):continue
        i=state['mode_slots'].get(pointer)
        if i is None:continue
        data=state['metadata']
        if not 0<i<data.shape[1]-1 or data[0,i,0]!=0:continue
        # A lone fill takes its group start/end with it.
        single=data[0,i-1,0]==2 and data[0,i+1,0]==3
        first,last=(i-1,i+2) if single else (i,i+1)
        if last-first==data.shape[1]:continue
        state['metadata']=np.delete(data,slice(first,last),axis=1)
        state['operations_tex']=_texture(state['metadata'])
        for field in ('mode_slots','stack_indices','post_indices'):
            state[field]={remap.get(k,k) if field=='mode_slots' else k:
                          v if v<first else v-(last-first)
                          for k,v in state[field].items() if v<first or v>=last}
        state['fixed']=fixed
        del _ready[slot]
        _refresh[slot]=((key[0],*revision),state)


def mark_picked_fill(scene,path,fill):
    """Remember just the pre-edit revision, never retain an RNA reference."""
    global _picked_fill
    _picked_fill=None
    if not _ready or grade.busy() or not fill or not fill.enabled or not fill.opacity:return
    if fill.paint not in {'SOLID','GRADIENT'} or not str(path[-1]).startswith('layer:'):return
    if path[0]=='mask' and grade._material_tint(scene.crypto_color.items[path[1]])==fill:return
    key=_ready_key(scene,path,fill,None,False,())
    if not any(k[1:]==key[1:] and k[0][:2]==key[0][:2] for k,_ in _ready.values()):return
    _picked_fill=key,fill.as_pointer(),_signature(scene)


def commit_picked_fill(scene):
    global _picked_fill
    if _picked_fill and len(_picked_fill)==3:
        _picked_fill=(*_picked_fill,_signature(scene))


def _refresh_picked_fill(scene,colorspace,cache):
    """Patch one display fill only when nothing else changed across the edit."""
    global _picked_fill
    pending,_picked_fill=_picked_fill,None
    if not pending or len(pending)!=4:return
    key,pointer,before,after=pending
    path=key[0][2]
    revision=grade._compositing['started'],grade._compositing['finished']
    if (key[0][:2]!=(scene.session_uid,ops.mask_map_version) or key[1:]==revision
            or before[:-1]!=after[:-1] or after!=_signature(scene)):return
    old=_static_inputs(scene,colorspace,before)
    if not old:return
    new=_static_inputs(scene,colorspace,after)
    settings=scene.crypto_color
    owner=settings if path[0]=='picture' else settings.items[path[1]]
    fill=owner.layers[int(path[-1][6:])]
    if fill.as_pointer()!=pointer:return
    viewer=ops.viewer_image()
    if not viewer or not viewer.has_data:return
    bases={}
    updated=set()
    for slot,(prior,state) in tuple(_ready.items()):
        if (prior[1:]!=key[1:] or prior[0][:2]!=key[0][:2] or state.get('feather_tiles')
                or state['size']!=tuple(viewer.size) or state.get('released') is not None):continue
        if state.get('raw_input') and state.get('fixed')!=old:continue
        if prior[0]==key[0]:
            state['original_ramp']=state['ramp']=_ramp(fill)
            state.pop('uploaded',None)
        else:
            i=state.get('mode_slots',{}).get(pointer)
            if i is None:continue
            atlas=state['stationary_tex']
            if id(atlas) not in updated:
                data=state['metadata']
                ax,ay,tx,ty=map(int,data[4,i])
                w,h=map(int,data[5,i,:2])
                x,y=state['offset']
                top=state['size'][1]-y-ty
                window=slice(top-h,top),slice(x+tx,x+tx+w)
                box=(0.,0.,1.,1.)
                mask=None
                if path[0]=='mask':
                    box=tuple(owner.bbox)
                    if owner.stack_mode=='PASS':
                        factors=_replay_factors(scene,ops.preview_masks[None],ops.display_prefix)
                        coverage=_coverage(owner,ops.preview_masks[None],factors)
                        if coverage is None:continue
                        factor,(ys,xs)=coverage
                        if top-h<ys.start or x+tx<xs.start:continue
                        mask=factor[top-h-ys.start:top-ys.start,x+tx-xs.start:x+tx+w-xs.start]
                        if mask.shape!=(h,w):continue
                sample=_stationary_ramp(fill,box,state['size'],window,state['half_coords'],mask)
                if not _update_stationary_ramp(cache,atlas,(ax,ay),sample):continue
                updated.add(id(atlas))
        x,y=state['offset']
        w,h=state['output'].width,state['output'].height
        roi=x,y,w,h
        if roi not in bases:
            bases[roi]=_viewer_region(scene,viewer,x,y,w,h)
        state['base_tex']=bases[roi]
        state['viewer_key']=_viewer_key(scene,viewer)
        for field in ('shown','calibrated','correction_tex','raw_previous_tex'):
            state.pop(field,None)
        state['revision']=revision[0]
        if state.get('raw_input'):state['fixed']=new
        _ready[slot]=((prior[0],*revision),state)
    return bool(bases)


def _prime_viewer(scene,viewer):
    """Separate large settled Viewer reads from replay uploads, including rebase."""
    source=ops.raw_preview_source
    if (scene.crypto_color.light_pass and viewer.has_data
            and tuple(viewer.size)==source.shape[1::-1] and source.nbytes>=16*1024**2
            and (_viewer_cache is None or _viewer_cache[0]!=_viewer_key(scene,viewer))):
        _viewer_pixels(scene,viewer)
        return True
    return False


def warmup(context,ui,cache,*,global_only=False,blend_path=None):
    global _reuse
    scene=context.scene
    if ops.raw_preview_source is None:
        if _ready or _refresh or _reuse is not None or _viewer_cache is not None:
            clear_cache()
        return
    if grade.busy() or ops.rendering() or ui.press or getattr(ui,'drag_preview',None):
        return
    viewer=ops.viewer_image()
    if viewer is None or context.space_data.image!=viewer:
        return
    _check_viewer(viewer)
    from . import raw_preview
    colorspace=raw_preview.key(scene)
    if colorspace is None:
        return
    # Mixed predictions are valid only during the uninterrupted edit chain.
    if _reuse is not None and _reuse[1].get('live_fill'):
        _reuse=None
    if _picked_fill and _refresh_picked_fill(scene,colorspace,cache):return True
    if _deleted_fill:_retain_after_delete(scene,colorspace)
    _retain_siblings(scene,colorspace)
    _refresh_global_gradient(scene,colorspace,cache)
    _prune_ready(scene)
    program=('drag_raw',False,colorspace)
    if program not in cache and ('warmup_failed',program) not in cache:
        try:
            cache[program]=_shader(False,False,colorspace)
        except (RuntimeError,ValueError,MemoryError) as exc:
            cache[('warmup_failed',program)]=True
            print('CryptoFiner raw shader warmup unavailable:',exc)
    if ('warmup_failed',program) in cache:return
    if scene.crypto_color.glare:
        from . import bloom_preview
        for kind in ('highlights','down','up'):
            bloom_preview._program(cache,kind)
    # Keep every tab's default edit ready before navigation. Hovering a
    # different kind of control cannot evict another tab's prepared state.
    global_target=(('picture',),None,'warm',False,())
    targets=[global_target]
    if blend_path:
        # A mode menu needs a replay with the entire stack baked in. Do
        # not prepare unrelated drag targets while the menu is opening.
        if blend_path[0]=='mask' and blend_path[1]==scene.crypto_color.index:
            targets.insert(0,_object_warm_target(scene.crypto_color))
    elif not global_only:
        settings=scene.crypto_color
        preferred=_warm_target(settings,ui)
        if preferred and preferred[0][0]=='mask' and len(preferred[0])>2:
            targets.append(_object_warm_target(settings))
        targets.extend((preferred,_object_warm_target(settings),_layer_warm_target(settings),
                        _global_layer_warm_target(settings)))
    if "global" in _ready and (getattr(ui,"advanced",None) or ui.tab=='mask'):
        entry,full=_ready["global"]
        if entry==_ready_key(scene,*global_target) and _warm_lighting(scene,ui,cache,full):
            return True
    slots=set()
    for candidate in targets:
        if candidate is None:continue
        key=_ready_key(scene,*candidate)
        slot=_ready_slot(key)
        if slot in slots:continue
        slots.add(slot)
        if _needs_warm(key):
            target=candidate
            break
    else:return
    path,g,adjustment,all_objects,targets=target
    slot=_ready_slot(key)
    # Prime the CPU snapshot on its own idle draw. Do not mark the target
    # attempted or hold a partial replay. A press can still begin immediately.
    if slot=='global' and not blend_path and _prime_viewer(scene,viewer):
        return True
    _warm_attempt[slot]=key
    _ready.pop(slot,None)
    state=None
    if _reuse is not None:
        signature,previous=_reuse
        if previous.get('edit_key')==key[0]:
            _reuse=None
            if signature==_signature(scene) and _rebase(scene,previous,g,adjustment):
                state=previous
    retired=_refresh.pop(slot,None)
    if (state is None and retired is not None and retired[0]==key
            and retired[1]['fixed']==_static_inputs(scene,colorspace,_signature(scene))):
        previous=retired[1]
        if _refresh_parameters(scene,previous,adjustment):
            state=previous
    if state is None and slot=='local':
        state=_local_from_global(scene,key,adjustment,colorspace)
    if state is None and slot in {'layer','global_layer'} and g is not None:
        state=_layer_from_parent(scene,key,g,colorspace)
    if state is None:
        # Do not keep discarded GPU resources alive through the replacement upload.
        retired=previous=None
        if slot=='global' and _reuse is not None:
            # A released layer may still own the previous full atlas. A new
            # parent will supply that layer again. Never let a superseded
            # large replay block the first warm attempt of this generation.
            old=_reuse[1].get('stationary_tex')
            if old is not None and (old.width*old.height*16 > LIMIT or _reuse[0]!=_signature(scene)):
                _reuse=None
            old=None
        if (slot=='global' and not blend_path and ops.preview_masks.get(None) is not None
                and uv_preview.prime_window(scene.crypto_color,ops.preview_masks[None])):
            # Only the immutable UV window is cached. Recheck all dependencies
            # on the next draw before creating or publishing any replay.
            _warm_attempt.pop(slot,None)
            return True
        dummy=SimpleNamespace(edit=path,wipe=None,clip=False,drag_preview=None)
        begin(context,dummy,g,path,adjustment=adjustment,all_objects=all_objects,targets=targets,use_ready=False)
        state=dummy.drag_preview
    if state is not None:
        if 'base' in state and scene.crypto_color.light_pass and state['base'].size>=4*1024**2:
            state['full_viewer']=True
        state['current']=state['origin']
        viewport=gpu.state.viewport_get()
        try:
            _render(state,cache,warm=True)
        finally:
            gpu.state.viewport_set(*viewport)
            gpu.state.blend_set('ALPHA')
        state['current']=None
        if state.get('raw_input'):
            signature=_signature(scene)
            state['fixed']=_static_inputs(scene,colorspace,signature)
            state['grade_prefix']=signature[0][:-1]
            state['snapshot']=(colorspace,signature) if not state['fixed'] else None
        state['viewer_key']=_viewer_key(scene,viewer)
        _ready[slot]=(key,state)
    return True


def _stationary_ramp(g,box,size,window,half,mask):
    # Freeze all RNA inputs for later draws and the CPU fallback.
    gradient=SimpleNamespace(paint=g.paint,kind=g.kind,opacity=g.opacity,angle=g.angle,
        offset=tuple(g.offset),scale=g.scale,pos_a=g.pos_a,pos_b=g.pos_b,
        color_a=tuple(g.color_a),color_b=tuple(g.color_b),alpha_a=g.alpha_a,alpha_b=g.alpha_b,
        stops=[SimpleNamespace(position=v.position,color=tuple(v.color),alpha=v.alpha) for v in g.stops])
    return gradient,box,size,window,half,None if mask is None else mask.copy()


def _stationary_program():
    info=gpu.types.GPUShaderCreateInfo()
    info.vertex_in(0,"VEC2","pos")
    info.fragment_out(0,"VEC4","frag")
    info.sampler(0,"FLOAT_2D","ramps")
    info.sampler(1,"FLOAT_2D","maskMap")
    info.push_constant("VEC4","params")
    info.push_constant("VEC4","firstLine")
    info.push_constant("VEC2","imageSize")
    info.push_constant("IVEC2","atlasOrigin")
    info.push_constant("INT","hasMask")
    info.vertex_source("void main(){ gl_Position=vec4(pos*2.-1.,0.,1.); }")
    info.fragment_source(_RAMP_SOURCE + """
        void main(){
            ivec2 local=ivec2(gl_FragCoord.xy)-atlasOrigin;
            vec2 pixel=vec2(local)+.5+params.xy;
            if(imageSize.x>0.) pixel=uintBitsToFloat(floatBitsToUint(pixel/imageSize)&uvec2(0xffffe000u))*imageSize;
            frag=ramp(pixel,firstLine,0,int(params.w));
            if(hasMask!=0) frag.a*=texelFetch(maskMap,local,0).r;
        }""")
    shader=_compile_preview(info)
    return shader,batch_for_shader(shader,"TRIS",{"pos":((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})


def _update_stationary_ramp(cache,atlas,position,sample):
    if cache.get("stationary_ramp") is False:return False
    viewport=gpu.state.viewport_get()
    blend=gpu.state.blend_get()
    try:
        if "stationary_ramp" not in cache:
            cache["stationary_ramp"]=_stationary_program()
        shader,quad=cache["stationary_ramp"]
        if isinstance(sample,np.ndarray):
            # Stack and post masks use a black tile with the mask in alpha.
            h,w=sample.shape[:2]
            mask=sample[...,3]
            origin=(0,0)
            line=(0.,0.,0.,0.)
            radial=half=False
            values=np.array(((0.,0.,0.,0.,1.),),np.float32)
        else:
            g,box,size,(y,x),half,mask=sample
            h,w=y.stop-y.start,x.stop-x.start
            origin=(x.start,size[1]-y.stop)
            line=_line(g,box,size)
            radial=g.kind=="RADIAL"
            values=np.asarray(_ramp(g),np.float32)
            if mask is not None:mask=mask[::-1]
        data=np.zeros((3,len(values),4),np.float32)
        data[0]=values[:,:4]
        data[2,:,0]=values[:,4]
        ramps=_texture(data)
        mask_tex=_texture(mask,"R32F") if mask is not None else None
        fb=gpu.types.GPUFrameBuffer(color_slots=(atlas,))
        with fb.bind():
            gpu.state.viewport_set(*position,w,h)
            gpu.state.blend_set("NONE")
            shader.bind()
            shader.uniform_float("firstLine",line)
            shader.uniform_float("params",(*origin,int(radial),len(values)))
            shader.uniform_float("imageSize",size if half else (0.,0.))
            shader.uniform_int("atlasOrigin",position)
            shader.uniform_int("hasMask",int(mask is not None))
            shader.uniform_sampler("ramps",ramps)
            shader.uniform_sampler("maskMap",mask_tex if mask is not None else ramps)
            quad.draw(shader)
        return True
    except (RuntimeError,ValueError,TypeError,MemoryError,BufferError) as exc:
        print("CryptoFiner stationary GPU ramp unavailable:",exc)
        cache["stationary_ramp"]=False
        return False
    finally:
        gpu.state.viewport_set(*viewport)
        gpu.state.blend_set(blend)


def _stationary_atlas(samples,size,cache):
    # layerSample bounds every lookup by tile extent. Padding is never read.
    atlas=gpu.types.GPUTexture(size,format="RGBA32F")
    for sample,position in samples:
        if isinstance(sample,dict):continue
        if not _update_stationary_ramp(cache,atlas,position,sample):
            atlas=None
            data=np.zeros((size[1],size[0],4),np.float32)
            for value,(x,y) in samples:
                if isinstance(value,dict):continue
                tile=value if isinstance(value,np.ndarray) else _sample_ramp(*value)
                h,w=tile.shape[:2]
                data[y:y+h,x:x+w]=tile
                del tile
            atlas=_texture(data)
            del data
            break
    # UV sampling consumes its inputs. Run only after ramp fallback is settled.
    for sample,position in samples:
        if isinstance(sample,dict):
            uv_preview.sample_stationary(sample,cache,atlas,position)
    return atlas


def _upload(state,cache,*,warm=False):
    h,w=state['weight'].shape
    # A cold gesture must not wait for the whole Viewer precision scan.
    upload_base=_viewer_texture if warm and not state.pop('full_viewer',False) else _texture
    state['base_tex']=upload_base(state.pop('base'))
    weight=state.pop('weight')
    if state.pop('unit_weight',False):
        weight=np.ones((1,1),np.float32)
    state['weight_tex']=_texture(weight,'R32F')
    state['under_tex']=_texture(state.pop('under'))
    meta=state.pop('operations')
    state['operations_tex']=(_operation_texture(state,meta,state['raw_old'],(w,h))
                             if state.get('raw_input') else _texture(meta))
    state['stationary_tex']=_stationary_atlas(state.pop('stationary'),state.pop('atlas_size'),cache)
    if state.get('raw_input'):
        state['raw_masks_tex']=_texture(state.pop('raw_atlas'),'R32F')
        state['raw_old_tex']=_texture(state['raw_old'])
        state['curve_old_tex']=_texture(state['curve_old'])
    state['output']=gpu.types.GPUTexture((w,h),format='RGBA32F')
    state['fb']=gpu.types.GPUFrameBuffer(color_slots=(state['output'],))


def _bind_glow(shader,state,cache,values):
    if values is None:
        shader.uniform_sampler('rawGlow',state['base_tex'])
        return
    from . import bloom_preview
    threshold,size,strength,saturation,tint=values
    glow,_=bloom_preview.render(state,cache,threshold,size)
    # Down/up passes use texture units 0 and 1 for image and fine. Binding
    # the grading shader does not restore its inputs. Restore both even for
    # the baseline pass, otherwise the bad frame persists in rawPrevious.
    shader.bind()
    shader.uniform_sampler('picture',state['base_tex'])
    shader.uniform_sampler('weightMap',state['weight_tex'])
    shader.uniform_sampler('rawGlow',glow)


def _warm_lighting(scene,ui,cache,state):
    """Prepare at most one source plane on an idle frame, prioritising hover."""
    hover=ui.hover or ()
    target=getattr(ui,"advanced",None)
    selection=(ui.tab=='mask' and ui.open.get('mask_selection') or
               hover and (hover[0] in {'selection_swatch','selection_color','selection_pick'}
                          or hover[1:2]==('selection',)))
    if selection:
        settings=scene.crypto_color
        if not 0<=settings.index<len(settings.items):return
        target=(settings.layer,settings.items[settings.index].name)
    if not target:return
    session=ops.lighting_for(scene)
    if not session or target[0]!=session.layer or target[1] not in session.names:return
    from . import light_preview
    index=session.names.index(target[1])
    preferred=(hover[-1].removeprefix('light_') if hover and hover[0] in {'slider','light_color'}
               and isinstance(hover[-1],str) else None)
    keys=[]
    if target==getattr(ui,"advanced",None):
        item=scene.crypto_color.items.get(target[1])
        if item is None:return
        profile=session.profiles[index]
        visible=profile.visible(item,ui.all_passes==target)
        keys=[key for key in grade.LIGHT_PASSES if key in visible]
        keys.sort(key=lambda key:(key!=preferred,-profile.influence[key]))
    if selection:
        position=1 if keys and keys[0]==preferred else 0
        keys[position:position]=light_preview.SELECTION_PLANES
    if not keys:return
    state.setdefault('light_base_tex',state['under_tex'])
    return light_preview.warm_next(state,cache,session,index,keys)


def _light_input(state,cache):
    edits=state['light_edits']
    if 'raw_previous_tex' not in state and state['light_start']!=edits:
        # A cold grab may arrive before the idle prediction. Calibrate on
        # the original light values before drawing the first moved frame.
        state['light_edits']=state['light_start']
        try:_render(state,cache,warm=True)
        finally:
            state['light_edits']=edits
            state.pop('shown',None)
    if state.get('light_uploaded',())==edits:return
    from . import light_preview
    session=ops.lighting
    if session is None or state['version']!=ops.mask_map_version:
        raise ValueError("Light pass generation expired")
    state.setdefault('light_base_tex',state['under_tex'])
    state['under_tex']=light_preview.mix(state,cache,session,edits)
    state['light_uploaded']=edits
    state.pop('bloom_revision',None)
    state.pop('bloom_threshold',None)


def _render(state,cache,*,warm=False):
    global draws
    uv='uv' in state
    if uv:uv_preview.prepare_proxy(state)
    raw=state.get('raw_input',False)
    program=('drag_raw',uv,state['colorspace']) if raw else 'drag_uv' if uv else 'drag_roi'
    if 'drag_display' not in cache:
        cache['drag_display']=_shader(True)
    if program not in cache:
        cache[program]=_shader(False,uv,state['colorspace'] if raw else None)
    if 'output' not in state:
        _upload(state,cache,warm=warm)
    elif 'base' in state:
        # The retry timer can read the Viewer but only a draw may upload it.
        state['base_tex']=_texture(state.pop('base'))
    if raw and 'light_edits' in state:
        _light_input(state,cache)
    w,h=state['output'].width,state['output'].height
    x,y=state['offset']
    if state.get('uploaded') != state['ramp']:
        ramp,original=state['ramp'],state['original_ramp']
        data=np.zeros((4,max(len(ramp),len(original)),4),np.float32)
        for row,points in enumerate((original,ramp)):
            values=np.asarray(points,np.float32)
            data[row,:len(points)]=values[:,:4]
            data[row+2,:len(points),0]=values[:,4]
        state['ramp_tex']=_texture(data)
        state['uploaded']=ramp
    revision=(state['current'],state['ramp'],state.get('uv'),state.get('raw_revision',0))
    if state.get('shown') != revision:
        sh,quad=cache[program][:2]
        with state['fb'].bind():
            gpu.state.viewport_set(0,0,w,h)
            gpu.state.blend_set('NONE')
            sh.bind()
            sh.uniform_float('rect',(-1,-1,2,2))
            sh.uniform_float('imageSize',state['size'] if state['half_coords'] else (0.,0.))
            sh.uniform_float('grainAmount',state['grain'])
            sh.uniform_int('grainDimensions',state['grain_dimensions'])
            sh.uniform_int('newCount',len(state['ramp']))
            sh.uniform_int('bounded',int(state['bounded']))
            sh.uniform_float('firstLine',state.get('original_uv',state['origin']))
            sh.uniform_float('lastLine',state.get('uv',state['current']))
            sh.uniform_float('params',(x,y,state['shape'],len(state['original_ramp'])))
            sh.uniform_sampler('ramps',state['ramp_tex'])
            sh.uniform_sampler('picture',state['base_tex'])
            sh.uniform_sampler('weightMap',state['weight_tex'])
            sh.uniform_sampler('underlay',state['under_tex'])
            sh.uniform_sampler('operations',state['operations_tex'])
            sh.uniform_sampler('stationary',state['stationary_tex'])
            if not raw:
                sh.uniform_sampler('correctionMap',state.get('correction_tex',state['base_tex']))
            if uv:
                uv_preview.bind(sh,state)
            if raw:
                for name,tex in cache[program][2].items():
                    sh.uniform_sampler(name,tex)
                sh.uniform_sampler('rawMasks',state['raw_masks_tex'])
                sh.uniform_float('fullSize',state['size'])
                if 'raw_previous_tex' not in state:
                    predicted=gpu.types.GPUTexture((w,h),format='RGBA32F')
                    fb=gpu.types.GPUFrameBuffer(color_slots=(predicted,))
                    with fb.bind():
                        gpu.state.viewport_set(0,0,w,h)
                        sh.uniform_int('rawBaseline',1)
                        sh.uniform_sampler('rawParameters',state['raw_old_tex'])
                        sh.uniform_sampler('rawCurve',state['curve_old_tex'])
                        sh.uniform_sampler('rawPrevious',state['base_tex'])
                        _bind_glow(sh,state,cache,state['bloom_old'])
                        gpu.state.viewport_set(0,0,w,h)
                        sh.bind()
                        quad.draw(sh)
                    gpu.state.viewport_set(0,0,w,h)
                    state['raw_previous_tex']=predicted
                if state.get('raw_uploaded')!=state['raw_revision']:
                    state['raw_current_tex']=_texture(state['raw_values'])
                    # Curve tables are replaced, never edited in place. Keep the
                    # existing GPU texture throughout ordinary slider drags.
                    curve=state['curve_values']
                    if curve is state['curve_old']:
                        state['curve_current_tex']=state['curve_old_tex']
                    elif curve is not state.get('uploaded_curve'):
                        state['curve_current_tex']=_texture(curve)
                    state['uploaded_curve']=curve
                    # Grading mutates metadata in place. Mask rectangles may also change.
                    meta=state['metadata']
                    params=state['raw_values']
                    uploaded=(meta.tobytes(),params[8:10,1:].tobytes(),w,h)
                    if state.get('uploaded_operations')!=uploaded:
                        state['operations_now_tex']=_operation_texture(state,meta,params,(w,h))
                        state['uploaded_operations']=uploaded
                    if 'raw_atlas_current' in state:
                        state['raw_masks_now_tex']=_texture(state['raw_atlas_current'],'R32F')
                    state['raw_uploaded']=state['raw_revision']
                sh.uniform_int('rawBaseline',0)
                sh.uniform_float('grainAmount',float(state['raw_values'][6,0,3]))
                sh.uniform_sampler('rawParameters',state['raw_current_tex'])
                sh.uniform_sampler('rawCurve',state['curve_current_tex'])
                sh.uniform_sampler('rawPrevious',state['raw_previous_tex'])
                sh.uniform_sampler('operations',state['operations_now_tex'])
                sh.uniform_sampler('rawMasks',state.get('raw_masks_now_tex',state['raw_masks_tex']))
                _bind_glow(sh,state,cache,state['bloom'])
                gpu.state.viewport_set(0,0,w,h)
                sh.bind()
            else:
                if not state.get('calibrated'):
                    corrected=gpu.types.GPUTexture((w,h),format='RGBA32F')
                    fb=gpu.types.GPUFrameBuffer(color_slots=(corrected,))
                    with fb.bind():
                        gpu.state.viewport_set(0,0,w,h)
                        sh.uniform_int('calibrate',1)
                        quad.draw(sh)
                    gpu.state.viewport_set(0,0,w,h)
                    state['correction_tex']=corrected
                    state['calibrated']=True
                    sh.uniform_sampler('correctionMap',corrected)
                sh.uniform_int('calibrate',0)
            quad.draw(sh)
        state['shown']=revision
        if not warm:
            draws+=1


def mode_replay(scene,path,fill,value):
    """Borrow a finished replay. A hover never builds a cache or writes RNA."""
    if value not in FILL_MODES or not fill or not fill.enabled or not fill.opacity:
        return
    # Preserve-lighting tint is evaluated before the cached display stack.
    # A display-only replay would misrepresent a switch back to that mode.
    if path[0]=='mask' and path[-1]=='layer:0' and fill.tint_source and fill.paint=='SOLID':
        owner=scene.crypto_color.items[path[1]]
        if owner.stack_mode=='PASS' and value==('NORMAL' if owner.mix_mode=='RAW' else 'COLOR'):
            return
    pointer=fill.as_pointer()
    generation=(scene.session_uid,ops.mask_map_version)
    revision=(grade._compositing['started'],grade._compositing['finished'])
    for slot in (('local','global') if path[0]=='mask' else ('global',)):
        entry=_ready.get(slot)
        if not entry:continue
        key,state=entry
        if key[0][:2]!=generation or key[1:]!=revision:continue
        if slot=='local' and key[0][2]!=path[:2]:continue
        index=state.get('mode_slots',{}).get(pointer)
        if index is None or 'raw_previous_tex' not in state:continue
        if state['metadata'][0,index,1]!=FILL_MODES.get(fill.mode):continue
        return state,(index,FILL_MODES[value])


def draw_mode(state,cache,frame,size,theme,mode_pass):
    """Reuse the warm replay verbatim, swapping only its tiny operation table."""
    index,mode=mode_pass
    revision=(state['raw_revision'],index)
    if state.get('mode_revision')!=revision:
        state['mode_revision']=revision
        state['mode_tables']={}
    tables=state['mode_tables']
    if mode not in tables:
        metadata=state['metadata'].copy()
        metadata[0,index,1]=mode
        extent=state['output'].width,state['output'].height
        tables[mode]=_operation_texture(state,metadata,state['raw_values'],extent)
    # Share immutable inputs and the existing output. Keep the saved operation
    # table untouched and invalidate the normal draw's output stamp on reuse.
    replay=state.copy()
    replay.update(current=state['origin'],operations_now_tex=tables[mode])
    stamp=('blend',revision,mode)
    if state.get('shown')==stamp:
        replay['shown']=(replay['current'],replay['ramp'],replay.get('uv'),replay['raw_revision'])
    else:
        replay.pop('shown',None)
    state.pop('shown',None)
    draw(replay,cache,frame,size,theme)
    state['shown']=stamp


def checker_size(theme):
    # Blender 5.3 overlay_instance scales both theme.sizes.checker and
    # theme.sizes.pixel. The background shader multiplies those two values.
    pixel=bpy.context.preferences.system.pixel_size
    return theme.transparent_checker_size * pixel * pixel


def draw(state,cache,frame,size,theme):
    _render(state,cache)
    w,h=state['output'].width,state['output'].height
    x,y=state['offset']
    sh,quad = cache["drag_display"]
    l,b,r,t = frame
    # Same texel-centre convention as the Image Editor background overlay.
    l0,b0 = l+.5,b+.5
    sx,sy = (r-l)/state["size"][0],(t-b)/state["size"][1]
    dx,dy = 2/size[0],2/size[1]
    sh.bind()
    sh.uniform_float("rect",((l0+x*sx)*dx-1,(b0+y*sy)*dy-1,w*sx*dx,h*sy*dy))
    sh.uniform_float("mapping",(l0+x*sx,b0+y*sy,sx,sy))
    sh.uniform_sampler("picture",state["output"])
    sh.uniform_float("dark", (*theme.transparent_checker_primary, checker_size(theme)))
    sh.uniform_float("light", (*theme.transparent_checker_secondary, 1.))
    gpu.state.blend_set("ALPHA")
    quad.draw(sh)
