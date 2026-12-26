"""Pointwise scene-light grading for the existing full-resolution preview.

The color transforms come directly from Blender's OpenColorIO configuration.
The compositor continues to own the final image and all spatial render effects.
"""
from functools import lru_cache
import re

import bpy
import gpu
import numpy as np
import PyOpenColorIO as ocio

from . import grade


@lru_cache(maxsize=8)
def processors(space, display, view, look, log):
    config = ocio.GetCurrentConfig()
    transform = ocio.DisplayViewTransform(src=space, display=display, view=view)
    pipeline = ocio.LegacyViewingPipeline()
    pipeline.setDisplayViewTransform(transform)
    pipeline.setLooksOverrideEnabled(True)
    pipeline.setLooksOverride('' if look == 'None' else look)
    view_proc = pipeline.getProcessor(config)
    # The inverse must use the same display and look as the forward processor.
    inverse = view_proc.createGroupTransform()
    inverse.setDirection(ocio.TRANSFORM_DIR_INVERSE)
    inv_proc = config.getProcessor(inverse)
    log_proc = config.getProcessor(space,log)
    linear_proc = config.getProcessor(log,space)
    matrix = np.eye(3,dtype=np.float32)
    config.getProcessor(space,'Linear CIE-XYZ D65').getDefaultCPUProcessor().applyRGB(matrix)
    return view_proc,inv_proc,log_proc,linear_proc,matrix.T


def key(scene):
    s=scene.crypto_color
    tree=grade.tree_of(scene)
    view=tree.nodes.get(grade.PREFIX+'View') if tree else None
    if view is None:
        return None
    return (bpy.data.colorspace.working_space,view.display_settings.display_device,s.grade_view,
            s.grade_look or 'None',grade._log_space(s)[0])


def _description(processor,name):
    desc=ocio.GpuShaderDesc.CreateShaderDesc()
    desc.setLanguage(ocio.GPU_LANGUAGE_GLSL_4_0)
    desc.setFunctionName(name)
    desc.setResourcePrefix(name+'_')
    desc.setAllowTexture1D(False)
    processor.getDefaultGPUProcessor().extractGpuShaderInfo(desc)
    return desc


def _metal_aces_tables(code, tables):
    """Pack OCIO's nearest-filtered ACES 2 tables and its hue constants.

    Metal lowers the dynamically indexed GLSL constant array to expensive
    per-fragment work. Keep OCIO's search and interpolation intact. Only
    rewrite the known table layout, leaving other OCIO versions untouched.
    """
    reach = "cfView_reach_m_table_0Sampler"
    cusp = "cfView_gamut_cusp_table_0Sampler"
    hues = "cfView_gamut_cusp_table_0_hues_array"
    if set(tables) != {reach, cusp}:
        return None
    a, b = tables[reach], tables[cusp]
    if (a.width != b.width or a.height != 1 or b.height != 1
            or a.interpolation != ocio.INTERP_NEAREST or b.interpolation != ocio.INTERP_NEAREST
            or a.channel != ocio.GpuShaderDesc.TextureType.TEXTURE_RED_CHANNEL
            or b.channel != ocio.GpuShaderDesc.TextureType.TEXTURE_RGB_CHANNEL):
        return None
    n = a.width
    decl = re.search(rf"const float {hues}\[{n}\] = float\[{n}\]\(([^;]+)\);", code)
    if not decl:
        return None
    try:
        angles = np.array(decl[1].split(","), dtype=np.float32)
    except ValueError:
        return None
    if angles.size != n or not np.isfinite(angles).all():
        return None
    code = code[:decl.start()] + code[decl.end():]
    code = re.sub(rf"{hues}\[([^\]]+)\]", r"texelFetch(cfAcesTables,ivec2(\1,1),0).r", code)
    for name, channel, component, x, y in (
        (reach, "r", "a", "i_lo", "0.0"), (reach, "r", "a", "i_hi", "0.5"),
        (cusp, "rgb", "rgb", "i_hi - 1", "0.5"), (cusp, "rgb", "rgb", "i_hi", "0.5"),
    ):
        old = f"texture({name}, vec2(({x} + 0.5) / {n}, {y})).{channel}"
        if old not in code:
            return None
        code = code.replace(old, f"texelFetch(cfAcesTables,ivec2(int({x}),0),0).{component}")
    if any(key in code for key in (reach, cusp, hues)):
        return None
    rgba = np.zeros((2, n, 4), np.float32)
    rgba[0, :, :3] = np.asarray(b.getValues(), np.float32).reshape(n, 3)
    rgba[0, :, 3] = a.getValues()
    rgba[1, :, 0] = angles
    return code, ("cfAcesTables", (n, 2), rgba, "RGBA32F", ocio.INTERP_NEAREST)


