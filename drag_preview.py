"""One full-resolution display-stack replay for all fill editing.

The native compositor supplies the straight display input and final Viewer.
Stationary fills are sampled once inside the affected region. Every preview
replays their ordered blend operations around the edited fill; native Blender
commits the final image when the edit ends.
"""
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
LIMIT = 512 * 1024**2
# Bounded slots for Global, the current object, and the selected layer of
# each scope. Each state retains the existing LIMIT check.
_ready = {}
_reuse = None
_viewer_cache = None
_warm_attempt = {}


def clear_cache():
    global _reuse,_viewer_cache
    _ready.clear()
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


def _viewer_pixels(scene,viewer):
    global _viewer_cache
    key=(scene.session_uid,ops.mask_map_version,grade._compositing['started'],grade._compositing['finished'],tuple(viewer.size))
    if _viewer_cache is None or _viewer_cache[0]!=key:
        pixels=np.empty((viewer.size[1],viewer.size[0],4),np.float32)
        viewer.pixels.foreach_get(pixels.ravel())
        _viewer_cache=(key,pixels)
    return _viewer_cache[1]


def _signature(scene):
    s=scene.crypto_color
    owners=[]
    for owner in (s,*s.items):
        data=ops.stack_values(owner)
        data.pop('layer_index',None)
        data.update(grad1=ops.gradient_values(owner.grad1),grad2=ops.gradient_values(owner.grad2))
        if owner!=s:
            data.update(name=owner.name,enabled=owner.enabled,feather=owner.feather,bbox=tuple(owner.bbox),
                        neutral=tuple(owner.neutral),typical=tuple(owner.typical),
                        color=tuple(owner.color),mix=owner.mix_mode,fill=owner.fill,hue=owner.hue,
                        saturation=owner.saturation,keep=owner.keep_light,fill_type=owner.fill_type,
                        ramp=ops.gradient_values(owner.ramp))
        owners.append(data)
    return (ops._prefix_signature(scene),s.grain,s.compare,s.scene_gamma,repr(owners))


def _coverage(item, alpha, factors):
    cached = factors.get(item.name)
    if cached is not None and cached[0] == item.feather:
        return cached[1], cached[2]
    stored = ops.preview_masks.get(item.name)
    if stored is not None:
        return gradient_mask.factor(*stored, alpha, item.feather)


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


def _mask_in_roi(coverage, window, active):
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
    mask = np.zeros_like(active)
    mask[top-y.start:bottom-y.start,left-x.start:right-x.start] = part
    return mask


def _clean_base(settings):
    src = ops.preview_source
    if (src is None or src[0] != (settings.grade_view,settings.grade_look,settings.scene_exposure,settings.scene_gamma)
            or settings.g_temperature or settings.g_tint or settings.g_exposure or settings.g_hue
            or settings.g_saturation != 1 or settings.vignette or settings.glare or grade._tones_in_use(settings)):
        return None
    for item in settings.items:
        if item.enabled and (item.temperature or item.tint or item.exposure or
                item.mix_mode == "RAW" and (grade._material_tint(item) or item.fill or item.hue or item.saturation != 1)):
            return None
    return src[1]


