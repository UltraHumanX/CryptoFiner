"""Cached fragment passes for the native Bloom kernel used by CryptoFiner."""
import math
import gpu
from gpu_extras.batch import batch_for_shader


COMMON='''
vec3 tap(vec2 p,vec2 offset){return texture(image,p+offset/vec2(textureSize(image,0))).rgb;}
float peak(vec3 c){return max(c.r,max(c.g,c.b));}
vec3 karis(vec3 a,vec3 b,vec3 c,vec3 d){
    vec4 w=1./(vec4(peak(a),peak(b),peak(c),peak(d))+1.);
    return (a*w.x+b*w.y+c*w.z+d*w.w)/dot(w,vec4(1.));
}
'''
FRAGMENTS={
'highlights':'''void main(){
    vec3 inputColor=texture(image,gl_FragCoord.xy*2./vec2(textureSize(image,0))).rgb;
    float v=max(0.,peak(inputColor)),k=min(threshold,.1);
    float delta=max(0.,v-threshold);
    if(k>0.){float a=max(k-abs(v-threshold),0.);delta+=a*a/(4.*k);}
    frag=vec4(v>0. ? max(inputColor,vec3(0.))*delta/v : vec3(0.),1.);
}''',
'down':'''void main(){
    vec2 p=gl_FragCoord.xy/outputSize;
    vec3 a=tap(p,vec2(0.));
    vec3 n=tap(p,vec2(0.,2.)),s=tap(p,vec2(0.,-2.)),e=tap(p,vec2(2.,0.)),w=tap(p,vec2(-2.,0.));
    vec3 nw=tap(p,vec2(-2.,2.)),ne=tap(p,vec2(2.,2.)),sw=tap(p,vec2(-2.,-2.)),se=tap(p,vec2(2.,-2.));
    vec3 b=tap(p,vec2(-1.,1.)),c=tap(p,vec2(1.,1.)),d=tap(p,vec2(-1.,-1.)),f=tap(p,vec2(1.,-1.));
    vec3 value=first!=0 ? .5*karis(b,c,d,f)+.125*(karis(nw,n,a,w)+karis(n,ne,e,a)+karis(a,e,se,s)+karis(w,a,s,sw))
        : (4.*(a+b+c+d+f)+2.*(n+s+e+w)+nw+ne+sw+se)/32.;
    frag=vec4(value,1.);
}''',
'up':'''void main(){
    vec2 p=gl_FragCoord.xy/outputSize;
    vec2 o=1./outputSize;
    vec3 c=vec3(0.);
    for(int y=-1;y<=1;++y)for(int x=-1;x<=1;++x){
        float weight=float((2-abs(x))*(2-abs(y)))/16.;
        c+=weight*texture(image,p+vec2(x,y)*o).rgb;
    }
    frag=vec4(texelFetch(fine,ivec2(gl_FragCoord.xy),0).rgb+c,1.);
}'''}


def _program(cache,kind):
    key=('bloom',kind)
    if key not in cache:
        info=gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0,'VEC2','pos')
        info.fragment_out(0,'VEC4','frag')
        info.sampler(0,'FLOAT_2D','image')
        if kind!='highlights':info.push_constant('VEC2','outputSize')
        if kind=='highlights':info.push_constant('FLOAT','threshold')
        if kind=='down':info.push_constant('INT','first')
        if kind=='up':info.sampler(1,'FLOAT_2D','fine')
        info.vertex_source('void main(){gl_Position=vec4(pos*2.-1.,0.,1.);}')
        info.fragment_source(COMMON+FRAGMENTS[kind])
        shader=gpu.shader.create_from_info(info)
        quad=batch_for_shader(shader,'TRIS',{'pos':((0,0),(1,0),(1,1),(0,0),(1,1),(0,1))})
        cache[key]=shader,quad
    return cache[key]


def _pass(state,cache,kind,source,size,half,*,threshold=0.,first=False,fine=None):
    shader,quad=_program(cache,kind)
    pool=state.setdefault('bloom_pool',{})
    key=(kind,size,half)
    if key not in pool:
        out=gpu.types.GPUTexture(size,format='RGBA16F' if half else 'RGBA32F')
        pool[key]=(out,gpu.types.GPUFrameBuffer(color_slots=(out,)))
    out,fb=pool[key]
    source.filter_mode(True)
    source.extend_mode('EXTEND')
    with fb.bind():
        gpu.state.viewport_set(0,0,*size)
        gpu.state.blend_set('NONE')
        shader.bind()
        shader.uniform_sampler('image',source)
        if kind=='highlights':shader.uniform_float('threshold',threshold)
        else:shader.uniform_float('outputSize',size)
        if kind=='down':shader.uniform_int('first',int(first))
        if kind=='up':shader.uniform_sampler('fine',fine)
        quad.draw(shader)
    return out


def render(state,cache,threshold,size):
    source=state['under_tex']
    dimensions=((source.width+1)//2,(source.height+1)//2)
    count=max(1,int(math.log2(max(1.,min(dimensions)*size))))
    revision=(threshold,count)
    if state.get('bloom_revision')==revision:
        return state['bloom_texture'],state['bloom_normalization']
    half=state['half_coords']
    if state.get('bloom_threshold')!=threshold:
        state['bloom_levels']=[_pass(state,cache,'highlights',source,dimensions,half,threshold=threshold)]
        state['bloom_threshold']=threshold
    levels=state['bloom_levels']
    while len(levels)<count:
        previous=levels[-1]
        dimensions=(max(1,previous.width//2),max(1,previous.height//2))
        levels.append(_pass(state,cache,'down',previous,dimensions,half,first=len(levels)==1))
    result=levels[count-1]
    for fine in reversed(levels[:count-1]):
        result=_pass(state,cache,'up',result,(fine.width,fine.height),half,fine=fine)
    result.filter_mode(True)
    result.extend_mode('EXTEND')
    state['bloom_revision']=revision
    state['bloom_texture']=result
    state['bloom_normalization']=count
    return result,count