def shader_source(info, colorspace):
    proc=processors(*colorspace)
    descriptions=[_description(proc[i],name) for i,name in ((0,'cfView'),(2,'cfLog'),(3,'cfLinear'))]
    textures=[]
    chunks=[]
    slot=14
    for desc in descriptions:
        code=re.sub(r'^\s*uniform\s+sampler\w+\s+\w+\s*;\s*$', '', desc.getShaderText(),flags=re.M)
        if gpu.platform.backend_type_get() == "METAL" and "cfView_gamut_cusp_table_" in code:
            packed = _metal_aces_tables(code, {t.samplerName:t for t in desc.getTextures()})
            if packed is not None and not list(desc.get3DTextures()):
                code, table = packed
                info.sampler(slot, 'FLOAT_2D', table[0])
                slot += 1
                chunks.append(code)
                textures.append(table)
                continue
        chunks.append(code)
        for tex in desc.getTextures():
            info.sampler(slot,'FLOAT_2D',tex.samplerName); slot+=1
            channels=1 if tex.channel==ocio.GpuShaderDesc.TextureType.TEXTURE_RED_CHANNEL else 3
            values=np.asarray(tex.getValues(),np.float32).reshape(tex.height,tex.width,channels)
            if channels==3:
                rgba=np.ones((tex.height,tex.width,4),np.float32); rgba[...,:3]=values; values=rgba
            textures.append((tex.samplerName,(tex.width,tex.height),values,'R32F' if channels==1 else 'RGBA32F',tex.interpolation))
        for tex in desc.get3DTextures():
            info.sampler(slot,'FLOAT_3D',tex.samplerName);slot+=1
            edge=tex.edgeLen
            values=np.ones((edge,edge,edge,4),np.float32)
            values[...,:3]=np.asarray(tex.getValues(),np.float32).reshape(edge,edge,edge,3)
            textures.append((tex.samplerName,(edge,edge,edge),values,'RGBA32F',tex.interpolation))
    return '\n'.join(chunks),textures


def gpu_resources(textures):
    result={}
    for name,size,data,fmt,interpolation in textures:
        tex=gpu.types.GPUTexture(size,format=fmt,data=gpu.types.Buffer('FLOAT',data.size,data.ravel()))
        tex.filter_mode(interpolation!=ocio.INTERP_NEAREST)
        result[name]=tex
    return result


def _hsv(color,hue,sat):
    from colorsys import rgb_to_hsv,hsv_to_rgb
    h,s,v=rgb_to_hsv(*color)
    return tuple(max(0.,c) for c in hsv_to_rgb((h+hue)%1.,s*sat,v))


@lru_cache(maxsize=256)
def _white_balance(temperature,tint,colorspace):
    if not temperature and not tint:
        return np.eye(3,dtype=np.float32)
    # The RNA whitepoint getter uses Blender's own temperature/tint model.
    tree=bpy.data.node_groups.new('CF temporary whitepoint','CompositorNodeTree')
    try:
        node=tree.nodes.new('CompositorNodeColorBalance')
        node.inputs['Type'].default_value='White Point'
        temps=[s for s in node.inputs if s.name=='Temperature']
        tints=[s for s in node.inputs if s.name=='Tint']
        temps[0].default_value=6500.+temperature*30.
        tints[0].default_value=10.-tint*.5
        converter=processors(*colorspace)[4]
        src=converter@np.asarray(node.input_whitepoint)
        dst=converter@np.asarray(node.output_whitepoint)
    finally:
        bpy.data.node_groups.remove(tree)
    bradford=np.array(((.8951,.2664,-.1614),(-.7502,1.7135,.0367),(.0389,-.0685,1.0296)),np.float64)
    adapt=np.linalg.inv(bradford)@np.diag((bradford@dst)/(bradford@src))@bradford
    return (np.linalg.inv(converter)@adapt@converter).astype(np.float32)