def _operations(settings, selected, alpha, factors, window, active):
    """Display order, including layer-group boundaries and actual intersections."""
    operations = []
    found = False
    for i,owner in enumerate((settings,*settings.items),-1):
        if i >= 0 and not owner.enabled:
            continue
        mask = None if i < 0 else _mask_in_roi(_coverage(owner,alpha,factors),window,active)
        if mask is False:
            continue
        if i >= 0 and mask is None:
            return None
        box = (0.,0.,1.,1.) if i < 0 else tuple(owner.bbox)
        tint = grade._material_tint(owner) if i >= 0 else None
        if selected is not None and tint == selected:
            return None  # scene-linear material tint is upstream of the display cache
        if i >= 0 and owner.mix_mode != "RAW":
            amount = (tint.opacity*owner.stack_opacity/100 if tint.enabled else 0.) if tint else (0. if owner.fill_type == "GRADIENT" else owner.fill)
            if selected is None or amount or owner.hue or owner.saturation != 1:
                operations.append(dict(kind=4,mask=mask,amount=amount/100,brand=tuple(tint.color_a if tint else owner.color),
                                       hue=owner.hue,saturation=owner.saturation,neutral=tuple(owner.neutral),keep=owner.keep_light/100,owner=owner.name))
        legacy = [owner.grad1, owner.grad2]
        if i >= 0 and owner.fill_type == "GRADIENT":
            legacy.insert(0,owner.ramp)
        for g in legacy:
            if g == selected or (g.opacity and (g.enabled or i >= 0 and g == owner.ramp)):
                operations.append(dict(kind=int(g == selected),fill=g,box=box,mask=mask,domain=mask,owner=owner.name if i>=0 else ''))
                found |= g == selected
        layers = [g for g in owner.layers if g != tint and (g == selected or g.enabled and g.opacity and (g.paint != "IMAGE" or g.image))]
        if not layers or not owner.stack_opacity and selected is not None:
            continue
        mode = -1 if owner.stack_mode == "PASS" else FILL_MODES[owner.stack_mode]
        operations.append(dict(kind=2,mode=mode))
        for g in layers:
            operations.append(dict(kind=int(g == selected),fill=g,box=box,mask=mask if mode == -1 else None,domain=mask,owner=owner.name if i>=0 else ''))
            found |= g == selected
        operations.append(dict(kind=3,mode=mode,amount=owner.stack_opacity/100,mask=mask if mode != -1 else None,owner=owner.name if i>=0 else ''))
    return operations if found or selected is None else None


def _tile_window(domain, shape):
    if domain is None:
        return slice(0,shape[0]),slice(0,shape[1])
    ys,xs=np.nonzero(domain)
    return slice(int(ys.min()),int(ys.max())+1),slice(int(xs.min()),int(xs.max())+1)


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
    return best


def begin(context, ui, g, path=None, *, adjustment=None, all_objects=False, targets=(), use_ready=True, ready_only=False):
    global _reuse
    ui.drag_preview = None
    scene = context.scene
    settings = scene.crypto_color
    control = path is not None
    path = path if control else ui.edit
    if (not path or path[0] not in {"mask","picture"} or g is not None and not g.enabled and path[-1] != "ramp"
            or g is not None and g.paint == "GRADIENT" and g.kind not in {"LINEAR","RADIAL"}
            or not control and (g is None or g.paint != "GRADIENT")
            or settings.grain and scene.render.compositor_device != "GPU"
            or settings.compare or settings.scene_gamma != 1 or ui.wipe is not None or ui.clip
            or ops.owners_of(scene) is None or scene.view_settings.view_transform != "Raw"
            or scene.view_settings.exposure != 0 or scene.view_settings.gamma != 1
            or scene.render.use_border and scene.render.use_crop_to_border
            or len(scene.compositor_effects) != 1 or context.space_data.display_channels != "COLOR_ALPHA"):
        return
    viewer = ops.viewer_image()
    alpha = ops.preview_masks.get(None)
    if viewer is None or context.space_data.image != viewer or alpha is None:
        return
    size = alpha.shape[::-1]
    if size != (scene.render.resolution_x,scene.render.resolution_y) or alpha.size > 4096**2:
        return
    key=_ready_key(scene,path,g,adjustment,all_objects,targets)
    if use_ready:
        # A full-image raw replay can update every object's ordinary grading
        # parameters. During the previous commit, let that same prepared
        # replay handle a quick cross-tab grab instead of rebuilding an ROI.
        ready_now=_ready.get(_ready_slot(key))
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
                ui.drag_preview=full
                return
        _prune_ready(scene)
        slot=_ready_slot(key)
        ready=_ready.pop(slot,None)
        _warm_attempt.pop(slot,None)
        if not grade.busy() and ready is not None and ready[0]==key:
            _reuse=None
            state=ready[1]
            state.update(control=control,adjustment=adjustment,current=None,prepared=True)
            ui.drag_preview=state
            return
        _reuse=None
    if ready_only or grade.busy() or not viewer.has_data or tuple(viewer.size)!=size:
        return
    prefix = ops.display_prefix
    raw_input=adjustment is not None
    if not raw_input and prefix is not None and prefix[0] == ops._prefix_signature(scene):
        source,factors = prefix[1:]
    else:
        source,factors = _clean_base(settings),{}
        if raw_input or source is None:
            from . import raw_preview
            colorspace=raw_preview.key(scene)
            if colorspace is None or ops.raw_preview_source is None:
                return
            source=ops.raw_preview_source
            factors=prefix[2] if prefix is not None else {}
            raw_input=True
    if source is None or source.shape[:2] != alpha.shape:
        return
    owner = settings.items[path[1]] if path[0] == "mask" else settings
    feather_names=set(targets or (owner.name,)) if adjustment=='feather' and path[0]=='mask' else set()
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
    operations = _operations(settings,g,alpha,factors,window,active)
    if operations is None:
        return
    if not operations:
        operations=[dict(kind=5,amount=0.)]
    for op in operations:
        op['dynamic_mask']=op.get('owner') in feather_names and op.get('mask') is not None
    tiles=[(i,_tile_window(op.get('domain',op.get('mask')),active.shape)) for i,op in enumerate(operations)
           if op['kind']==0 or op['kind'] in (3,4) and op.get('mask') is not None]
    packed=_pack_tiles(tiles,active.shape)
    if packed is None:
        return
    atlas_size,locations=packed
    if active.size*68+atlas_size[0]*atlas_size[1]*16 > LIMIT:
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
                weight = mask if mask is not None else np.ones_like(active)
                metadata[0,i] = kind,FILL_MODES[fill.mode],-1,0
                continue
            slot,(ty,tx),(ax,ay)=tile_map[i]
            tile_shape=(ty.stop-ty.start,tx.stop-tx.start)
            tile_window=(slice(y.start+ty.start,y.start+ty.stop),slice(x.start+tx.start,x.start+tx.stop))
            tile_mask=mask[ty,tx] if mask is not None and not op['dynamic_mask'] else None
            metadata[0,i] = kind,FILL_MODES[fill.mode],slot,0
            metadata[4,i] = ax,ay,tx.start,active.shape[0]-ty.stop
            metadata[5,i,:2] = tile_shape[1],tile_shape[0]
            if fill.paint == 'IMAGE':
                sample = dict(size=size,offset=(x.start+tx.start,rows.start+active.shape[0]-ty.stop),
                              weight=active[ty,tx],half_coords=half,
                              uv=uv_preview.transform(fill),amount=fill.opacity/100,
                              mask=np.ascontiguousarray(tile_mask[::-1]) if tile_mask is not None else None)
                if not uv_preview.prepare(sample,fill):
                    return
                samples.append((sample,(ax,ay)))
            else:
                samples.append((_sample_ramp(fill,op['box'],size,tile_window,half,tile_mask),(ax,ay)))
        elif kind == 2:
            metadata[0,i] = kind,op['mode'],-1,0
        else:
            slot = -1
            if mask is not None:
                slot,(ty,tx),(ax,ay)=tile_map[i]
                value = np.zeros((ty.stop-ty.start,tx.stop-tx.start,4),np.float32)
                value[...,3] = mask[ty,tx][::-1]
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
        base=pixels[rows,x].copy(),under=np.ascontiguousarray(source[window][::-1]),weight=np.ascontiguousarray(weight[::-1]),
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
        for item in settings.items:
            if not item.enabled:
                continue
            mask=_mask_in_roi(_coverage(item,alpha,factors),window,active)
            if mask is None:
                return
            if mask is not False:
                tile=_tile_window(mask,active.shape)
                if item.name in feather_names:
                    actual=_mask_in_roi(_coverage(item,alpha,actual_factors),window,active)
                    mask=np.zeros_like(active) if actual is False else actual
                    if mask is None:return
                raw_tiles.append((item.name,mask,tile))
        pack=_pack_tiles([(name,tile) for name,_,tile in raw_tiles],active.shape)
        if pack is None:
            return
        (rw,rh),positions=pack
        if active.size*84+atlas_size[0]*atlas_size[1]*16+rw*rh*4 > LIMIT:
            return
        raw_masks=[]
        raw_atlas=np.zeros((rh,rw),np.float32)
        for (name,mask,(ty,tx)),(ax,ay) in zip(raw_tiles,positions):
            w,h=tx.stop-tx.start,ty.stop-ty.start
            raw_atlas[ay:ay+h,ax:ax+w]=mask[ty,tx][::-1]
            raw_masks.append((name,(ax,ay,tx.start,active.shape[0]-ty.stop),(w,h)))
            if name in feather_names:
                feather_tiles[name]=(ax,ay,ty,tx)
        mask_slots={name:i for i,(name,_,_) in enumerate(raw_masks,1)}
        for i,op in enumerate(operations):
            if op['dynamic_mask']:
                metadata[5,i,2]=mask_slots[op['owner']]
        state.update(raw_input=True,adjustment=adjustment,colorspace=colorspace,raw_masks=raw_masks,
                     raw_atlas=raw_atlas,post_indices=post_indices,stack_indices=stack_indices,metadata=metadata.copy(),raw_revision=0,
                     feather_tiles=feather_tiles,mask_window=window,mask_active=active)
        if feather_tiles:
            state['raw_atlas_current']=raw_atlas.copy()
        state['bloom']=state['bloom_old']=raw_preview.bloom_values(settings)
        state['raw_old']=state['raw_values']=raw_preview.parameters(scene,state)
        state['curve_old']=state['curve_values']=raw_preview.curve_table(scene,state)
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
    from . import raw_preview
    if curve is not None:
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
            mask=_mask_in_roi(changed,state['mask_window'],state['mask_active'])
            if mask is None:
                return False
            ax,ay,ty,tx=tile
            w,h=tx.stop-tx.start,ty.stop-ty.start
            state['raw_atlas_current'][ay:ay+h,ax:ax+w]=0. if mask is False else mask[ty,tx][::-1]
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
                grade.request(scene)
            else:
                grade.request_handle(scene,state["path"])
        # Bridge the first compositor job after release without flashing the old frame.
        if grade.busy():
            state["released"] = grade._compositing["finished"]
            ui.drag_preview = state