def _raw_gain(item,settings,colorspace):
    if item.mix_mode!='RAW':
        return (1.,1.,1.)
    tint=grade._material_tint(item)
    amount=(tint.opacity*item.stack_opacity/100 if tint.enabled else 0.) if tint else (0. if item.fill_type=='GRADIENT' else item.fill)
    typical=np.asarray(item.typical,np.float32)*2.**settings.scene_exposure
    if not (amount or item.hue or item.saturation!=1) or typical.max()<=0:
        return (1.,1.,1.)
    view,inv,*_=processors(*colorspace)
    shown=np.asarray(view.getDefaultCPUProcessor().applyRGB(typical.tolist()),np.float32)
    target=shown+(np.asarray(tint.color_a if tint else item.color)-shown)*amount/100
    target=_hsv(target,item.hue,item.saturation)
    light=np.asarray(inv.getDefaultCPUProcessor().applyRGB(list(target)),np.float32)
    peak=max(float(light.max()),1e-8)
    light*=min(1.,grade.RAW_LIMIT/peak)
    return np.divide(light,typical,out=np.zeros(3,np.float32),where=typical!=0)


def parameters(scene,state):
    s=scene.crypto_color
    colorspace=state['colorspace']
    _,log_scale,log_shift=grade._log_space(s)
    p=np.zeros((10,len(state['raw_masks'])+1,4),np.float32)
    active=grade._tones_in_use(s,curve_override=state.get('curve_override'),index=state.get('curve_index'))
    p[0,0]=(2.**(s.scene_exposure+s.g_exposure),s.g_hue,s.g_saturation,float(active))
    p[1,0]=(s.g_highlights,s.g_shadows,s.g_whites,s.g_blacks)
    p[2:5,0,:3]=_white_balance(s.g_temperature,s.g_tint,colorspace)
    level_scale=1./max((s.level_white-s.level_black)/100.,.01)
    p[5,0]=(s.g_brightness,2.**(s.g_contrast/50.),level_scale,-s.level_black/100.*level_scale)
    p[6,0]=(s.g_gamma,s.g_offset*grade.LIFT,s.level_middle,s.grain/100.)
    p[7,0]=(s.vignette/100.,s.vignette_size/100.,100./s.vignette_soft,0.)
    rows=state['curve_rows']
    p[8,0]=(log_scale,log_shift,0.,float(None in rows))
    bloom=bloom_values(s)
    if bloom is not None:
        threshold,size,strength,saturation,tint=bloom
        dimension=(min(state['size'])+1)//2
        count=max(1,int(np.log2(max(1.,dimension*size))))
        p[7,0,3]=saturation
        p[9,0]=(*[c*strength/count for c in tint],strength)
    # Dense, ordered list of non-neutral masks. Keep it independent of the
    # spatial index so adjusting a level never invalidates the tile atlas.
    level_count=0
    items={item.name:item for item in s.items}
    for i,(name,rect,extent) in enumerate(state['raw_masks'],1):
        item=items.get(name)
        if item is None or not item.enabled:
            p[0,i]=(1.,1.,0.,0.);p[1,i,:3]=1.;p[2:5,i,:3]=np.eye(3);continue
        p[0,i]=(2.**item.exposure,2.**(item.contrast/50.),item.highlights,item.shadows)
        p[1,i,:3]=_raw_gain(item,s,colorspace)
        p[2:5,i,:3]=_white_balance(item.temperature,item.tint,colorspace)
        row=rows.get(name,0)
        if row or item.level_black or item.level_white!=100 or item.level_middle!=1:
            black,white=item.level_black/100.,item.level_white/100.
            scale=1./max(white-black,.01)
            p[5,i]=(scale,-black*scale,1./item.level_middle,row)
            level_count+=1
            p[6,level_count,0]=i
        p[8,i]=rect
        p[9,i,:2]=extent
    p[8,0,2]=level_count
    return p


def bloom_values(settings):
    if not settings.glare:
        return None
    return (settings.glare_threshold,settings.glare_size/100.,settings.glare_strength/100.,
            settings.glare_saturation/100.,tuple(grade._linear(c) for c in settings.glare_tint))


_CURVE_SAMPLES=np.linspace(-2.,3.,2048,dtype=np.float32).tolist()
_IDENTITY_CURVE=np.ones((len(_CURVE_SAMPLES),4),np.float32)
_IDENTITY_CURVE[:,:3]=np.asarray(_CURVE_SAMPLES,np.float32)[:,None]