def _shader(display, uv=False, colorspace=None):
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
        info.push_constant("VEC2","imageSize")
        info.push_constant("FLOAT","grainAmount")
        info.push_constant("INT","grainDimensions")
        info.push_constant("INT","newCount")
        info.push_constant("INT","calibrate")
        info.push_constant("INT","bounded")
        for key in ("firstLine","lastLine","params"):
            info.push_constant("VEC4",key)
        ramp_source = """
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
            ivec2 extent=ivec2(texelFetch(operations,ivec2(operation,5),0).xy);
            ivec2 local=pixel-rect.zw;
            if(any(lessThan(local,ivec2(0)))||any(greaterThanEqual(local,extent))) return vec4(0.);
            return texelFetch(stationary,rect.xy+local,0);
        }
        vec3 replay(vec3 base,vec4 edited,ivec2 pixel,vec3 correction) {
            vec3 groupBase=base;
            float groupAlpha=0.;
            int groupMode=-2;
            int count=textureSize(operations,0).x;
            for(int i=0;i<count;++i) {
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
            float weight=texelFetch(weightMap,texel,0).r;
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
            info.push_constant('VEC2','fullSize')
            info.push_constant('INT','rawBaseline')
            ocio_code,ocio_textures=raw_preview.shader_source(info,colorspace)
            start=fragment.index('        void main(){')
            code=fragment[:start].replace('vec3 replay(vec3 base,vec4 edited,ivec2 pixel,vec3 correction) {',
                'float rawMask(ivec2 pixel,int i);\n        vec3 replay(vec3 base,vec4 edited,ivec2 pixel,vec3 correction) {')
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
                float w=texelFetch(weightMap,texel,0).r;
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
        info.fragment_source(fragment)
    shader=gpu.shader.create_from_info(info)
    quad=batch_for_shader(shader,"TRIS",{"pos":((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
    if colorspace is not None:
        return shader,quad,raw_preview.gpu_resources(ocio_textures)
    return shader,quad


def _texture(data,fmt='RGBA32F'):
    data=np.ascontiguousarray(data,np.float32)
    return gpu.types.GPUTexture((data.shape[1],data.shape[0]),format=fmt,
                                data=gpu.types.Buffer('FLOAT',data.size,data.ravel()))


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
    if not settings.items or settings.index>=len(settings.items):
        return None
    item=settings.items[settings.index]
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
    viewer=ops.viewer_image()
    if viewer is None or not viewer.has_data:
        return False
    pixels=_viewer_pixels(scene,viewer)
    x,y=state['offset']
    w,h=state['output'].width,state['output'].height
    state['base_tex']=_texture(pixels[y:y+h,x:x+w])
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
        state['raw_old']=state['raw_values']
        state['curve_old']=state['curve_values']
        state['bloom_old']=state['bloom']
        state['raw_old_tex']=state.get('raw_current_tex',state['raw_old_tex'])
        state['curve_old_tex']=state.get('curve_current_tex',state['curve_old_tex'])
        state['operations_tex']=state.get('operations_now_tex',state['operations_tex'])
        state['raw_masks_tex']=state.get('raw_masks_now_tex',state['raw_masks_tex'])
    state.update(adjustment=adjustment,current=state['origin'])
    return True


def warmup(context,ui,cache,*,global_only=False):
    global _reuse
    scene=context.scene
    if ops.raw_preview_source is None:
        if _ready or _reuse is not None or _viewer_cache is not None:
            clear_cache()
        return
    if grade.busy() or ops.rendering() or ui.press or getattr(ui,'drag_preview',None) or ui.wipe is not None or ui.clip:
        return
    if context.space_data.image!=ops.viewer_image():
        return
    from . import raw_preview
    colorspace=raw_preview.key(scene)
    if colorspace is None:
        return
    _prune_ready(scene)
    program=('drag_raw',False,colorspace)
    if program not in cache and ('warmup_failed',program) not in cache:
        try:
            cache[program]=_shader(False,False,colorspace)
        except (RuntimeError,ValueError,MemoryError) as exc:
            cache[('warmup_failed',program)]=True
            print('CryptoFiner raw shader warmup unavailable:',exc)
    if scene.crypto_color.glare:
        from . import bloom_preview
        for kind in ('highlights','down','up'):
            bloom_preview._program(cache,kind)
    # Keep every tab's default edit ready before navigation. Hovering a
    # different kind of control cannot evict another tab's prepared state.
    global_target=(('picture',),None,'warm',False,())
    targets=[global_target]
    if not global_only:
        settings=scene.crypto_color
        targets.extend((_warm_target(settings,ui),_object_warm_target(settings),_layer_warm_target(settings),
                        _global_layer_warm_target(settings)))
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
    _warm_attempt[slot]=key
    _ready.pop(slot,None)
    state=None
    if _reuse is not None:
        signature,previous=_reuse
        if previous.get('edit_key')==key[0]:
            _reuse=None
            if signature==_signature(scene) and _rebase(scene,previous,g,adjustment):
                state=previous
    if state is None:
        dummy=SimpleNamespace(edit=path,wipe=None,clip=False,drag_preview=None)
        begin(context,dummy,g,path,adjustment=adjustment,all_objects=all_objects,targets=targets,use_ready=False)
        state=dummy.drag_preview
    if state is not None:
        state['current']=state['origin']
        viewport=gpu.state.viewport_get()
        try:
            _render(state,cache,warm=True)
        finally:
            gpu.state.viewport_set(*viewport)
            gpu.state.blend_set('ALPHA')
        state['current']=None
        _ready[slot]=(key,state)
    return True


def _upload(state,cache):
    h,w=state['weight'].shape
    for key,fmt in (("base","RGBA32F"),("weight","R32F"),("under","RGBA32F"),("operations","RGBA32F")):
        state[key+'_tex']=_texture(state.pop(key),fmt)
    samples=state.pop('stationary')
    aw,ah=state.pop('atlas_size')
    data=np.zeros((ah,aw,4),np.float32)
    for i,(sample,(x,y)) in enumerate(samples):
        if isinstance(sample,np.ndarray):
            sh,sw=sample.shape[:2]
            data[y:y+sh,x:x+sw]=sample
            samples[i]=(None,(x,y))
    atlas=gpu.types.GPUTexture((aw,ah),format='RGBA32F',
                               data=gpu.types.Buffer('FLOAT',data.size,data.ravel()))
    del data
    for i,(sample,position) in enumerate(samples):
        if sample is not None:
            uv_preview.sample_stationary(sample,cache,atlas,position)
            samples[i]=(None,position)
    state['stationary_tex']=atlas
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


def _render(state,cache,*,warm=False):
    global draws
    uv='uv' in state
    raw=state.get('raw_input',False)
    program=('drag_raw',uv,state['colorspace']) if raw else 'drag_uv' if uv else 'drag_roi'
    if 'drag_display' not in cache:
        cache['drag_display']=_shader(True)
    if program not in cache:
        cache[program]=_shader(False,uv,state['colorspace'] if raw else None)
    if 'output' not in state:
        _upload(state,cache)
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
                    state['curve_current_tex']=_texture(state['curve_values'])
                    state['operations_now_tex']=_texture(state['metadata'])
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
    sh.uniform_float("dark", (*theme.transparent_checker_primary, theme.transparent_checker_size))
    sh.uniform_float("light", (*theme.transparent_checker_secondary, 1.))
    gpu.state.blend_set("ALPHA")
    quad.draw(sh)