def _curve_row(node,private=False):
    mapping=node.mapping
    evaluate=mapping.evaluate
    master=mapping.curves[3]
    mapped=[evaluate(master,x) for x in _CURVE_SAMPLES]
    data=np.ones((len(mapped),4),np.float32)
    # A private node starts each channel with identical settings. Share
    # evaluations only for exactly equal coordinates and handle types.
    channels={}
    for k in range(3):
        curve=mapping.curves[k]
        key=tuple((tuple(p.location),p.handle_type) for p in curve.points) if private else k
        if key not in channels:
            channels[key]=[evaluate(curve,x) for x in mapped]
        data[:,k]=channels[key]
    return data


def curve_table(scene,state):
    """Reserve row zero for Global. Store only non-neutral object curves."""
    override=state.get('curve_override')
    if override is None:
        rows={}
        node=grade.curve_node(scene)
        if node is not None and not grade.curve_is_flat(node):
            rows[None]=0
            data=[_curve_row(node)]
        else:
            data=[_IDENTITY_CURVE]
        visible={name for name,_,_ in state['raw_masks']}
        for index,item in enumerate(scene.crypto_color.items):
            if not item.enabled or not item.curves or item.name not in visible:continue
            node=grade.curve_node(scene,index)
            if node is None or grade.curve_is_flat(node):continue
            rows[item.name]=len(data)
            data.append(_curve_row(node))
        state['curve_rows']=rows
        return np.stack(data)
    # Never edit the scene's compositor or a sibling's baseline. Re-evaluate
    # only the moving row, even when the replay is borrowed from Global.
    target=state.get('curve_target')
    rows=state['curve_rows'].copy()
    data=state['curve_values']
    tree=None
    try:
        tree=bpy.data.node_groups.new('CF temporary curve','CompositorNodeTree')
        node=tree.nodes.new('CompositorNodeCurveRGB')
        grade.put_curve(node,override)
        state['curve_draw']=[[node.mapping.evaluate(curve,i/64.) for i in range(65)] for curve in node.mapping.curves]
        if grade.curve_is_flat(node):
            row=rows.pop(target,None)
            if row:
                data=np.delete(data,row,axis=0)
                rows={name:i-int(i>row) for name,i in rows.items()}
            elif row==0:
                data=data.copy()
                data[0]=_IDENTITY_CURVE
        else:
            row=rows.setdefault(target,0 if target is None else len(data))
            values=_curve_row(node,private=True)
            if row==len(data):
                data=np.concatenate((data,values[None]))
            else:
                data=data.copy()
                data[row]=values
        state['curve_rows']=rows
        return data
    finally:
        if tree is not None:
            # This private group is normally unlinked. Full ID deletion also
            # posts window-wide redraws for every position of the moving point.
            bpy.data.node_groups.remove(tree, do_unlink=tree.users != 0)


MASK_SOURCE = """
vec4 rawParam(int index,int row){return texelFetch(rawParameters,ivec2(index,row),0);}
float rawMask(ivec2 pixel,int i){
    ivec4 rect=ivec4(rawParam(i,8));
    ivec2 extent=ivec2(rawParam(i,9).xy);
    ivec2 local=pixel-rect.zw;
    if(any(lessThan(local,ivec2(0)))||any(greaterThanEqual(local,extent)))return 0.;
    return texelFetch(rawMasks,rect.xy+local,0).r;
}
"""

SOURCE = """
vec3 balanceColor(vec3 c,int i){return vec3(dot(rawParam(i,2).rgb,c),dot(rawParam(i,3).rgb,c),dot(rawParam(i,4).rgb,c));}
float toneShift(vec3 c,vec4 tone,float middle){
    float l=pow(clamp(dot(c,LUMA),0.,1.),1.4),d=1.-l;
    return .0025*(l*l*tone.x+d*d*tone.y+l*l*l*l*tone.z+d*d*d*d*tone.w+4.*l*d*middle);
}
vec3 gammaCorrection(vec3 c,float gamma){return mix(c,pow(max(c,vec3(0.)),vec3(gamma)),greaterThan(c,vec3(0.)));}
float curveValue(float c,int channel,int row){
    float p=(c+2.)/5.*2047.;
    int i=clamp(int(floor(p)),0,2046);
    float a=texelFetch(rawCurve,ivec2(i,row),0)[channel];
    float b=texelFetch(rawCurve,ivec2(i+1,row),0)[channel];
    return mix(a,b,p-float(i));
}
vec3 applyCurve(vec3 c,int row){
    return vec3(curveValue(c.r,0,row),curveValue(c.g,1,row),curveValue(c.b,2,row));
}
vec3 objectLevels(vec3 c,ivec2 pixel,int count){
    for(int j=1;j<=count;++j){
        int i=int(rawParam(j,6).x);
        float m=rawMask(pixel,i);
        if(m==0.)continue;
        vec4 levels=rawParam(i,5);
        vec3 changed=c*levels.x+levels.y;
        if(levels.z!=1.)changed=gammaCorrection(changed,levels.z);
        if(levels.w!=0.)changed=applyCurve(changed,int(levels.w));
        c=mix(c,changed,m);
    }
    return c;
}
vec3 rawGrade(vec3 c,ivec2 pixel,vec2 coord){
    vec4 root=rawParam(0,0);
    c=balanceColor(c,0)*root.x;
    int count=textureSize(rawParameters,0).x;
    // Keep the first two contributions across the global tone transform.
    // At crowded edges repeat the ordered scan so no coverage is dropped.
    int hits=0;
    ivec2 slots=ivec2(0);
    vec2 weights=vec2(0.);
#ifdef CF_INDEXED
    ivec4 ranges=cfRanges(pixel);
    count=ranges.w+1;
    for(int k=0;k<ranges.w;++k){
        int i=ranges.z<0 ? k+1 : cfEntry(ranges.z,k);
#elif defined(CF_TILE_SCAN)
    ivec2 maskRange=cfTileRange(pixel,true,count-1);
    for(int j=0;j<maskRange.y;++j){
        int i=cfTileEntry(maskRange.x,j,1);
#else
    for(int i=1;i<count;++i){
#endif
        float m=rawMask(pixel,i);
        if(m==0.)continue;
        if(hits<2){ slots[hits]=i; weights[hits]=m; }
        ++hits;
        c*=mix(1.,rawParam(i,0).x,m);
        c*=mix(vec3(1.),rawParam(i,1).rgb,m);
        c=mix(c,balanceColor(c,i),m);
    }
    if(root.y!=0.||root.z!=1.)c=hsvAdjust(c,root.y,root.z);
    vec4 vignette=rawParam(0,7);
    if(vignette.x!=0.){
        float t=clamp((length(coord-.5)*2.-vignette.y)*vignette.z,0.,1.);
        c*=1.+vignette.x*t*t*(3.-2.*t);
    }
    if(root.w!=0.){
        vec4 logParams=rawParam(0,8);
        c=cfLog(vec4(c,1.)).rgb*logParams.x+logParams.y;
        vec4 a=rawParam(0,5),b=rawParam(0,6);
        c+=toneShift(c,rawParam(0,1),a.x);
        if(logParams.z!=0.)c=objectLevels(c,pixel,int(logParams.z));
        c=c*a.z+a.w;
        c=gammaCorrection(c,1./b.z);
        if(logParams.w!=0.)c=applyCurve(c,0);
        c=c*a.y+.606060606*(1.-a.y);
        c=gammaCorrection(c,1./b.x);
        c=c*(1.-b.y)+b.y;
#ifdef CF_TILE_SCAN
        int lengthToScan=hits>2 ? maskRange.y : hits;
#else
        int lengthToScan=hits>2 ? count-1 : hits;
#endif
        for(int j=0;j<lengthToScan;++j){
#ifdef CF_TILE_SCAN
            int i=hits>2 ? cfTileEntry(maskRange.x,j,1) : slots[j];
#else
            int i=hits>2 ? j+1 : slots[j];
#ifdef CF_INDEXED
            if(hits>2 && ranges.z>=0) i=cfEntry(ranges.z,j);
#endif
#endif
            float m=hits>2 ? rawMask(pixel,i) : weights[j];
            if(m==0.)continue;
            vec4 p=rawParam(i,0);
            c+=m*toneShift(c,vec4(p.zw,0.,0.),0.);
            c=mix(c,c*p.y+.606060606*(1.-p.y),m);
        }
        c=cfLinear(vec4((c-logParams.y)/logParams.x,1.)).rgb;
    }
    return cfView(vec4(c,1.)).rgb;
}
"""
