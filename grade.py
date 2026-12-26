"""Colour grading inside Blender, the Raw way.

The scene's view is Raw and the real view transform is a compositor node. The
corrections come before it, on the render's full range of light, so what the view
rolls off it rolls off after the grade: nothing is clipped first and pushed after.
Only what Photoshop does on the screen's values comes after it. All of it runs on
straight colour and the render's alpha goes back unchanged at the end, so
see-through glass stays see-through and soft edges stay clean. The chain:

render > glow > straight > white balance, exposure > masks' exposure and Raw colour >
hue/saturation > vignette >
log: lights and shadows, brightness, masks' levels and curves, levels, curve, contrast, gamma, offset, masks' lights >
view > picture's gradients > masks' Color and gradients > alpha

Tones work in log, as a colourist's tools do: a stop is the same step anywhere.
Colour works on light itself, before the log.

A mask has two colour modes. Raw multiplies the scene light by new/old surface
colour, as if the material had changed: light of another colour falling on it
stays. Color is Photoshop's blend mode after the view: it reaches colours the
view can't, like a saturated red, but keeps the render's lightness.

The Cryptomatte node can't live in a node group, so each mask has its own at
the top level. Our nodes all start with PREFIX and sit in one frame."""

from functools import lru_cache
import json
import math
import sys
import time

import bpy
from bpy.app.handlers import persistent

PREFIX = "CCB "
FRAME = PREFIX + "Frame"
SOURCE_KEY = "ccb_source"  # [node, output] that fed the Group Output before us
CREATED_KEY = "ccb_created"  # the node tree is ours, drop it when leaving
PRE_GROUP = "CF16 Mask Exposure"
RAW_GROUP = "CF16 Mask Raw"
POST_GROUP = "CF16 Mask Colour"
GRADIENT_GROUP = "CF16 %s %d"
TONES_GROUP = "CF16 Tones"
VIGNETTE_GROUP = "CF16 Vignette"
# The log of the tones, n: 0 is AgX's black (0.18 * 2^-10), 1 its white (0.18 * 2^6.5),
# a stop is 1/16.5. AgX takes "AgX Log", Blender's own space for grading: it compensates
# out-of-gamut colour on the way in and not back, but AgX does the same compensation
# first, so after the view the round trip changes nothing. The other views take
# ACEScct, which goes back exactly. (space, scale, shift): n = value * scale + shift.
LOG_AGX = ("AgX Log", 25.0 / 16.5, 0.0)
LOG_OTHER = ("ACEScct", 17.52 / 16.5, (12.47393 - 9.72) / 16.5)
GREY = 10.0 / 16.5  # 0.18 in n: what contrast turns around
TONE_RANGE = 0.25  # how far in n a lights and shadows slider moves at 100: about 4 stops
LIFT = 2.25  # Offset at 0.2 lifts black about as far as it did after the view
SEGMENTS = 16  # stretches of a gradient: the most points it can have, less one
MAX_STOPS = SEGMENTS - 1  # points between its ends
LUMA = (0.3, 0.59, 0.11)  # Photoshop's luminosity, see crypto.ps_luminosity
RAW_LIMIT = 3.0  # AgX shows #FAFAFC only at 11x the light: a mask that bright would burn out flat
EFFECT_NAME = "Crypto Color"
EFFECT_KEY = "ccb_effect"  # Blender 5.3+: the node tree is our own effect in the scene's stack
GROUP_KEY = "ccb_generated_group"
SLOT_KEY = "ccb_effect_slot"
GRAPH_REVISION = 16
# Blender 5.3 composites with a stack of effects, each a node tree fed by the one
# before it (the first by the render); 5.2 has one node tree per scene.
EFFECTS = "compositor_effects" in bpy.types.Scene.bl_rna.properties


def _effect(scene):
    return next((e for e in scene.compositor_effects
                 if e.node_group is not None and e.node_group.get(EFFECT_KEY)), None)


def preview_stack_supported(scene):
    """Only replay unmodified render pixels. A File Output side branch is safe."""
    if len(scene.compositor_effects) <= 1 or sys.platform != "darwin":
        return len(scene.compositor_effects) == 1
    effects = list(scene.compositor_effects)
    if effects[-1] != _effect(scene):
        return False
    for effect in effects[:-1]:
        tree = effect.node_group
        if not tree:
            return False
        outputs = [node for node in tree.nodes if node.type == 'GROUP_OUTPUT']
        if len(outputs) != 1:
            return False
        image = outputs[0].inputs.get("Image")
        if image is None or len(image.links) != 1:
            return False
        link = image.links[0]
        if (link.is_muted or not link.is_valid or link.from_node.type != 'GROUP_INPUT'
                or link.from_socket.name != "Image" or link.from_socket != link.from_node.outputs[0]
                or image != outputs[0].inputs[0]):
            return False
    return True


def tree_of(scene):
    """The node tree our nodes live in. Up to 5.2 that is the scene's own, shared with
    whatever else is composited there. From 5.3 it is an effect of ours after the
    user's effects, which we never touch."""
    if EFFECTS:
        effect = _effect(scene)
        return effect.node_group if effect else None
    return getattr(scene, "compositing_node_group", None)


def compositor_trees(scene):
    """Every node tree the scene composites with: File Output nodes may be in any of them."""
    if EFFECTS:
        return [e.node_group for e in scene.compositor_effects if e.node_group is not None]
    tree = getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
    return [tree] if tree is not None else []


def file_output_nodes(scene):
    return [node for tree in compositor_trees(scene) for node in tree.nodes
            if node.bl_idname == "CompositorNodeOutputFile"]


def is_on(scene):
    return scene.crypto_color.grade_initialized


def view_layer(scene, fallback):
    """The view layer the masks belong to: the one the compositor reads."""
    tree = tree_of(scene)
    if tree is None or not is_on(scene):
        return fallback
    render = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers"), None)
    return scene.view_layers.get(render.layer, fallback) if render else fallback


_writes = 0  # how many times the nodes really changed


def _put(socket, value):
    """Setting a socket makes Blender update the whole tree, even with the same
    value: with a dozen masks that alone took 80 ms per slider step."""
    global _writes
    now = socket.default_value
    if isinstance(value, tuple):
        if all(abs(a - b) < 1e-6 for a, b in zip(now, value)):
            return
    elif now == value or (isinstance(value, float) and abs(now - value) < 1e-6):
        return
    socket.default_value = value
    _writes += 1


def _mute(node, state):
    global _writes
    if node.mute != state:
        node.mute = state
        _writes += 1


def _refresh(nodes, settings):
    """Request a fresh evaluation without perturbing the saved correction.

    RNA writes tag the compositor even when the value is identical. A tiny
    exposure perturbation can cross FP16 boundaries in a long graph.
    """
    socket = nodes[PREFIX + "Exposure"].inputs["Exposure"]
    socket.default_value = settings.g_exposure


def _mix(tree, kind="MIX"):
    """(node, A, B, result) of a colour Mix; the compositor has only the shared node."""
    n = tree.nodes.new("ShaderNodeMix")
    n.data_type = "RGBA"
    if n.blend_type != kind:
        n.blend_type = kind
    return n, *_mix_sockets(n)


def _mix_sockets(n):
    a = next(s for s in n.inputs if s.name == "A" and s.type == "RGBA")
    b = next(s for s in n.inputs if s.name == "B" and s.type == "RGBA")
    return a, b, next(s for s in n.outputs if s.type == "RGBA")


def _math(tree, op, *values, clamp=False):
    n = tree.nodes.new("ShaderNodeMath")
    if n.operation != op:
        n.operation = op
    if n.use_clamp != clamp:
        n.use_clamp = clamp
    for sock, v in zip(n.inputs, values):
        if isinstance(v, (int, float)):
            sock.default_value = v
        else:
            tree.links.new(v, sock)
    return n.outputs[0]


def _luma(tree, color):
    """Photoshop's luminosity of a (r, g, b) triple of sockets."""
    r, g, b = color
    return _math(tree, "MULTIPLY_ADD", b, LUMA[2],
                 _math(tree, "MULTIPLY_ADD", g, LUMA[1], _math(tree, "MULTIPLY", r, LUMA[0])))


def _group(name, sockets, *, outputs=(("Image", "Color"),)):
    tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
    tree[GROUP_KEY] = tree.name
    for label, kind in sockets:
        tree.interface.new_socket(label, in_out="INPUT", socket_type="NodeSocket" + kind)
    for label, kind in outputs:
        tree.interface.new_socket(label, in_out="OUTPUT", socket_type="NodeSocket" + kind)
    return tree, tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")


def _pre_group():
    """Exposure of one mask, in scene light: its highlights roll off in the view."""
    tree = bpy.data.node_groups.get(PRE_GROUP)
    if tree:
        return tree
    tree, gin, gout = _group(PRE_GROUP, (("Image", "Color"), ("Factor", "Float"), ("Exposure", "Float")))
    ex = tree.nodes.new("CompositorNodeExposure")
    tree.links.new(gin.outputs["Image"], ex.inputs["Image"])
    tree.links.new(gin.outputs["Exposure"], ex.inputs["Exposure"])
    mix, a, b, out = _mix(tree)
    tree.links.new(gin.outputs["Factor"], mix.inputs[0])
    tree.links.new(gin.outputs["Image"], a)
    tree.links.new(ex.outputs[0], b)
    tree.links.new(out, gout.inputs[0])
    return tree


def _raw_group():
    """Recolour one mask in scene light: the picture is multiplied by new colour
    over old, so what the light does on the surface stays.

    All of it but the last Mix runs on constants. The old colour goes through
    the view to meet the hex, hue and saturation there, then the view inverted
    gives the new colour in scene light. Out-of-reach hexes come back with
    negative channels, which is what lets the view get closest to them."""
    tree = bpy.data.node_groups.get(RAW_GROUP)
    if tree:
        return tree
    tree, gin, gout = _group(RAW_GROUP, (("Image", "Color"), ("Factor", "Float"), ("Typical", "Color"),
                                         ("Brand", "Color"), ("Amount", "Float"), ("Hue", "Float"),
                                         ("Saturation", "Float")))
    shown = tree.nodes.new("CompositorNodeConvertToDisplay")
    tree.links.new(gin.outputs["Typical"], shown.inputs[0])
    target, a, b, out = _mix(tree)
    tree.links.new(gin.outputs["Amount"], target.inputs[0])
    tree.links.new(shown.outputs[0], a)
    tree.links.new(gin.outputs["Brand"], b)
    hs = tree.nodes.new("CompositorNodeHueSat")
    tree.links.new(out, hs.inputs["Image"])
    tree.links.new(gin.outputs["Hue"], hs.inputs["Hue"])
    tree.links.new(gin.outputs["Saturation"], hs.inputs["Saturation"])
    light = tree.nodes.new("CompositorNodeConvertToDisplay")
    light.inputs["Invert"].default_value = True
    tree.links.new(hs.outputs[0], light.inputs[0])

    channels = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(light.outputs[0], channels.inputs[0])
    peak = _math(tree, "MAXIMUM", _math(tree, "MAXIMUM", channels.outputs[0], channels.outputs[1]), channels.outputs[2])
    limit = _math(tree, "DIVIDE", RAW_LIMIT, peak, clamp=True)
    scaled = tree.nodes.new("ShaderNodeVectorMath")
    scaled.operation = "SCALE"
    tree.links.new(light.outputs[0], scaled.inputs[0])
    tree.links.new(limit, scaled.inputs["Scale"])
    gain = tree.nodes.new("ShaderNodeVectorMath")
    gain.operation = "DIVIDE"
    tree.links.new(scaled.outputs[0], gain.inputs[0])
    tree.links.new(gin.outputs["Typical"], gain.inputs[1])

    mix, a, b, out = _mix(tree, "MULTIPLY")
    tree.links.new(gin.outputs["Factor"], mix.inputs[0])
    tree.links.new(gin.outputs["Image"], a)
    tree.links.new(gain.outputs[0], b)
    tree.links.new(out, gout.inputs[0])
    return tree


def _post_group():
    """Hue, saturation and brand colour of one mask, on display values.

    The colour is Photoshop's Color blend mode: the hue and saturation of the
    hex at the lightness of the picture (SetLum and ClipColor of the PDF blend
    spec). Blender's own Color mix is HSV based and gives another result.
    Keep brings back how far a pixel strays from the mask's usual colour, which
    is what light of another colour leaves on it."""
    tree = bpy.data.node_groups.get(POST_GROUP)
    if tree:
        return tree
    tree, gin, gout = _group(POST_GROUP, (("Image", "Color"), ("Factor", "Float"), ("Hue", "Float"),
                                          ("Saturation", "Float"), ("Brand", "Color"), ("Amount", "Float"),
                                          ("Keep", "Float"), ("Neutral", "Color")))
    hs = tree.nodes.new("CompositorNodeHueSat")
    tree.links.new(gin.outputs["Image"], hs.inputs["Image"])
    tree.links.new(gin.outputs["Hue"], hs.inputs["Hue"])
    tree.links.new(gin.outputs["Saturation"], hs.inputs["Saturation"])
    tree.links.new(gin.outputs["Factor"], hs.inputs["Factor"])
    base = hs.outputs[0]

    picture = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(base, picture.inputs[0])
    brand = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(gin.outputs["Brand"], brand.inputs[0])
    light = _math(tree, "ADD", _luma(tree, picture.outputs[:3]), 0.0, clamp=True)
    shift = _math(tree, "SUBTRACT", light, _luma(tree, brand.outputs[:3]))
    neutral = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(gin.outputs["Neutral"], neutral.inputs[0])
    moved = []
    for here, usual, c in zip(picture.outputs[:3], neutral.outputs[:3], brand.outputs[:3]):
        stray = _math(tree, "SUBTRACT", _math(tree, "SUBTRACT", here, light), usual)
        moved.append(_math(tree, "MULTIPLY_ADD", stray, gin.outputs["Keep"], _math(tree, "ADD", c, shift)))
    low = _math(tree, "MINIMUM", _math(tree, "MINIMUM", moved[0], moved[1]), moved[2])
    high = _math(tree, "MAXIMUM", _math(tree, "MAXIMUM", moved[0], moved[1]), moved[2])
    # ClipColor: both ratios are above 1 when nothing clips, the clamp makes them 1.
    under = _math(tree, "DIVIDE", light, _math(tree, "SUBTRACT", light, low), clamp=True)
    over = _math(tree, "DIVIDE", _math(tree, "SUBTRACT", 1.0, light),
                 _math(tree, "SUBTRACT", high, light), clamp=True)
    scale = _math(tree, "MULTIPLY", under, over)
    combine = tree.nodes.new("CompositorNodeCombineColor")
    for c, sock in zip(moved, combine.inputs):
        tree.links.new(_math(tree, "MULTIPLY_ADD", _math(tree, "SUBTRACT", c, light), scale, light), sock)

    mix, a, b, out = _mix(tree)
    tree.links.new(_math(tree, "MULTIPLY", gin.outputs["Factor"], gin.outputs["Amount"]), mix.inputs[0])
    tree.links.new(base, a)
    tree.links.new(combine.outputs[0], b)
    tree.links.new(out, gout.inputs[0])
    return tree


def _tones_group():
    """Lights, shadows, whites, blacks and middle of the picture or of one mask, in
    log (n). Each moves the part of the picture around its own lightness: a square of
    the lightness for lights, of its opposite for shadows, sharper for the ends, a
    hump for the middle. The lightness is n to the power 1.4, which puts grey near the
    middle as the screen does. The same step on every channel keeps the colour."""
    tree = bpy.data.node_groups.get(TONES_GROUP)
    if tree:
        return tree
    tree, gin, gout = _group(TONES_GROUP, (("Image", "Color"), ("Factor", "Float"), ("Highlights", "Float"),
                                           ("Shadows", "Float"), ("Whites", "Float"), ("Blacks", "Float"),
                                           ("Midtones", "Float")))
    picture = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(gin.outputs["Image"], picture.inputs[0])
    light = _math(tree, "POWER", _math(tree, "ADD", _luma(tree, picture.outputs[:3]), 0.0, clamp=True), 1.4)
    dark = _math(tree, "SUBTRACT", 1.0, light)
    upper = _math(tree, "MULTIPLY", light, light)
    lower = _math(tree, "MULTIPLY", dark, dark)
    shift = _math(tree, "MULTIPLY", upper, gin.outputs["Highlights"])
    shift = _math(tree, "MULTIPLY_ADD", lower, gin.outputs["Shadows"], shift)
    shift = _math(tree, "MULTIPLY_ADD", _math(tree, "MULTIPLY", upper, upper), gin.outputs["Whites"], shift)
    shift = _math(tree, "MULTIPLY_ADD", _math(tree, "MULTIPLY", lower, lower), gin.outputs["Blacks"], shift)
    hump = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", light, dark), 4.0)
    shift = _math(tree, "MULTIPLY_ADD", hump, gin.outputs["Midtones"], shift)
    gray = tree.nodes.new("CompositorNodeCombineColor")
    for sock in list(gray.inputs)[:3]:
        tree.links.new(shift, sock)
    mix, a, b, out = _mix(tree, "ADD")
    tree.links.new(gin.outputs["Factor"], mix.inputs[0])
    tree.links.new(gin.outputs["Image"], a)
    tree.links.new(gray.outputs[0], b)
    tree.links.new(out, gout.inputs[0])
    return tree


def _vignette_group():
    """Darker or lighter towards the frame's edge. Distance runs from 0 in the centre
    to 1 at the middle of an edge, so the shape follows the frame."""
    tree = bpy.data.node_groups.get(VIGNETTE_GROUP)
    if tree:
        return tree
    tree, gin, gout = _group(VIGNETTE_GROUP, (("Image", "Color"), ("Tint", "Color"), ("Start", "Float"),
                                              ("Reach", "Float")))
    coords = tree.nodes.new("CompositorNodeImageCoordinates")
    tree.links.new(gin.outputs["Image"], coords.inputs[0])
    offset = tree.nodes.new("ShaderNodeVectorMath")
    offset.operation = "SUBTRACT"
    tree.links.new(coords.outputs["Normalized"], offset.inputs[0])
    offset.inputs[1].default_value = (0.5, 0.5, 0.0)
    distance = tree.nodes.new("ShaderNodeVectorMath")
    distance.operation = "LENGTH"
    tree.links.new(offset.outputs[0], distance.inputs[0])
    edge = _math(tree, "MULTIPLY", distance.outputs["Value"], 2.0)
    t = _math(tree, "MULTIPLY", _math(tree, "SUBTRACT", edge, gin.outputs["Start"]), gin.outputs["Reach"], clamp=True)
    smooth = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", t, t), _math(tree, "MULTIPLY_ADD", t, -2.0, 3.0))
    mix, a, b, out = _mix(tree, "MULTIPLY")
    tree.links.new(smooth, mix.inputs[0])
    tree.links.new(gin.outputs["Image"], a)
    tree.links.new(gin.outputs["Tint"], b)
    tree.links.new(out, gout.inputs[0])
    return tree


def _blend(tree, kind, base, top):
    """Photoshop's blend modes on display values. Overlay is Blender's own; Hard
    Light is Overlay with the layers swapped; Vivid Light it doesn't have."""
    if kind in {"NORMAL","PASS"}:
        return top
    if kind == "VIVID":
        return _vivid(tree, base, top)
    if kind in {"PLUS_DARK","ADD","HUE","SATURATION","COLOR","LUM"}:
        def channels(socket):
            n=tree.nodes.new("CompositorNodeSeparateColor")
            tree.links.new(socket,n.inputs[0])
            return n.outputs[:3]
        def m(op,*args):
            return _math(tree,op,*args)
        def extent(op,v):
            return m(op,m(op,v[0],v[1]),v[2])
        def sat(v):
            return m("SUBTRACT",extent("MAXIMUM",v),extent("MINIMUM",v))
        x,y=channels(base),channels(top)
        if kind in {"PLUS_DARK","ADD"}:
            values=[_math(tree,"ADD",m("ADD",a,b),-1.0 if kind=="PLUS_DARK" else 0.0,clamp=True) for a,b in zip(x,y)]
        else:
            # Non-separable blends. Scale chroma about the desired luminosity,
            # then clip against both gamut limits without shifting luminance.
            v=y if kind in {"COLOR","HUE"} else x
            lum=_luma(tree,y if kind=="LUM" else x)
            mean=_luma(tree,v)
            scale=m("DIVIDE",sat(x if kind=="HUE" else y),sat(v)) if kind in {"HUE","SATURATION"} else 1.0
            low=m("MAXIMUM",m("SUBTRACT",mean,extent("MINIMUM",v)),1e-8)
            high=m("MAXIMUM",m("SUBTRACT",extent("MAXIMUM",v),mean),1e-8)
            scale=m("MINIMUM",scale,m("MINIMUM",m("DIVIDE",lum,low),m("DIVIDE",m("SUBTRACT",1.0,lum),high)))
            values=[m("MULTIPLY_ADD",m("SUBTRACT",c,mean),scale,lum) for c in v]
        result=tree.nodes.new("CompositorNodeCombineColor")
        for value,sock in zip(values,result.inputs):
            tree.links.new(value,sock)
        return result.outputs[0]
    mix, a, b, out = _mix(tree, "OVERLAY" if kind=="HARD" else kind)
    mix.inputs[0].default_value = 1.0
    tree.links.new(top if kind == "HARD" else base, a)
    tree.links.new(base if kind == "HARD" else top, b)
    return out


def _vivid(tree, base, top):
    """Color Burn below the middle of the top layer, Color Dodge above it, by channel."""
    picture = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(base, picture.inputs[0])
    layer = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(top, layer.inputs[0])
    result = tree.nodes.new("CompositorNodeCombineColor")
    for c, s, sock in zip(picture.outputs[:3], layer.outputs[:3], result.inputs):
        burn = _math(tree, "SUBTRACT", 1.0, _math(tree, "DIVIDE", _math(tree, "SUBTRACT", 1.0, c),
                                                  _math(tree, "MAXIMUM", _math(tree, "MULTIPLY", s, 2.0), 1e-4)),
                     clamp=True)
        dodge = _math(tree, "DIVIDE", c, _math(tree, "MAXIMUM", _math(tree, "MULTIPLY_ADD", s, -2.0, 2.0), 1e-4),
                      clamp=True)
        low = _math(tree, "LESS_THAN", s, 0.5)
        tree.links.new(_math(tree, "MULTIPLY_ADD", low, _math(tree, "SUBTRACT", burn, dodge), dodge), sock)
    return result.outputs[0]


def _gradient_coordinate(tree, gin, shape):
    coords = tree.nodes.new("CompositorNodeImageCoordinates")
    tree.links.new(gin.outputs["Image"], coords.inputs[0])
    offset = tree.nodes.new("ShaderNodeVectorMath")
    offset.operation = "SUBTRACT"
    tree.links.new(coords.outputs["Normalized"], offset.inputs[0])
    tree.links.new(gin.outputs["Center"], offset.inputs[1])
    if shape == "LINEAR":
        along = tree.nodes.new("ShaderNodeVectorMath")
        along.operation = "DOT_PRODUCT"
        tree.links.new(offset.outputs[0], along.inputs[0])
        tree.links.new(gin.outputs["Direction"], along.inputs[1])
        return _math(tree, "ADD", along.outputs["Value"], 0.5, clamp=True)
    in_pixels = tree.nodes.new("ShaderNodeVectorMath")
    in_pixels.operation = "MULTIPLY"
    tree.links.new(offset.outputs[0], in_pixels.inputs[0])
    tree.links.new(gin.outputs["Pixels"], in_pixels.inputs[1])
    if shape == "RADIAL":
        distance = tree.nodes.new("ShaderNodeVectorMath")
        distance.operation = "LENGTH"
        tree.links.new(in_pixels.outputs[0], distance.inputs[0])
        return _math(tree, "MULTIPLY", distance.outputs["Value"], gin.outputs["Reach"], clamp=True)
    # Older scenes can still contain these shapes.
    def xy(source):
        n=tree.nodes.new("ShaderNodeSeparateXYZ")
        tree.links.new(source,n.inputs[0])
        return n.outputs[:2]
    x,y=xy(in_pixels.outputs[0])
    co,si=xy(gin.outputs["Orientation"])
    def m(op,*args): return _math(tree,op,*args)
    u=m("ADD",m("MULTIPLY",x,co),m("MULTIPLY",y,si))
    v=m("SUBTRACT",m("MULTIPLY",y,co),m("MULTIPLY",x,si))
    if shape=="ANGULAR":
        t=m("FRACT",m("MULTIPLY",m("ARCTAN2",v,u),1.0/math.tau))
    else:
        t=m("MULTIPLY",gin.outputs["Reach"],m("ADD",m("ABSOLUTE",u),m("ABSOLUTE",v)))
    return t


def _gradient_group(kind, segments=1, shape="LINEAR", isolated=False):
    """A fill of up to 17 colours in one blend mode. Direction holds the angle
    and the length, so the position along a linear gradient is one dot product; a
    radial one is the distance in pixels from the centre, over its reach.

    Each stretch of the line has its own part: 0 before it, 1 after it, with Slope
    and Shift worked out in sync. So the colour is a chain of mixes and the opacity
    a sum of what each stretch adds. A stretch not in use has a Slope of 0. Most
    gradients have no points between the ends and get a group of one stretch."""
    name = GRADIENT_GROUP % (kind+" "+shape+(" ISO" if isolated else ""), segments)
    if shape == "LINEAR":
        name += " direct"  # existing saved groups still evaluate radial distance
    else:
        name += " compact"  # replace saved groups with unused coordinate branches
    tree = bpy.data.node_groups.get(name)
    if tree:
        return tree
    stretches = [("%s %d" % (label, i), kind_of) for i in range(segments)
                 for label, kind_of in (("Color", "Color"), ("Slope", "Float"), ("Shift", "Float"), ("Alpha", "Float"))]
    tree, gin, gout = _group(name, (("Image", "Color"), ("Factor", "Float"), ("Start", "Color"),
                                    ("Start Alpha", "Float"), ("Opacity", "Float"), ("Center", "Vector"),
                                    ("Direction", "Vector"), ("Pixels", "Vector"), ("Reach", "Float"),
                                    ("Radial", "Float"), ("Texture","Color"), ("Orientation","Vector"), *stretches))
    color, visible = gin.outputs["Start"], gin.outputs["Start Alpha"]
    if shape == "IMAGE":
        color=gin.outputs["Texture"]
        sep=tree.nodes.new("CompositorNodeSeparateColor")
        tree.links.new(color,sep.inputs[0])
        visible=sep.outputs["Alpha"]
    elif shape != "SOLID":
        t = _gradient_coordinate(tree, gin, shape)
        for i in range(segments):
            part = _math(tree, "MULTIPLY_ADD", t, gin.outputs["Slope %d" % i], gin.outputs["Shift %d" % i], clamp=True)
            ramp, a, b, mixed = _mix(tree)
            tree.links.new(part, ramp.inputs[0])
            tree.links.new(color, a)
            tree.links.new(gin.outputs["Color %d" % i], b)
            color = mixed
            visible = _math(tree, "MULTIPLY_ADD", part, gin.outputs["Alpha %d" % i], visible)
    blended = _blend(tree, kind, gin.outputs["Image"], color)
    strength = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", gin.outputs["Factor"], gin.outputs["Opacity"]), visible)
    mix, a, b, out = _mix(tree)
    if isolated:
        # Straight-alpha source-over within an isolated fill group.
        sep=tree.nodes.new("CompositorNodeSeparateColor")
        tree.links.new(gin.outputs["Image"],sep.inputs[0])
        ab=sep.outputs["Alpha"]
        ao=_math(tree,"MULTIPLY_ADD",ab,_math(tree,"SUBTRACT",1.0,strength),strength)
        pre,x,y,top=_mix(tree)
        tree.links.new(ab,pre.inputs[0])
        tree.links.new(color,x)
        tree.links.new(blended,y)
        strength=_math(tree,"DIVIDE",strength,ao)
        blended=top
    tree.links.new(strength, mix.inputs[0])
    tree.links.new(gin.outputs["Image"], a)
    tree.links.new(blended, b)
    if isolated:
        alpha=tree.nodes.new("CompositorNodeSetAlpha")
        alpha.inputs["Type"].default_value="Replace Alpha"
        tree.links.new(out,alpha.inputs["Image"])
        tree.links.new(ao,alpha.inputs["Alpha"])
        out=alpha.outputs[0]
    tree.links.new(out, gout.inputs[0])
    return tree


def _gradient_spec(gradient, isolated):
    shape=gradient.kind if gradient.paint=="GRADIENT" else gradient.paint
    segments=min(SEGMENTS,len(gradient.stops)+1) if gradient.paint=="GRADIENT" else 1
    return _gradient_group(gradient.mode,segments,shape,isolated),shape,segments


def _gradient_node(tree, name, src, gradient, factor=None, *, isolated=False):
    node = tree.nodes.new("CompositorNodeGroup")
    node.name = PREFIX + name
    # Install the final sockets before linking. Replacing a placeholder later
    # requires walking the completed graph for every socket of every fill.
    node.node_tree = _gradient_spec(gradient,isolated)[0]
    tree.links.new(src, node.inputs["Image"])
    if factor is None:
        node.inputs["Factor"].default_value = 1.0
    else:
        tree.links.new(factor, node.inputs["Factor"])
    return node


def gradient_line(gradient, box, size):
    """Where a gradient lies, in pixels of the frame: centre x, y, direction cos,
    sin, its length and the length at 100%. `box` is what it spans, in 0 to 1 of
    the frame; Photoshop's gradient line runs corner to corner along the angle."""
    left, bottom, right, top = box
    width, height = size
    cos, sin = math.cos(math.radians(gradient.angle)), math.sin(math.radians(gradient.angle))
    base = max(abs(cos) * (right - left) * width + abs(sin) * (top - bottom) * height, 1.0)
    x = ((left + right) / 2 + gradient.offset[0]) * width
    y = ((bottom + top) / 2 + gradient.offset[1]) * height
    return x, y, cos, sin, base * gradient.scale / 100.0, base


def gradient_points(gradient):
    """Every point in order along the line: (which, position 0 to 1, colour, opacity
    0 to 1). `which` is "color_a", "color_b" or the index among the stops."""
    middle = sorted(range(len(gradient.stops)), key=lambda i: gradient.stops[i].position)[:MAX_STOPS]
    return sorted([("color_a", gradient.pos_a / 100.0, tuple(gradient.color_a), gradient.alpha_a / 100.0),
            *((i, gradient.stops[i].position / 100.0, tuple(gradient.stops[i].color), gradient.stops[i].alpha / 100.0)
              for i in middle),
            ("color_b", gradient.pos_b / 100.0, tuple(gradient.color_b), gradient.alpha_b / 100.0)],key=lambda p:p[1])


def color_at(gradient, t):
    """The colour and the opacity of a gradient at a place on its line."""
    points = gradient_points(gradient)
    for (_a, start, color, alpha), (_b, end, next_color, next_alpha) in zip(points, points[1:]):
        if t <= end:
            part = min(max((t - start) / max(end - start, 1e-4), 0.0), 1.0)
            return tuple(a + (b - a) * part for a, b in zip(color, next_color)), alpha + (next_alpha - alpha) * part
    return points[-1][2], points[-1][3]


def _swap_group(node, group):
    """Blender keeps links over a change of group by the sockets' inner ids, and those
    differ between groups with another number of sockets, or from an older add-on."""
    tree = node.id_data
    feeding, fed = [], []
    output = node.outputs[0]
    for link in tree.links:
        if link.to_node == node:
            feeding.append((link.from_socket, link.to_socket.name))
        if link.from_socket == output:
            fed.append(link.to_socket)
    node.node_tree = group
    for source, name in feeding:
        tree.links.new(source, node.inputs[name])
    for target in fed:
        tree.links.new(node.outputs[0], target)


def _sync_gradient(node, gradient, box, size, active=True, fill=False, isolated=False):
    global _writes
    group,shape,segments = _gradient_spec(gradient,isolated)
    if node.node_tree != group:
        _swap_group(node, group)
        _writes += 1
    _mute(node, not active or (not fill and not gradient.enabled) or gradient.opacity == 0)
    if node.mute:
        return  # nothing reads its sockets, they get their values when it comes on
    _put(node.inputs["Opacity"], gradient.opacity / 100.0)
    if shape == "IMAGE":
        return
    points = gradient_points(gradient)
    _put(node.inputs["Start"], (*points[0][2], 1.0))
    _put(node.inputs["Start Alpha"], points[0][3])
    if shape == "SOLID":
        return
    for i in range(segments):
        slope = shift = rise = 0.0
        color = points[-1][2]
        if i + 1 < len(points):
            _which, start, _color, alpha = points[i]
            _which, end, color, next_alpha = points[i + 1]
            slope = 1.0 / max(end - start, 1e-4)
            shift, rise = -start * slope, next_alpha - alpha
        _put(node.inputs["Color %d" % i], (*color, 1.0))
        _put(node.inputs["Slope %d" % i], slope)
        _put(node.inputs["Shift %d" % i], shift)
        _put(node.inputs["Alpha %d" % i], rise)
    _sync_geometry(node, gradient, box, size)


def _sync_geometry(node, gradient, box, size):
    width, height = size
    x, y, cos, sin, length, _base = gradient_line(gradient, box, size)
    length = max(length, 1.0)
    _put(node.inputs["Center"], (x / width, y / height, 0.0))
    compact = node.node_tree.name.endswith(" compact")
    if not compact:
        _put(node.inputs["Direction"], (cos * width / length, sin * height / length, 0.0))
    if gradient.kind == "LINEAR" and node.node_tree.name.endswith(" direct"):
        return
    _put(node.inputs["Pixels"], (width, height, 0.0))
    _put(node.inputs["Reach"], 2.0 / length)  # the edge of a radial is half the line away
    if compact and gradient.kind == "RADIAL":
        return
    _put(node.inputs["Orientation"],(cos,sin,0.0))
    _put(node.inputs["Radial"], 1.0 if gradient.kind == "RADIAL" else 0.0)


def _own(tree):
    frame = tree.nodes.get(FRAME)
    if not frame or frame.bl_idname != "NodeFrame" or frame.label != "CryptoFiner":
        return []
    return [n for n in tree.nodes if n == frame or
            (n.parent == frame and n.name.startswith(PREFIX)) or
            (tree.get(EFFECT_KEY) and _legacy_vibrance((n.name,)))]


def _remove_old_luma(tree):
    """Older glare rebuilds left disconnected R*.30 + G*.59 + B*.11 chains."""
    if not tree.get(EFFECT_KEY) or not tree.get(CREATED_KEY):
        return
    ends = [n for n in tree.nodes if n.bl_idname == "ShaderNodeMath" and not n.outputs[0].is_linked]
    for end in ends:
        chain = []
        node = end
        for i in (2, 1, 0):
            if (node.bl_idname != "ShaderNodeMath" or node.parent or node.label
                    or node.operation != ("MULTIPLY_ADD" if i else "MULTIPLY")
                    or abs(node.inputs[1].default_value - LUMA[i]) > 1e-6
                    or node.inputs[0].is_linked or node.inputs[1].is_linked
                    or node.inputs[2].is_linked != bool(i)
                    or (chain and len(node.outputs[0].links) != 1)):
                break
            chain.append(node)
            if i:
                node = node.inputs[2].links[0].from_node
        else:
            for part in chain:
                tree.nodes.remove(part)


def _legacy_vibrance(names):
    return any(name == PREFIX + "Vibrance" or name.startswith(PREFIX + "Vibrance ")
               for name in names)


def _base_nodes(tree):
    render = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers"), None)
    output = next((n for n in tree.nodes if n.bl_idname == "NodeGroupOutput"), None)
    return render, output


def _source(tree, render):
    node_name, out_name = tree.get(SOURCE_KEY, ("", ""))
    node = tree.nodes.get(node_name)
    return node.outputs[out_name] if node and out_name in node.outputs else render.outputs["Image"]


# Only the delta from the original contribution belongs on top of Combined.
# Match Cycles sockets by exact name. Alpha stays on the original image branch.
LIGHT_PASSES = {
    "diffuse_direct": ("Diffuse Direct", "Diffuse Color"),
    "diffuse_indirect": ("Diffuse Indirect", "Diffuse Color"),
    "glossy_direct": ("Glossy Direct", "Glossy Color"),
    "glossy_indirect": ("Glossy Indirect", "Glossy Color"),
    "transmission_direct": ("Transmission Direct", "Transmission Color"),
    "transmission_indirect": ("Transmission Indirect", "Transmission Color"),
    "emission": ("Emission", None),
}
LIGHT_FIELDS = ("light_enabled", *(prefix + key for prefix in ("light_", "light_color_", "light_muted_")
                                   for key in LIGHT_PASSES))
_LIGHT = PREFIX + "Light Pass "


def light_gain(item, key):
    """Effective pass percentage. Keep the artist's gain and tint intact while muted."""
    return 0. if getattr(item, "light_muted_" + key, False) else getattr(item, "light_" + key)


def light_edits(settings):
    if not getattr(settings, "light_pass", False) or settings.compare:
        return ()
    from . import selection_colors
    edits = []
    transmission = None
    for i, item in enumerate(settings.items):
        if not item.enabled:
            continue
        for key in LIGHT_PASSES if item.light_enabled else ():
            gain = light_gain(item, key) / 100.
            tint = tuple(getattr(item, "light_color_" + key))
            if gain != 1. or tint != (1., 1., 1.):
                if key.startswith("transmission_"):
                    if transmission is None:
                        from . import ops
                        session = ops.lighting_for(settings.id_data)
                        transmission = session is not None and session.transmission
                    if not transmission:
                        continue
                edits.append((i, key, tuple(gain * _linear(v) - 1. for v in tint)))
        payload = selection_colors.edit(item)
        if payload:
            edits.append((i, "selection", payload))
    return tuple(edits)


_SELECTION_SCHEMA = "straight-groups-1"


def _selection_group(name, inputs, outputs, build):
    """Reuse only a completed local helper with the expected socket types."""
    groups = bpy.data.node_groups
    schema = [(direction, label, "NodeSocket" + kind)
              for direction, sockets in (("OUTPUT", outputs), ("INPUT", inputs))
              for label, kind in sockets]
    for group in groups:
        if (group.bl_idname == "CompositorNodeTree" and not group.library and not group.override_library
                and group.get(GROUP_KEY) == group.name and group.get("cf_selection_schema") == name
                and [(s.in_out, s.name, s.socket_type) for s in group.interface.items_tree
                     if s.item_type == "SOCKET"] == schema):
            return group
    tree, gin, gout = _group(name, inputs, outputs=outputs)
    build(tree, gin.outputs, gout.inputs)
    tree["cf_selection_schema"] = name
    return tree


def _selection_vector(tree, operation, *values):
    node = tree.nodes.new("ShaderNodeVectorMath")
    node.operation = operation
    for socket, value in zip(node.inputs, values):
        if isinstance(value, tuple):
            socket.default_value = value
        else:
            tree.links.new(value, socket)
    return node


def _selection_root(tree, inputs, outputs):
    from .selection_colors import MIN_ALPHA
    # Distance uses straight albedo. Peak and lower bound stay in film space.
    alpha = inputs["Alpha"]
    valid = _math(tree, "GREATER_THAN", alpha, MIN_ALPHA)
    visible = _selection_vector(tree, "SCALE", inputs["Albedo"])
    tree.links.new(valid, visible.inputs["Scale"])
    color = visible.outputs[0]
    positive = _selection_vector(tree, "MAXIMUM", color, (0.,) * 3).outputs[0]
    straight = _selection_vector(tree, "DIVIDE", positive, alpha).outputs[0]
    root = _selection_vector(tree, "POWER", straight, (.5,) * 3).outputs[0]
    negative = _selection_vector(tree, "MULTIPLY", color, (-1.,) * 3).outputs[0]
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(positive, split.inputs[0])
    x, y, z = split.outputs
    peak = _math(tree, "MAXIMUM", _math(tree, "MAXIMUM", x, y), z)
    for value, socket in zip((root, negative, peak), outputs):
        tree.links.new(value, socket)


def _selection_rule(tree, inputs, outputs):
    distance = _selection_vector(tree, "DISTANCE", inputs["Root"], inputs["Source"]).outputs["Value"]
    span = _math(tree, "SUBTRACT", inputs["Range"], distance)
    falloff = _math(tree, "DIVIDE", span, inputs["Softness"], clamp=True)
    amount = _math(tree, "MULTIPLY", falloff, inputs["Amount"])
    delta = _selection_vector(tree, "SCALE", inputs["Delta"])
    tree.links.new(inputs["Peak"], delta.inputs["Scale"])
    bounded = _selection_vector(tree, "MAXIMUM", inputs["Negative"], delta.outputs[0])
    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "VECTOR"
    tree.links.new(amount, mix.inputs[0])
    tree.links.new(inputs["Previous"], mix.inputs[4])
    tree.links.new(bounded.outputs[0], mix.inputs[5])
    tree.links.new(mix.outputs[1], outputs["Result"])


def _selection_groups():
    shared = (("Root", "Vector"), ("Negative", "Vector"), ("Peak", "Float"))
    rule = shared + (("Previous", "Vector"), ("Source", "Vector"), ("Range", "Float"),
                     ("Softness", "Float"), ("Amount", "Float"), ("Delta", "Vector"))
    return (_selection_group("CF Selection Root " + _SELECTION_SCHEMA,
                             (("Albedo", "Color"), ("Alpha", "Float")), shared, _selection_root),
            _selection_group("CF Selection Rule " + _SELECTION_SCHEMA, rule,
                             (("Result", "Vector"),), _selection_rule))


def _selection_inputs(nodes, label, payload):
    direct, indirect, rules = payload
    _put(nodes[label + "direct"].inputs[1], direct)
    _put(nodes[label + "indirect"].inputs[1], indirect)
    for j, (source, target, tolerance, soft, amount) in enumerate(rules):
        inputs = nodes[label + str(j) + " mix"].inputs
        _put(inputs["Source"], tuple(math.sqrt(c) for c in source))
        _put(inputs["Range"], tolerance + soft)
        _put(inputs["Softness"], soft)
        _put(inputs["Amount"], amount)
        peak = max(.001, *source)
        _put(inputs["Delta"], tuple((b - a) / peak for a, b in zip(source, target)))


def _selection_term(render, terms, label, count, make, connect):
    """Share the albedo calculation. Only the replacement delta accumulates."""
    if "selection" not in terms:
        root_group, rule_group = _selection_groups()
        root = make(_LIGHT + "selection root", "CompositorNodeGroup")
        if root.node_tree != root_group:
            root.node_tree = root_group
        connect(render.outputs[LIGHT_PASSES["diffuse_direct"][1]], root.inputs["Albedo"])
        connect(render.outputs["Alpha"], root.inputs["Alpha"])
        terms["selection"] = root, rule_group
    root, rule_group = terms["selection"]
    previous = None
    for j in range(count):
        mix = make(label + str(j) + " mix", "CompositorNodeGroup")
        if mix.node_tree != rule_group:
            mix.node_tree = rule_group
        for output in root.outputs:
            connect(output, mix.inputs[output.name])
        if previous is not None:
            connect(previous, mix.inputs["Previous"])
        else:
            _put(mix.inputs["Previous"], (0.,) * 3)
        previous = mix.outputs[0]

    def op(name, operation, *inputs):
        node = make(label + name, "ShaderNodeVectorMath", operation)
        for socket, value in zip(node.inputs, inputs):
            connect(value, socket)
        return node.outputs[0]

    light = [op(kind, "MULTIPLY", render.outputs[LIGHT_PASSES["diffuse_" + kind][0]])
             for kind in ("direct", "indirect")]
    return op("weight", "MULTIPLY", previous, op("sum", "ADD", *light))


def _set_light_weight(socket, delta):
    """Compare at RNA's float32 precision before tagging the compositor."""
    from array import array
    global _writes
    if tuple(socket.default_value) != tuple(array("f", delta)):
        socket.default_value = delta
        _writes += 1


def _bypassed_light_stack(settings, render, old):
    """Keep only an exact single-object chain disabled by its Light toggle."""
    if not settings.light_pass or settings.compare:
        return ""
    terms = [(i, key) for i, item in enumerate(settings.items) if item.enabled and not item.light_enabled
             for key in LIGHT_PASSES if getattr(item, "light_muted_" + key, False)
             or getattr(item, "light_" + key) != 100.
             or tuple(getattr(item, "light_color_" + key)) != (1., 1., 1.)]
    if not terms or terms[0][0] != terms[-1][0]:
        return ""
    active = repr(terms)
    bypass = "bypass:" + active
    if old not in (active, bypass):
        return ""
    from . import ops
    session = ops.lighting_for(settings.id_data)
    if session is None or any(key.startswith("transmission_") and not session.transmission
                              for _, key in terms):
        return ""
    if any(name and (name not in render.outputs or not render.outputs[name].enabled)
           for _, key in terms for name in LIGHT_PASSES[key]):
        return ""
    return bypass


def _sync_lighting(tree, nodes, render, settings):
    """Reuse the live render sockets. A drag changes an RGB multiplier, never an image."""
    global _writes
    edits = light_edits(settings)
    old = tree.get("cf_light_stack", "")
    if not edits and not old:
        # A saved graph can lose its topology marker. Neutral reset still
        # retires owned blocks, without touching unrelated artist nodes.
        if not any(name.startswith(_LIGHT) and node.parent == nodes[FRAME]
                   for name, node in nodes.items()):
            return
        old = "untracked"
    # Decide before pass validation. A missing render must never masquerade
    # as a user bypass. The distinct marker forces normal rewiring on return.
    bypass = _bypassed_light_stack(settings, render, old) if not edits else ""
    scene = settings.id_data
    if edits:
        from . import ops
        if ops.lighting_for(scene) is None or any(
                name and (name not in render.outputs or not render.outputs[name].enabled)
                for _, key, _ in edits
                for part in (("diffuse_direct", "diffuse_indirect") if key == "selection" else (key,))
                for name in LIGHT_PASSES[part]):
            edits = ()
    # Saved inline graphs have different socket layouts, even at equal rule counts.
    topology = repr([(i, key, len(delta[2]), _SELECTION_SCHEMA) if key == "selection" else (i, key)
                     for i, key, delta in edits]) if edits else bypass
    if old == topology:
        for i, key, delta in edits:
            if key == "selection":
                _selection_inputs(nodes, _LIGHT + f"{i} {key} ", delta)
            else:
                _set_light_weight(nodes[_LIGHT + f"{i} {key} weight"].inputs[1], delta)
        return
    frame = nodes[FRAME]
    # Keep unaffected per-mask blocks when a pass enters or leaves the sum.
    # The first mask using a pass owns its colour product, so its removal can
    # also change the weight input of a surviving block. Resolve all references
    # from this sync's index, never across undo or a graph rebuild.
    spare = {name: node for name, node in nodes.items()
             if name.startswith(_LIGHT) and node.parent == frame}
    # Only the shared root and per-rule mix names changed node type. Retire
    # those owned instances before snapshotting links, never their datablocks.
    for name, node in tuple(spare.items()):
        if (name == _LIGHT + "selection root" or " selection " in name and name.endswith(" mix")):
            if node.bl_idname != "CompositorNodeGroup":
                tree.nodes.remove(spare.pop(name))
                del nodes[name]

    def make(name, kind, operation=None):
        node = spare.pop(name, None)
        if node is None:
            node = tree.nodes.new(kind)
            node.name = name
            node.parent = frame
            if operation:
                node.operation = operation
            nodes[name] = node
        return node

    def vector(name, operation):
        return make(name, "ShaderNodeVectorMath", operation)

    # Socket.links walks the entire compositor. Each destination is visited
    # once, so a single snapshot suffices even as new sockets are added.
    feeding = {link.to_socket: link.from_socket for link in tree.links} if spare else {}

    def connect(output, socket):
        if feeding.get(socket) != output:
            tree.links.new(output, socket)

    source = _source(tree, render)
    terms = {}
    for i, key, delta in edits:
        label = _LIGHT + f"{i} {key} "
        if key == "selection":
            weighted = _selection_term(render, terms, label, len(delta[2]), make, connect)
            _selection_inputs(nodes, label, delta)
        elif key not in terms:
            name, tint = LIGHT_PASSES[key]
            term = render.outputs[name]
            if tint:
                product = vector(label + "color", "MULTIPLY")
                connect(term, product.inputs[0])
                connect(render.outputs[tint], product.inputs[1])
                term = product.outputs[0]
            terms[key] = term
        if key != "selection":
            weight = vector(label + "weight", "MULTIPLY")
            connect(terms[key], weight.inputs[0])
            _set_light_weight(weight.inputs[1], delta)
            weighted = weight.outputs[0]
        # The Cryptomatte coverage is already divided by Combined alpha.
        scaled = vector(label + "scale", "SCALE")
        connect(weighted, scaled.inputs[0])
        connect(nodes[PREFIX + f"Factor {i}"].outputs[0], scaled.inputs["Scale"])
        add = spare.pop(label + "add", None)
        if add is None:
            add, a, b, out = _mix(tree, "ADD")
            add.name = label + "add"
            add.parent = frame
            add.inputs[0].default_value = 1.
        else:
            a, b, out = _mix_sockets(add)
        connect(source, a)
        connect(scaled.outputs[0], b)
        source = out
    glare = nodes[PREFIX + "Glare"]
    add = nodes[PREFIX + "Glare Add"]
    connect(source, glare.inputs["Image"])
    connect(source, next(s for s in add.inputs if s.name == "A" and s.type == "RGBA"))
    if not _glowing(settings):
        connect(source, nodes[PREFIX + "Straight"].inputs[0])
    # While bypassed the original source feeds Glare and Straight directly.
    # A reset, changed pass set or invalid session retires the disconnected nodes.
    if not bypass:
        for node in spare.values():
            tree.nodes.remove(node)
    tree["cf_light_stack"] = topology
    _writes += 1


def _alpha_convert(tree, name, kind, src):
    n = tree.nodes.new("CompositorNodePremulKey")
    n.name = PREFIX + name
    n.inputs["Type"].default_value = kind
    tree.links.new(src, n.inputs[0])
    return n


def _view_node(tree, name, settings, src):
    n = tree.nodes.new("CompositorNodeConvertToDisplay")
    n.name = PREFIX + name
    tree.links.new(src, n.inputs[0])
    _set_view(n, settings)
    return n


def _set_view(node, settings):
    global _writes
    v = node.view_settings
    if v.view_transform != settings.grade_view:
        v.view_transform = settings.grade_view
        _writes += 1
    try:
        if v.look != (settings.grade_look or "None"):
            v.look = settings.grade_look or "None"
            _writes += 1
    except TypeError:  # that look belongs to another view
        v.look = "None"


def same_masks(scene):
    """Our nodes are made for these masks, in this order: a new render of the
    same objects only needs new values."""
    tree = tree_of(scene)
    if tree is None or not is_on(scene):
        return False
    render = _base_nodes(tree)[0]
    settings = scene.crypto_color
    nodes = tree.nodes
    if render is None or PREFIX + "Matte %d" % len(settings.items) in nodes:
        return False
    layer = "%s.%s" % (render.layer, settings.layer)
    for i, item in enumerate(settings.items):
        matte = nodes.get(PREFIX + "Matte %d" % i)
        if matte is None or matte.matte_id != item.name or matte.layer_name != layer:
            return False
    return True


def curve_node(scene, index=None):
    tree = tree_of(scene)
    name = "Curves" if index is None else f"Curves {index}"
    return tree.nodes.get(PREFIX + name) if tree is not None else None


def _curve_points(node):
    return [[(round(p.location[0], 5), round(p.location[1], 5), p.handle_type) for p in curve.points]
            for curve in node.mapping.curves]


def curve_is_flat(node):
    return all([p[:2] for p in points] == [(0.0, 0.0), (1.0, 1.0)] for points in _curve_points(node))


def keep_curve(scene):
    """The curve lives in its node, and our nodes get rebuilt or go away."""
    node = curve_node(scene)
    if node is not None:
        scene.crypto_color.curves = json.dumps(_curve_points(node))


def put_curve(node, stored):
    """Points from `keep_curve`, an empty text is a straight curve."""
    all_points = json.loads(stored) if stored else [[(0.0, 0.0, "AUTO"), (1.0, 1.0, "AUTO")]] * 4
    for curve, points in zip(node.mapping.curves, all_points):
        while len(curve.points) > 2:
            curve.points.remove(curve.points[1])
        curve.points[0].location, curve.points[-1].location = points[0][:2], points[-1][:2]
        for x, y, _handle in points[1:-1]:
            curve.points.new(x, y)
        for point, (_x, _y, handle) in zip(curve.points, points):
            point.handle_type = handle
    node.mapping.update()


def set_curve(scene, stored, *, refresh=True, index=None):
    """Apply a curve. Preset transactions refresh once after all fields are set."""
    settings = scene.crypto_color
    owner = settings if index is None else settings.items[index]
    owner.curves = stored
    node = curve_node(scene, index)
    if node is not None:
        put_curve(node, stored)
        if index is not None:
            node["cf_curve"] = stored
        node.inputs["Factor"].default_value = 1.0  # setting a socket is what updates the tree
    if refresh:
        # A global curve can finish Reset All. Only a single object's
        # curve is independent of the other grading and lighting controls.
        request(scene, ("curve", index) if index is not None else None)


def _glowing(settings):
    return settings.glare and not settings.compare  # Before shows the render as it was


def _add_glare(tree, source, render):
    """The glow of the render, in scene light so the view rolls it off. Its alpha is
    the point: on transparent film a glow has to leave the object's outline, so the
    picture's alpha grows by the glow and everything after follows that."""
    glare = tree.nodes.new("CompositorNodeGlare")
    glare.name = PREFIX + "Glare"
    glare.inputs["Type"].default_value = "Bloom"
    tree.links.new(source, glare.inputs["Image"])
    add, a, b, out = _mix(tree, "ADD")
    add.name = PREFIX + "Glare Add"
    add.inputs[0].default_value = 1.0
    tree.links.new(source, a)
    tree.links.new(glare.outputs["Glare"], b)
    channels = tree.nodes.new("CompositorNodeSeparateColor")
    channels.name = PREFIX + "Glare Channels"
    tree.links.new(glare.outputs["Glare"], channels.inputs[0])
    luma = _luma(tree, channels.outputs[:3])
    for channel, link in zip("RGB", (s.links[0] for s in channels.outputs[:3])):
        link.to_node.name = PREFIX + "Glare Luma " + channel
    light = _math(tree, "ADD", luma, 0.0, clamp=True)
    alpha = _math(tree, "MAXIMUM", render.outputs["Alpha"], light)
    light.node.name = PREFIX + "Glare Light"
    alpha.node.name = PREFIX + "Glare Alpha"
    picture = tree.nodes.new("CompositorNodeSetAlpha")
    picture.name = PREFIX + "Glare Picture"
    picture.inputs["Type"].default_value = "Replace Alpha"
    tree.links.new(out, picture.inputs["Image"])
    tree.links.new(alpha, picture.inputs["Alpha"])
    return picture.outputs[0], alpha


def _stack_key(settings, render, truncate=None, previous_layer=None, removed=(), moved=None):
    stacks = []
    for owner in (settings, *settings.items):
        layers = [(g.paint, g.image.name if g.image else "") for g in owner.layers]
        if previous_layer is not None and owner == previous_layer[0]:
            index, paint, name = previous_layer[1:]
            layers[index] = (paint, name)
        if truncate is not None and owner == truncate[0]:
            del layers[truncate[1]:]
        stacks.append((owner.stack_mode, layers))
    if moved:
        index,source,target=moved
        layers=stacks[index+1][1]
        layers.insert(source,layers.pop(target))
    for index, slot, paint, name in reversed(removed):
        if not -1 <= index < len(settings.items) or not 0 <= slot <= len(stacks[index+1][1]):
            return None
        stacks[index+1][1].insert(slot,(paint,name))
    return repr(("CF16", "UV" in render.outputs, stacks))


_UV_PARTS=("Map", "UV components", "UV coords", "UV row0", "UV row1",
           "UV add0", "UV add1", "Straight", "sRGB")


def _move_fill(tree, render, settings, nodes, moved):
    """Relink a single ordinary stack without replacing its texture or grade nodes."""
    index,source,target=moved
    if not -1<=index<len(settings.items):return False
    owner=settings if index<0 else settings.items[index]
    lo,hi=sorted((source,target))
    count=len(owner.layers)
    if owner.stack_mode!="PASS" or not 0<=lo<hi<count:return False
    if tree.get("cf_stack")!=_stack_key(settings,render,moved=moved):return False
    key="Global" if index<0 else str(index)
    prefix=PREFIX+"Layer "+key+" "
    stems=[prefix]+[PREFIX+label+" Layer "+key+" " for label in ("Image",*_UV_PARTS)]
    before=nodes.get(prefix+str(lo-1) if lo else PREFIX+("Picture grad2" if index<0 else "grad2 "+key))
    after=nodes.get(prefix+str(hi+1) if hi+1<count else PREFIX+"Stack "+key)
    if not before or not after:return False
    # Validate the complete affected run before changing any link. No RNA
    # references cross event boundaries or survive an undo.
    groups=[]
    for i in range(lo,hi+1):
        block=[nodes.get(stem+str(i)) for stem in stems]
        node=block[0]
        if not node or "Image" not in node.inputs or (any(block[1:]) and not all(block[1:])):
            return False
        incoming=node.inputs["Image"].links
        outgoing=node.outputs[0].links
        previous=groups[-1][0] if groups else before
        expected=after if i==hi else nodes.get(prefix+str(i+1))
        if (len(incoming)!=1 or incoming[0].from_node!=previous or
                len(outgoing)!=1 or outgoing[0].to_node!=expected):
            return False
        groups.append(block)
    lifted=groups[source-lo]
    node=lifted[0]
    upstream=node.inputs["Image"].links[0].from_socket
    downstream=node.outputs[0].links[0].to_socket
    if source<target:
        end=groups[-1][0]
        entry=end.outputs[0]
        exit_socket=entry.links[0].to_socket
        step=1
    else:
        exit_socket=groups[0][0].inputs["Image"]
        entry=exit_socket.links[0].from_socket
        step=-1
    # Free just the lifted slot. Shift each neighbour into the gap, keeping
    # all UV chains and the links between consecutive neighbours intact.
    def rename(block,slot):
        for stem,part in zip(stems,block):
            if part:part.name=stem+str(slot)
    rename(lifted,"moving")
    for slot in range(source,target,step):
        rename(groups[slot+step-lo],slot)
    rename(lifted,target)
    # Detach first, so no intermediate graph contains a cycle.
    tree.links.new(upstream,downstream)
    tree.links.new(entry,node.inputs["Image"])
    tree.links.new(node.outputs[0],exit_socket)
    return True


def _remove_fills(tree, render, settings, nodes, removed):
    """Replay queued deletes against the exact old stack, without retaining RNA."""
    if not removed or tree.get("cf_stack","") != _stack_key(settings,render,removed=removed):
        return False
    for index,slot,paint,image in removed:
        owner=settings if index<0 else settings.items[index]
        if owner.stack_mode!="PASS":return False
        key="Global" if index<0 else str(index)
        prefix=PREFIX+"Layer "+key+" "
        name=prefix+str(slot)
        layer=nodes.get(name)
        mix=nodes.get(PREFIX+"Stack "+key)
        if not layer or not mix or "Image" not in layer.inputs:return False
        incoming=layer.inputs["Image"].links
        outgoing=layer.outputs[0].links
        anchor=prefix+str(slot-1) if slot else PREFIX+("Picture grad2" if index<0 else "grad2 "+key)
        following=nodes.get(prefix+str(slot+1),mix)
        if (len(incoming)!=1 or incoming[0].from_node.name!=anchor or
                len(outgoing)!=1 or outgoing[0].to_node!=following):
            return False
        source=incoming[0].from_socket
        targets=[outgoing[0].to_socket]
        drop=[layer]
        if slot==0 and following==mix:
            targets=[link.to_socket for out in mix.outputs for link in out.links]
            if not targets or any(not t.node.name.startswith(PREFIX) for t in targets):return False
            drop.append(mix)
        stems=[PREFIX+label+" Layer "+key+" " for label in ("Image",*_UV_PARTS)]
        parts=[nodes.get(stem+str(slot)) for stem in stems]
        if any(parts):
            if not all(parts) or paint!="IMAGE" or not parts[0].image or parts[0].image.name!=image:
                return False
            if not layer.inputs["Texture"].is_linked or layer.inputs["Texture"].links[0].from_node!=parts[-1]:
                return False
            drop.extend(parts)
        elif paint=="IMAGE" and image and "UV" in render.outputs:
            return False
        for target in targets:tree.links.new(source,target)
        for part in drop:
            nodes.pop(part.name)
            tree.nodes.remove(part)
        # _sync_stack restores shared UV coordinate links after their owner leaves.
        j=slot+1
        while prefix+str(j) in nodes:
            for stem in (prefix,*stems):
                part=nodes.pop(stem+str(j),None)
                if part:
                    part.name=stem+str(j-1)
                    nodes[part.name]=part
            j+=1
    return True


def _append_fill(tree, render, settings, nodes):
    """Splice an appended run of pass-through fills without rebuilding other stacks."""
    for i, owner in enumerate((settings, *settings.items), -1):
        n = len(owner.layers)
        key = "Global" if i < 0 else str(i)
        if not n or PREFIX + f"Layer {key} {n-1}" in nodes:
            continue
        # Only a contiguous new suffix is safe. Validate the entire previous
        # topology, including other owners, UV availability and image names.
        first = next(j for j in range(n) if PREFIX + f"Layer {key} {j}" not in nodes)
        if (owner.stack_mode != "PASS"
                or any(PREFIX + f"Layer {key} {j}" in nodes for j in range(first+1, n))
                or (PREFIX + "Stack " + key in nodes) != bool(first)
                or tree.get("cf_stack") != _stack_key(settings, render, (owner, first))):
            return False
        previous = (f"Layer {key} {first-1}" if first else
                    "Picture grad2" if i < 0 else f"grad2 {i}")
        anchor = nodes.get(PREFIX + previous)
        if anchor is None or (i >= 0 and PREFIX + f"Feather {i}" not in nodes):
            return False
        src = anchor.outputs[0]
        targets = [link.to_socket for link in src.links]
        if not targets or any(not s.node.name.startswith(PREFIX) for s in targets):
            return False
        factor = None if i < 0 else nodes[PREFIX + f"Feather {i}"].outputs["Image"]
        if first == 0:
            out = _stack(tree, render, owner, key, src, factor)
        else:
            out = src
            for j in range(first, n):
                out = _stack_layer(tree, render, owner.layers[j], f"Layer {key} {j}", out, factor)
        for target in targets:
            tree.links.new(out, target)
        for j, node in enumerate(node for node in tree.nodes if node.name not in nodes):
            node.parent = anchor.parent
            node.location = (anchor.location.x + 220*j, anchor.location.y - 340)
            nodes[node.name] = node
        return True
    return False


def _layer_texture(tree, render, g, name, node):
    """The UV sampling chain is identical for a new layer and a selected image."""
    def make(kind,label):
        n=tree.nodes.new(kind)
        n.name=PREFIX+label+" "+name
        return n
    image=make("CompositorNodeImage","Image")
    image.image=g.image
    uv=make("CompositorNodeMapUV","Map")
    tree.links.new(image.outputs["Image"],uv.inputs["Image"])
    # Inverse affine sampling around the texture center. Keep the pass validity in Z.
    source=render.outputs["UV"]
    split=make("ShaderNodeSeparateXYZ","UV components")
    tree.links.new(source,split.inputs[0])
    coords=make("ShaderNodeCombineXYZ","UV coords")
    for axis in (0,1):
        dot=make("ShaderNodeVectorMath","UV row"+str(axis))
        dot.operation="DOT_PRODUCT"
        tree.links.new(source,dot.inputs[0])
        shift=make("ShaderNodeMath","UV add"+str(axis))
        if shift.operation!="ADD":
            shift.operation="ADD"
        tree.links.new(dot.outputs["Value"],shift.inputs[0])
        tree.links.new(shift.outputs[0],coords.inputs[axis])
    tree.links.new(split.outputs[2],coords.inputs[2])
    tree.links.new(coords.outputs[0],uv.inputs["UV"])
    straight=_alpha_convert(tree,"Straight "+name,"To Straight",uv.outputs[0])
    convert=make("CompositorNodeConvertColorSpace","sRGB")
    _set_space(convert,bpy.data.colorspace.working_space,"sRGB")
    tree.links.new(straight.outputs[0],convert.inputs[0])
    tree.links.new(convert.outputs[0],node.inputs["Texture"])


def _stack_layer(tree, render, g, name, src, factor, *, isolated=False):
    node = _gradient_node(tree, name, src, g, factor, isolated=isolated)
    if g.paint == "IMAGE" and g.image and "UV" in render.outputs:
        _layer_texture(tree, render, g, name, node)
    return node.outputs[0]


def _replace_fill(tree, render, settings, nodes):
    """Change one layer in place. Only a populated UV fill needs extra nodes."""
    has_uv = "UV" in render.outputs
    for i, owner in enumerate((settings, *settings.items), -1):
        key = "Global" if i < 0 else str(i)
        for j, g in enumerate(owner.layers):
            name = f"Layer {key} {j}"
            node = nodes.get(PREFIX + name)
            if node is None or node.bl_idname != "CompositorNodeGroup" or not node.node_tree:
                return False
            # The current groups encode the shape after the blend mode. Check
            # the entire old signature before touching links or accepting a swap.
            group = node.node_tree.name.split()
            if len(group) < 4 or group[0] != "CF16" or "Texture" not in node.inputs:
                return False
            old_paint = group[2] if group[2] in {"IMAGE", "SOLID"} else "GRADIENT"
            image = nodes.get(PREFIX + "Image " + name)
            if old_paint == g.paint:
                if g.paint != "IMAGE" or not has_uv or (image.image if image else None) == g.image:
                    continue
            old_name = g.image.name if g.image else ""
            if old_paint == "IMAGE" and has_uv:
                old_name = image.image.name if image and image.image else ""
            previous = (owner, j, old_paint, old_name)
            if tree.get("cf_stack") != _stack_key(settings, render, previous_layer=previous):
                continue
            texture = node.inputs["Texture"]
            parts = [nodes.get(PREFIX + label + " " + name) for label in _UV_PARTS]
            if image is not None:
                if (any(part is None for part in parts) or not texture.is_linked
                        or texture.links[0].from_node != parts[-1]):
                    return False
                if g.paint == "IMAGE":
                    image.image = g.image
                else:
                    # Keep the datablock on the layer for a later switch back.
                    for part in reversed([image, *parts]):
                        tree.nodes.remove(part)
            elif texture.is_linked or any(part is not None for part in parts):
                return False
            elif g.paint == "IMAGE" and g.image and has_uv:
                _layer_texture(tree, render, g, name, node)
                for offset, added in enumerate(n for n in tree.nodes if n.name not in nodes):
                    added.parent = node.parent
                    added.location = (node.location.x + 220*offset, node.location.y - 340)
            return True
    return False


def _stack(tree,render,owner,key,src,factor=None):
    if not owner.layers:
        return src
    last=src
    isolated=owner.stack_mode!="PASS"
    if isolated:
        empty=tree.nodes.new("CompositorNodeSetAlpha")
        empty.name=PREFIX+"Empty "+key
        empty.inputs["Type"].default_value="Replace Alpha"
        empty.inputs["Alpha"].default_value=0
        tree.links.new(src,empty.inputs["Image"])
        last=empty.outputs[0]
    for i,g in enumerate(owner.layers):
        name="Layer %s %d"%(key,i)
        last = _stack_layer(tree, render, g, name, last, None if isolated else factor, isolated=isolated)
    if isolated:
        coverage=tree.nodes.new("CompositorNodeSeparateColor")
        coverage.name=PREFIX+"Coverage "+key
        tree.links.new(last,coverage.inputs[0])
        alpha=coverage.outputs["Alpha"]
        if factor is not None:
            alpha=_math(tree,"MULTIPLY",alpha,factor)
            alpha.node.name=PREFIX+"Coverage mask "+key
        # Keep the group blend inside its mask, including modes that change equal inputs.
        before=set(tree.nodes)
        blended=_blend(tree,owner.stack_mode,src,last)
        for j,n in enumerate(n for n in tree.nodes if n not in before):
            n.name=PREFIX+"Blend %s %d"%(key,j)
        last=blended
    mix,a,b,out=_mix(tree)
    mix.name=PREFIX+"Stack "+key
    tree.links.new(src,a)
    tree.links.new(last,b)
    if isolated:
        weight=_math(tree,"MULTIPLY",alpha,1.0)
        weight.node.name=PREFIX+"Weight "+key
        tree.links.new(weight,mix.inputs[0])
    return out


def _material_tint(owner):
    if not owner.layers or owner.stack_mode!="PASS" or not hasattr(owner,"mix_mode"):
        return None
    g=owner.layers[0]
    return g if g.tint_source and g.paint=="SOLID" and g.mode==("NORMAL" if owner.mix_mode=="RAW" else "COLOR") else None


def _sync_stack(nodes,owner,key,box,size,active=True):
    if not owner.layers:
        return
    # A zero Mix factor still schedules its B input (UVs, matte and fills).
    # Mute forwards the original A image. Keep links and masks intact, then
    # sync every layer on re-entry, including edits made while invisible.
    mix=nodes[PREFIX+"Stack "+key]
    if owner.stack_opacity==0:
        _mute(mix,True)
        return
    _sync_layers(nodes,owner,key,box,size,active)
    _mute(mix,False)


def _sync_layers(nodes,owner,key,box,size,active):
    global _writes
    any_on=False
    uv_sources = {}
    uv_links = None
    for i,g in enumerate(owner.layers):
        node=nodes[PREFIX+"Layer %s %d"%(key,i)]
        usable=g.paint!="IMAGE" or (g.image is not None and node.inputs["Texture"].is_linked)
        if usable and g.paint=="IMAGE":
            angle=math.radians(g.image_rotation)
            k=100.0/g.image_scale
            a,b=math.cos(angle)*k,math.sin(angle)*k
            center=(0.5+g.image_x/100,0.5+g.image_y/100)
            for axis,(x,y) in enumerate(((a,b),(-b,a))):
                suffix=str(axis)+" Layer %s %d"%(key,i)
                _put(nodes[PREFIX+"UV row"+suffix].inputs[1],(x,y,0.))
                _put(nodes[PREFIX+"UV add"+suffix].inputs[1],0.5-x*center[0]-y*center[1])
            # Share the coordinate image, not the sampled texture. Retain each
            # layer's own affine parameters so changing one can split the link.
            name = " Layer %s %d" % (key, i)
            coords = nodes[PREFIX+"UV coords"+name]
            mapping = nodes[PREFIX+"Map"+name]
            transform = tuple(value for axis in (0,1) for value in (
                *nodes[PREFIX+"UV row"+str(axis)+name].inputs[1].default_value,
                nodes[PREFIX+"UV add"+str(axis)+name].inputs[1].default_value))
            if active and g.enabled and g.opacity:
                coords = uv_sources.setdefault(transform, coords)
            socket = mapping.inputs["UV"]
            if uv_links is None:
                # Socket.links scans every link for every texture. Each map
                # has a distinct destination and is updated once per stack.
                uv_links = {link.to_socket: link.from_node for link in mapping.id_data.links
                            if link.to_socket.name == "UV"}
            if uv_links.get(socket) != coords:
                mapping.id_data.links.new(coords.outputs[0], socket)
                _writes += 1
        _sync_gradient(node,g,box,size,active and usable and not (i==0 and _material_tint(owner)),isolated=owner.stack_mode!="PASS")
        any_on |= not node.mute
    mix=nodes[PREFIX+"Stack "+key]
    weight=nodes.get(PREFIX+"Weight "+key)
    _put(weight.inputs[1] if weight else mix.inputs[0], owner.stack_opacity/100 if any_on else 0.0)


def _masked_adjust(tree,i,source,adjusted,factor,label):
    mix,a,b,result=_mix(tree)
    mix.name=PREFIX+label+" Mix %d"%i
    tree.links.new(factor,mix.inputs[0])
    tree.links.new(source,a)
    tree.links.new(adjusted,b)
    return result


def _levels_nodes(tree, source, owner, suffix=""):
    levels = _affine_node(tree, "Levels" + suffix, source)
    middle = tree.nodes.new("ShaderNodeGamma")
    middle.name = PREFIX + "Levels Middle" + suffix
    tree.links.new(levels.outputs[0], middle.inputs[0])
    curves = tree.nodes.new("CompositorNodeCurveRGB")
    curves.name = PREFIX + "Curves" + suffix
    put_curve(curves, owner.curves)
    if suffix and owner.curves:
        curves["cf_curve"] = owner.curves
    tree.links.new(middle.outputs[0], curves.inputs["Image"])
    return curves.outputs[0]


def rebuild(scene):
    """Build our nodes anew: the mask list decides how many there are."""
    if not is_on(scene):
        return
    tree = _prepare(scene)
    settings = scene.crypto_color
    if settings.light_pass:
        _selection_groups()
    keep_curve(scene)
    for node in _own(tree):
        tree.nodes.remove(node)
    existing = set(tree.nodes)
    render, output = _base_nodes(tree)
    source = _source(tree, render)
    frame = tree.nodes.new("NodeFrame")
    frame.name = FRAME
    frame.label = "CryptoFiner"

    picture_alpha = render.outputs["Alpha"]
    # Keep the branch ready but disconnected while off. Toggling two links
    # must not rebuild masks, curves and all object effects.
    glow, glow_alpha = _add_glare(tree, source, render)
    tree.pop("cf_light_stack", None)
    tree["cf_bloom_connected"] = _glowing(settings)
    if _glowing(settings):
        source, picture_alpha = glow, glow_alpha
    straight = _alpha_convert(tree, "Straight", "To Straight", source)
    # Alpha 1 all the way to «Alpha», which puts the render's back. In Blender 5.3 a soft
    # edge whose colour is out of gamut (a negative channel) came out of the view node
    # darkened by its alpha; opaque inside, 5.2 and 5.3 give the same picture.
    opaque = tree.nodes.new("CompositorNodeSetAlpha")
    opaque.name = PREFIX + "Opaque"
    opaque.inputs["Type"].default_value = "Replace Alpha"
    opaque.inputs["Alpha"].default_value = 1.0
    tree.links.new(straight.outputs[0], opaque.inputs["Image"])
    # The view node has no exposure of its own, the scene's moves here.
    scene_exposure = tree.nodes.new("CompositorNodeExposure")
    scene_exposure.name = PREFIX + "Scene Exposure"
    tree.links.new(opaque.outputs[0], scene_exposure.inputs["Image"])
    balance = tree.nodes.new("CompositorNodeColorBalance")
    balance.name = PREFIX + "White Balance"
    balance.inputs["Type"].default_value = "White Point"
    tree.links.new(scene_exposure.outputs[0], balance.inputs["Image"])
    exposure = tree.nodes.new("CompositorNodeExposure")
    exposure.name = PREFIX + "Exposure"
    tree.links.new(balance.outputs[0], exposure.inputs["Image"])
    last = exposure.outputs[0]

    factors = []
    for i, item in enumerate(settings.items):
        matte = tree.nodes.new("CompositorNodeCryptomatteV2")
        matte.name = PREFIX + "Matte %d" % i
        matte.label = item.name
        matte.source = "RENDER"
        matte.scene = scene
        try:
            matte.layer_name = "%s.%s" % (render.layer, settings.layer)
        except TypeError:  # that pass is off, the panel says so
            pass
        matte.matte_id = item.name
        tree.links.new(render.outputs["Image"], matte.inputs["Image"])
        # The matte already holds the pixel's transparency. Dividing it out gives
        # the object's share of what is visible; without that a soft edge on
        # transparent film gets half the colour and shows a grey outline.
        factor = _math(tree, "DIVIDE", matte.outputs["Matte"], render.outputs["Alpha"], clamp=True)
        factor.node.name = PREFIX + "Factor %d" % i
        blur=tree.nodes.new("CompositorNodeBlur")
        blur.name=PREFIX+"Feather %d"%i
        blur.inputs["Type"].default_value="Gaussian"
        tree.links.new(factor,blur.inputs["Image"])
        factor=blur.outputs["Image"]
        factors.append(factor)

        pre = tree.nodes.new("CompositorNodeGroup")
        pre.name = PREFIX + "Pre %d" % i
        pre.node_tree = _pre_group()
        pre.label = item.name
        tree.links.new(last, pre.inputs["Image"])
        tree.links.new(factor, pre.inputs["Factor"])
        raw = tree.nodes.new("CompositorNodeGroup")
        raw.name = PREFIX + "Raw %d" % i
        raw.node_tree = _raw_group()
        raw.label = item.name
        tree.links.new(pre.outputs[0], raw.inputs["Image"])
        tree.links.new(factor, raw.inputs["Factor"])
        wb=tree.nodes.new("CompositorNodeColorBalance")
        wb.name=PREFIX+"Balance %d"%i
        wb.inputs["Type"].default_value="White Point"
        tree.links.new(raw.outputs[0],wb.inputs["Image"])
        last=_masked_adjust(tree,i,raw.outputs[0],wb.outputs[0],factor,"Balance")

    # Colour, on light.
    hue = tree.nodes.new("CompositorNodeHueSat")
    hue.name = PREFIX + "Hue"
    tree.links.new(last, hue.inputs["Image"])
    last = hue.outputs[0]
    vignette = tree.nodes.new("CompositorNodeGroup")
    vignette.name = PREFIX + "Vignette"
    vignette.node_tree = _vignette_group()
    tree.links.new(last, vignette.inputs["Image"])
    last = vignette.outputs[0]

    # Tones, in log.
    last = _space_node(tree, "Log In", last).outputs[0]
    last = _affine_node(tree, "Log Scale", last).outputs[0]
    tones = _tones_node(tree, "Tones", last)
    tones.inputs["Factor"].default_value = 1.0
    last = tones.outputs[0]
    for i, item in enumerate(settings.items):
        adjusted = _levels_nodes(tree, last, item, f" {i}")
        last = _masked_adjust(tree, i, last, adjusted, factors[i], "Levels")
    last = _levels_nodes(tree, last, settings)
    contrast = _affine_node(tree, "Contrast", last)
    gamma = tree.nodes.new("ShaderNodeGamma")
    gamma.name = PREFIX + "Gamma"
    tree.links.new(contrast.outputs[0], gamma.inputs[0])
    last = _affine_node(tree, "Offset", gamma.outputs[0]).outputs[0]
    for i in range(len(settings.items)):
        tone = _tones_node(tree, "Tone %d" % i, last)
        tree.links.new(factors[i], tone.inputs["Factor"])
        local=_affine_node(tree,"Contrast %d"%i,tone.outputs[0])
        last=_masked_adjust(tree,i,tone.outputs[0],local.outputs[0],factors[i],"Contrast")
    last = _affine_node(tree, "Log Unscale", last).outputs[0]
    last = _space_node(tree, "Log Out", last).outputs[0]

    # What Photoshop does on the screen.
    last = _view_node(tree, "View", settings, last).outputs[0]
    for which in ("grad1", "grad2"):
        last = _gradient_node(tree, "Picture " + which, last, getattr(settings,which)).outputs[0]
    last=_stack(tree,render,settings,"Global",last)
    for i, item in enumerate(settings.items):
        post = tree.nodes.new("CompositorNodeGroup")
        post.name = PREFIX + "Post %d" % i
        post.node_tree = _post_group()
        post.label = item.name
        tree.links.new(last, post.inputs["Image"])
        tree.links.new(factors[i], post.inputs["Factor"])
        last = post.outputs[0]
        last = _gradient_node(tree, "Fill %d" % i, last, item.ramp, factors[i]).outputs[0]
        for which in ("grad1", "grad2"):
            last = _gradient_node(tree, "%s %d" % (which, i), last, getattr(item,which), factors[i]).outputs[0]

        last=_stack(tree,render,item,str(i),last,factors[i])
    coords=tree.nodes.new("CompositorNodeImageCoordinates")
    coords.name=PREFIX+"Grain Coordinates"
    tree.links.new(last,coords.inputs[0])
    noise=tree.nodes.new("ShaderNodeTexWhiteNoise")
    noise.name=PREFIX+"Grain Noise"
    tree.links.new(coords.outputs["Pixel"],noise.inputs["Vector"])
    grain,a,b,grain_out=_mix(tree,"OVERLAY")
    grain.name=PREFIX+"Grain"
    tree.links.new(noise.outputs["Value"],b)
    tree.links.new(last,a)
    last=grain_out
    tree["cf_stack"]=_stack_key(settings,render)
    tree["cf_graph_revision"] = GRAPH_REVISION
    clean = _view_node(tree, "Before", settings, scene_exposure.outputs[0])
    compare, a, b, out = _mix(tree)
    compare.name = PREFIX + "Compare"
    tree.links.new(last, a)
    tree.links.new(clean.outputs[0], b)
    scene_gamma = tree.nodes.new("ShaderNodeGamma")
    scene_gamma.name = PREFIX + "Scene Gamma"
    tree.links.new(out, scene_gamma.inputs[0])
    alpha = tree.nodes.new("CompositorNodeSetAlpha")
    alpha.name = PREFIX + "Alpha"
    alpha.inputs["Type"].default_value = "Replace Alpha"
    tree.links.new(scene_gamma.outputs[0], alpha.inputs["Image"])
    tree.links.new(picture_alpha, alpha.inputs["Alpha"])
    final = _alpha_convert(tree, "Premultiplied", "To Premultiplied", alpha.outputs[0])
    tree.links.new(final.outputs[0], output.inputs[0])

    _arrange(tree, frame, render, existing)
    sync(scene)


def _tones_node(tree, name, src):
    node = tree.nodes.new("CompositorNodeGroup")
    node.name = PREFIX + name
    node.node_tree = _tones_group()
    tree.links.new(src, node.inputs["Image"])
    return node


def _space_node(tree, name, src):
    """Into the log of the tones or back out of it; `sync` sets the spaces."""
    node = tree.nodes.new("CompositorNodeConvertColorSpace")
    node.name = PREFIX + name
    tree.links.new(src, node.inputs[0])
    return node


def _affine_node(tree, name, src):
    """value * scale + shift on every channel, both set by `_put_affine`."""
    node = tree.nodes.new("ShaderNodeVectorMath")
    node.name = PREFIX + name
    node.operation = "MULTIPLY_ADD"
    tree.links.new(src, node.inputs[0])
    return node


def _put_affine(node, scale, shift, active=True):
    _mute(node, not active or (abs(scale - 1.0) < 1e-6 and abs(shift) < 1e-6))
    if not node.mute:
        _put(node.inputs[1], (scale, scale, scale))
        _put(node.inputs[2], (shift, shift, shift))


def _log_space(settings):
    return LOG_AGX if settings.grade_view == "AgX" else LOG_OTHER


def _set_space(node, source, target):
    global _writes
    if (node.from_color_space, node.to_color_space) != (source, target):
        node.from_color_space, node.to_color_space = source, target
        _writes += 1


@lru_cache(maxsize=128)
def _curve_active(stored):
    """Match curve_is_flat without walking the compositor for each mask."""
    return bool(stored) and any(
        len(points) != 2 or any((round(x, 5), round(y, 5)) != (i, i)
                                for i, (x, y, _) in enumerate(points))
        for points in json.loads(stored))


def _tones_in_use(settings, *, curve_override=None, index=None):
    """Anything that works in log: without it the picture skips the trip there and back."""
    if (settings.g_highlights or settings.g_shadows or settings.g_whites or settings.g_blacks or settings.g_brightness
            or settings.g_contrast or settings.g_gamma != 1 or settings.g_offset or settings.level_black
            or settings.level_white != 100 or settings.level_middle != 1):
        return True
    if index is None and curve_override is not None:
        if _curve_active(curve_override):
            return True
    else:
        node = curve_node(settings.id_data)
        if node is not None and not curve_is_flat(node):
            return True
    for i, item in enumerate(settings.items):
        if not item.enabled:
            continue
        if (item.highlights or item.shadows or item.contrast or item.level_black
                or item.level_white != 100 or item.level_middle != 1
                or _curve_active(curve_override if i == index and curve_override is not None else item.curves)):
            return True
    return False


def _sync_log(nodes, settings):
    space, scale, shift = _log_space(settings)
    active = _tones_in_use(settings)
    for name in ("Log In", "Log Out"):
        _mute(nodes[PREFIX + name], not active)
    _set_space(nodes[PREFIX + "Log In"], "scene_linear", space)
    _set_space(nodes[PREFIX + "Log Out"], space, "scene_linear")
    _put_affine(nodes[PREFIX + "Log Scale"], scale, shift, active)
    _put_affine(nodes[PREFIX + "Log Unscale"], 1.0 / scale, -shift / scale, active)

    contrast = 2.0 ** (settings.g_contrast / 50.0)  # +50 doubles the steps around grey
    _put_affine(nodes[PREFIX + "Contrast"], contrast, GREY * (1.0 - contrast))
    gamma = nodes[PREFIX + "Gamma"]
    _put(gamma.inputs["Gamma"], 1.0 / settings.g_gamma)  # as in Photoshop: above 1 is lighter
    _mute(gamma, settings.g_gamma == 1)
    lift = settings.g_offset * LIFT  # black goes up, white stays
    _put_affine(nodes[PREFIX + "Offset"], 1.0 - lift, lift)


def _sync_tones(node, highlights, shadows, whites=0.0, blacks=0.0, middle=0.0, active=True):
    _mute(node, not active or not (highlights or shadows or whites or blacks or middle))
    if not node.mute:
        for name, value in (("Highlights", highlights), ("Shadows", shadows), ("Whites", whites), ("Blacks", blacks),
                            ("Midtones", middle)):
            _put(node.inputs[name], value / 100.0 * TONE_RANGE)


def _sync_vignette(node, settings):
    _mute(node, settings.vignette == 0)
    if not node.mute:
        amount = 1.0 + settings.vignette / 100.0
        _put(node.inputs["Tint"], (amount, amount, amount, 1.0))
        _put(node.inputs["Start"], settings.vignette_size / 100.0)
        _put(node.inputs["Reach"], 100.0 / settings.vignette_soft)


def _sync_levels(nodes, settings, index=None):
    """The black and white points are places in n, between AgX's black and white."""
    black, white = settings.level_black / 100.0, settings.level_white / 100.0
    scale = 1.0 / max(white - black, 0.01)
    suffix = "" if index is None else f" {index}"
    active = index is None or settings.enabled
    levels = nodes[PREFIX + "Levels" + suffix]
    _put_affine(levels, scale, -black * scale, active)
    middle = nodes[PREFIX + "Levels Middle" + suffix]
    _mute(middle, not active or settings.level_middle == 1)
    _put(middle.inputs["Gamma"], 1.0 / settings.level_middle)
    curves = nodes[PREFIX + "Curves" + suffix]
    if index is None:
        _mute(curves, curve_is_flat(curves))
        return
    # Mask settings can be replaced in bulk (recipe, rollback or reset).
    # Never copy a previous occupant's node back onto the new mask.
    stored = settings.curves
    if curves.get("cf_curve", "") != stored:
        global _writes
        put_curve(curves, stored)
        curves["cf_curve"] = stored
        curves.inputs["Factor"].default_value = 1.0
        _writes += 1
    _mute(curves, not active or not _curve_active(stored))
    _mute(nodes[PREFIX + "Levels Mix" + suffix], levels.mute and middle.mute and curves.mute)


def _linear(value):
    """A hex colour, as light: the sRGB curve undone."""
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _sync_glare(nodes, settings):
    global _writes
    glare = nodes[PREFIX + "Glare"]
    tree = glare.id_data
    enabled = _glowing(settings)
    if tree.get("cf_bloom_connected") != enabled:
        if enabled:
            source = nodes[PREFIX + "Glare Picture"].outputs[0]
            alpha = nodes[PREFIX + "Glare Alpha"].outputs[0]
        else:
            render = _base_nodes(tree)[0]
            source = glare.inputs["Image"].links[0].from_socket
            alpha = render.outputs["Alpha"]
        tree.links.new(source, nodes[PREFIX + "Straight"].inputs[0])
        tree.links.new(alpha, nodes[PREFIX + "Alpha"].inputs["Alpha"])
        tree["cf_bloom_connected"] = enabled
        _writes += 1
    if enabled:
        _put(glare.inputs["Threshold"], settings.glare_threshold)
        _put(glare.inputs["Strength"], settings.glare_strength / 100.0)
        _put(glare.inputs["Size"], settings.glare_size / 100.0)
        _put(glare.inputs["Saturation"], settings.glare_saturation / 100.0)
        _put(glare.inputs["Tint"], (*(_linear(c) for c in settings.glare_tint), 1.0))


def _arrange(tree, frame, render, existing):
    """Lay the chain out left to right, the mattes in a row below it."""
    x, y = render.location.x + 300, render.location.y
    mattes = 0
    for node in tree.nodes:
        if node not in existing and node != frame:
            node.parent = frame
            if " Matte " in node.name or " Factor " in node.name:
                node.location = (x + mattes * 90, y - 500)
                mattes += 1
            else:
                node.location = (x, y)
                x += 220


def _temperature_inputs(node):
    temperature = [s for s in node.inputs if s.name == "Temperature"]
    tint = [s for s in node.inputs if s.name == "Tint"]
    return temperature[0], tint[0]


def sync(scene, removed=(), *, moved=None):
    """Synchronize sliders and supported stack edits; rebuild other topology changes."""
    global _writes
    tree = tree_of(scene)
    if tree is None or not is_on(scene):
        return
    settings = scene.crypto_color
    # RNA name lookup walks the collection. Index once per sync, never across
    # rebuild/undo, so edits do not repeatedly scan thousands of nodes.
    nodes = {n.name: n for n in tree.nodes}
    wanted = ["grad2 %d" % i for i in range(len(settings.items))] + ["Tone %d" % i for i in range(len(settings.items))]
    wanted += ["Balance %d"%i for i in range(len(settings.items))]
    wanted += ["Fill %d" % i for i in range(len(settings.items))]
    wanted += [f"{name} {i}" for i in range(len(settings.items))
               for name in ("Levels", "Levels Middle", "Curves", "Levels Mix")]
    wanted += ["Grain","Exposure", "Compare", "Picture grad2", "Tones", "Curves", "Vignette", "Log Out"]
    if _legacy_vibrance(nodes) or any(PREFIX + name not in nodes for name in wanted) or any(PREFIX + name not in nodes for name in ("Glare", "Glare Picture", "Glare Alpha", "Straight", "Alpha")):
        rebuild(scene)
        return

    render = _base_nodes(tree)[0]
    signature = _stack_key(settings, render)
    if tree.get("cf_stack") != signature:
        appended = False
        if moved:
            changed=_move_fill(tree,render,settings,nodes,moved)
        elif removed:
            changed=_remove_fills(tree,render,settings,nodes,removed)
        else:
            appended = _append_fill(tree,render,settings,nodes)
            changed = appended or _replace_fill(tree,render,settings,nodes)
        if not changed:
            rebuild(scene)
            return
        _writes += 1
        tree["cf_stack"] = signature
        if not appended:
            nodes = {n.name: n for n in tree.nodes}

    scene_exposure = nodes[PREFIX + "Scene Exposure"]
    _put(scene_exposure.inputs["Exposure"], settings.scene_exposure)
    _mute(scene_exposure, settings.scene_exposure == 0)
    scene_gamma = nodes[PREFIX + "Scene Gamma"]
    _put(scene_gamma.inputs["Gamma"], 1.0 / settings.scene_gamma)
    _mute(scene_gamma, settings.scene_gamma == 1)

    balance = nodes[PREFIX + "White Balance"]
    temperature, tint = _temperature_inputs(balance)
    # A higher source white point makes the picture warmer.
    _put(temperature, 6500.0 + settings.g_temperature * 30.0)
    _put(tint, 10.0 - settings.g_tint * 0.5)
    _mute(balance, settings.g_temperature == 0 and settings.g_tint == 0)
    _put(nodes[PREFIX + "Exposure"].inputs["Exposure"], settings.g_exposure)

    for name in ("View", "Before"):
        _set_view(nodes[PREFIX + name], settings)
    for node in _raw_group().nodes:
        if node.bl_idname == "CompositorNodeConvertToDisplay":
            _set_view(node, settings)
    _sync_tones(nodes[PREFIX + "Tones"], settings.g_highlights, settings.g_shadows, settings.g_whites, settings.g_blacks,
                settings.g_brightness)
    _sync_levels(nodes, settings)
    _sync_log(nodes, settings)
    _sync_vignette(nodes[PREFIX + "Vignette"], settings)
    _sync_glare(nodes, settings)
    _sync_lighting(tree, nodes, render, settings)
    hue = nodes[PREFIX + "Hue"]
    _put(hue.inputs["Hue"], 0.5 + settings.g_hue)
    _put(hue.inputs["Saturation"], settings.g_saturation)
    _mute(hue, settings.g_hue == 0 and settings.g_saturation == 1)
    size = (scene.render.resolution_x, scene.render.resolution_y)
    for which in ("grad1", "grad2"):
        _sync_gradient(nodes[PREFIX + "Picture " + which], getattr(settings, which), (0.0, 0.0, 1.0, 1.0), size)

    _sync_stack(nodes,settings,"Global",(0,0,1,1),size)
    for i, item in enumerate(settings.items):
        _sync_levels(nodes, item, i)
        wb=nodes[PREFIX+"Balance %d"%i]
        temperature,tint=_temperature_inputs(wb)
        _put(temperature,6500.+item.temperature*30.)
        _put(tint,10.-item.tint*.5)
        _mute(wb,not item.enabled or not (item.temperature or item.tint))
        _mute(nodes[PREFIX+"Balance Mix %d"%i],wb.mute)
        local=nodes[PREFIX+"Contrast %d"%i]
        scale=2.**(item.contrast/50.)
        _put_affine(local,scale,GREY*(1.-scale),item.enabled)
        _mute(nodes[PREFIX+"Contrast Mix %d"%i],local.mute)
        blur=nodes[PREFIX+"Feather %d"%i]
        _mute(blur,item.feather<=0)
        _put(blur.inputs["Size"],(item.feather,item.feather))
        _sync_stack(nodes,item,str(i),item.bbox,size,item.enabled)
        _sync_tones(nodes[PREFIX + "Tone %d" % i], item.highlights, item.shadows, active=item.enabled)
        pre = nodes[PREFIX + "Pre %d" % i]
        _put(pre.inputs["Exposure"], item.exposure)
        _mute(pre, not item.enabled or item.exposure == 0)
        ramp = item.fill_type == "GRADIENT"
        _sync_gradient(nodes[PREFIX + "Fill %d" % i], item.ramp, item.bbox, size,
                       active=item.enabled and ramp, fill=True)
        tint=_material_tint(item)
        amount = 0.0 if ramp else item.fill
        if tint:amount=tint.opacity*item.stack_opacity/100 if tint.enabled else 0.0
        idle = not item.enabled or (amount == 0 and item.hue == 0 and item.saturation == 1)
        in_raw = item.mix_mode == "RAW"
        gain = 2.0 ** settings.scene_exposure  # the picture has it already at this point
        raw = nodes[PREFIX + "Raw %d" % i]
        _put(raw.inputs["Typical"], (*(c * gain for c in item.typical), 1.0))
        _mute(raw, idle or not in_raw or max(item.typical) <= 0)  # no typical colour before a read
        post = nodes[PREFIX + "Post %d" % i]
        _mute(post, idle or in_raw)
        for node in (raw, post):
            _put(node.inputs["Hue"], 0.5 + item.hue)
            _put(node.inputs["Saturation"], item.saturation)
            _put(node.inputs["Brand"], (*(tint.color_a if tint else item.color), 1.0))
            _put(node.inputs["Amount"], amount / 100.0)
        _put(post.inputs["Keep"], item.keep_light / 100.0)
        _put(post.inputs["Neutral"], (*item.neutral, 1.0))
        for which in ("grad1", "grad2"):
            _sync_gradient(nodes[PREFIX + "%s %d" % (which, i)], getattr(item, which), item.bbox, size, item.enabled)

    grain=nodes[PREFIX+"Grain"]
    _put(grain.inputs[0],settings.grain/100.)
    _mute(grain,settings.grain==0.)
    compare = nodes[PREFIX + "Compare"]
    _put(compare.inputs[0], 1.0)
    _mute(compare, not settings.compare)  # muted, the clean branch isn't computed at all


def set_viewports(mode):
    """With the scene on Raw a 3D view shows the bare render, unless it runs the
    compositor too: then it is in AgX like the picture. All workspaces at once."""
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type == "VIEW_3D":
                    space.shading.use_compositor = mode


def _viewport_mode():
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type == "VIEW_3D":
                    return space.shading.use_compositor
    return "DISABLED"


# A new value cancels the picture being computed. During a drag every step did,
# and no picture finished until the mouse stopped. So a step waits for the running
# picture and only the latest value goes on.
# The compositor job usually starts in 15 ms. 5.2 took 140 at worst; 5.3 builds its
# shaders first and took 525 on a real scene the first time a node came on.
WAIT_FOR_START = 0.8 if EFFECTS else 0.25
STUCK = 3.0
_compositing = {"running": False, "since": 0.0, "due": 0.0, "waiting": None, "started": 0, "finished": 0}
_warming=False
_warm_tick=None


def _free():
    now = time.perf_counter()
    if _compositing["running"]:
        if now - _compositing["since"] <= STUCK or bpy.app.is_job_running("COMPOSITE"):
            return False
        # A dropped post/cancel callback must also retire the stale generation.
        # Otherwise busy() and the released preview can wait indefinitely.
        _composite_ended()
    return now >= _compositing["due"]


def _apply_fill_edit(scene, path):
    """Sync one existing stack for continuous fill controls, including UV.
    Structural changes and lighting tint remain on the complete sync path.
    """
    tree = tree_of(scene)
    settings = scene.crypto_color
    local = path[0] == "mask"
    if tree is None or (local and not 0 <= path[1] < len(settings.items)):
        return sync(scene)
    owner = settings.items[path[1]] if local else settings
    if local and _material_tint(owner):
        return sync(scene)
    render, output = _base_nodes(tree)
    if render is None or output is None or tree.get("cf_stack") != _stack_key(settings, render):
        return sync(scene)
    key = str(path[1]) if local else "Global"
    nodes = {n.name:n for n in tree.nodes}
    if PREFIX+"Stack "+key not in nodes or any(PREFIX+f"Layer {key} {j}" not in nodes for j in range(len(owner.layers))):
        return sync(scene)
    box = owner.bbox if local else (0,0,1,1)
    size = (scene.render.resolution_x,scene.render.resolution_y)
    try:
        _sync_stack(nodes,owner,key,box,size,owner.enabled if local else True)
    except (KeyError, AttributeError):
        return rebuild(scene)


def _apply_edit(scene, handle):
    """Resolve RNA and current node references after undo."""
    if handle is None or not is_on(scene):
        return sync(scene)
    if handle[0] in {"light", "curve"}:
        # Resolve fresh RNA references after undo. Mixed requests are
        # coalesced into a full sync by request().
        tree = tree_of(scene)
        if tree is None or tree.get("cf_graph_revision") != GRAPH_REVISION:
            return sync(scene)
        settings = scene.crypto_color
        render, output = _base_nodes(tree)
        if render is None or output is None or tree.get("cf_stack") != _stack_key(settings, render):
            return sync(scene)
        nodes = {node.name: node for node in tree.nodes}
        if handle[0] == "curve":
            i = handle[1]
            if not 0 <= i < len(settings.items):
                return sync(scene)
            shared = ("Log In", "Log Out", "Log Scale", "Log Unscale", "Contrast", "Gamma", "Offset", "Curves")
            local = ("Levels", "Levels Middle", "Curves", "Levels Mix")
            if (FRAME not in nodes or any(PREFIX + name not in nodes for name in shared)
                    or any(PREFIX + f"{name} {i}" not in nodes for name in local)):
                return sync(scene)
            _sync_levels(nodes, settings.items[i], i)
            return _sync_log(nodes, settings)
        if (FRAME not in nodes or any(PREFIX + name not in nodes for name in
                ("Glare", "Glare Add", "Straight")) or
                any(PREFIX + f"Factor {i}" not in nodes for i in range(len(settings.items)))):
            return sync(scene)
        return _sync_lighting(tree, nodes, render, settings)
    if handle[0] == "fill":
        return _apply_fill_edit(scene,handle[1:])
    if handle[0] == "delete":
        return sync(scene,handle[1:])
    if handle[0] == "move":
        return sync(scene,moved=handle[1:])
    settings = scene.crypto_color
    tree = tree_of(scene)
    local = handle[0] == "mask"
    if tree is None or (local and not 0 <= handle[1] < len(settings.items)):
        return sync(scene)
    owner = settings.items[handle[1]] if local else settings
    slot = handle[-1]
    if slot.startswith("layer:"):
        index = int(slot[6:])
        if not 0 <= index < len(owner.layers):
            return sync(scene)
        gradient = owner.layers[index]
        name = f"Layer {handle[1] if local else 'Global'} {index}"
    elif slot in ("grad1", "grad2") or (local and slot == "ramp"):
        gradient = getattr(owner, slot)
        label = "Fill" if slot == "ramp" else slot
        name = f"{label} {handle[1]}" if local else f"Picture {label}"
    else:
        return sync(scene)
    node = tree.nodes.get(PREFIX + name)
    if node is None or node.mute or gradient.paint != "GRADIENT":
        return sync(scene)
    box = owner.bbox if local else (0, 0, 1, 1)
    size = (scene.render.resolution_x, scene.render.resolution_y)
    _sync_geometry(node, gradient, box, size)


def _send(scene, handle=None):
    before = _writes
    _apply_edit(scene, handle)
    if _writes != before:  # nothing changed, nothing will start
        _compositing["due"] = time.perf_counter() + WAIT_FOR_START
        if EFFECTS:
            _settle_later(scene)


# Blender 5.3 now and then composites the tree as it was before the last change and
# keeps that picture until the next one: on the real scene 6 changes of 48. One more
# composite once all is quiet brings the change in (0 of 48), and costs one picture
# after a drag, not one per step. Updating the depsgraph right after a change only
# halved it.
_settle = {"scene": None}


def _settle_later(scene):
    if _settle["scene"] is None:
        bpy.app.timers.register(_settle_tick, first_interval=0.05)
    _settle["scene"] = scene.name


def _settle_tick():
    if _compositing["waiting"] is not None or not _free():
        return 0.05
    scene = bpy.data.scenes.get(_settle["scene"] or "")
    _settle["scene"] = None
    tree = tree_of(scene) if scene is not None else None
    if tree is not None and is_on(scene) and PREFIX + "Exposure" in tree.nodes:
        _refresh(tree.nodes, scene.crypto_color)
        _compositing["due"] = time.perf_counter() + WAIT_FOR_START
    return None


def busy():
    """A picture is on its way: whatever needs the finished one waits for this."""
    state = _compositing
    return (state["waiting"] is not None or not _free()
            or _settle["scene"] is not None or _warming)


def _pump():
    if _compositing["waiting"] is None:
        return None
    if not _free():
        return 0.005
    scene = bpy.data.scenes.get(_compositing["waiting"])
    _compositing["waiting"] = None
    handle = _compositing.pop("handle", None)
    if scene:
        _send(scene, handle)
    return None


_warmed = False


def warm_up(scene):
    """The first Raw colour of a session waits over half a second for its shaders. Do
    that wait once, right after a render, when nobody has touched anything yet: a mask
    comes on with no colour, which changes nothing on the picture, then goes off."""
    global _warmed,_warming,_warm_tick
    if _warmed or bpy.app.background or not is_on(scene) or tree_of(scene) is None:
        return
    nodes = tree_of(scene).nodes
    settings = scene.crypto_color
    for i, item in enumerate(settings.items):
        raw = nodes.get(PREFIX + "Raw %d" % i)
        if raw is None or not raw.mute:
            _warmed = raw is not None  # it is in use already
            continue
        if item.fill == 0 and 0 < max(item.typical) < RAW_LIMIT:
            break
    else:
        return
    _warmed = True
    _warming=True
    name, index = scene.name, i
    state = {"since": None, "seen": 0}

    def done():
        global _warming,_warm_tick
        _warming=False
        _warm_tick=None
        return None

    def tick():
        try:
            target = bpy.data.scenes.get(name)
            if target is None or not is_on(target):
                return done()
            idle = not _compositing["running"] and _compositing["waiting"] is None and _free()
            if state["since"] is None:
                if not idle:
                    return 0.05
                tree = tree_of(target)
                node = tree.nodes.get(PREFIX + "Raw %d" % index) if tree is not None else None
                if node is None or not node.mute or target.crypto_color.items[index].fill != 0:
                    return done()
                state["since"], state["seen"] = time.perf_counter(), _compositing["started"]
                node.mute = False
                return 0.05
            waited = time.perf_counter() - state["since"]
            if (_compositing["started"] == state["seen"] or not idle) and waited < 2 * STUCK:
                return 0.05
            before=_writes
            sync(target)
            if _writes!=before:
                _compositing["due"]=time.perf_counter()+WAIT_FOR_START
            return done()
        except Exception:
            done()
            raise

    _warm_tick=tick
    bpy.app.timers.register(tick, first_interval=0.05)


def request_fill(scene, path):
    request(scene, ("fill", *path))


def request_handle(scene, path):
    request(scene, tuple(path) if path else None)


def request(scene, handle=None):
    """The sliders changed: bring the nodes up to date as soon as that won't
    throw away a picture in the works."""
    if bpy.app.background:
        _apply_edit(scene, handle)
    elif _compositing["waiting"] is None and _free():
        _send(scene, handle)
    elif _compositing["waiting"] is None:
        _compositing["waiting"] = scene.name
        _compositing["handle"] = handle
        bpy.app.timers.register(_pump, first_interval=0.005)
    elif handle and handle[0]=="delete" and (_compositing.get("handle") or (None,))[0]=="delete":
        _compositing["handle"]+=handle[1:]
    elif _compositing.get("handle") != handle:
        # A second control or structural edit needs all dependent sockets.
        _compositing["handle"] = None


@persistent
def _composite_started(*_):
    _compositing["running"] = True
    _compositing["since"] = time.perf_counter()
    _compositing["due"] = 0.0
    _compositing["started"] += 1


@persistent
def _composite_ended(*_):
    _compositing["running"] = False
    _compositing["finished"] += 1


HANDLERS = ((bpy.app.handlers.composite_pre, _composite_started),
            (bpy.app.handlers.composite_post, _composite_ended),
            (bpy.app.handlers.composite_cancel, _composite_ended))


def _new_tree(scene):
    """A node tree of our own. In 5.3 it is an effect at the end of the stack, so it
    takes the picture as the user's effects left it, the way the Group Output's old
    input did in 5.2."""
    if EFFECTS:
        # Removing an effect leaves the tree orphaned. Removing the tree
        # leaves an empty slot. Reuse either when ownership is unambiguous.
        orphans = [g for g in bpy.data.node_groups if not g.users and not g.library
                   and _generated_effect(g)
                   and any(n.bl_idname == "CompositorNodeRLayers" and n.scene == scene
                           for n in g.nodes)]
        tree = orphans[0] if orphans else None
        if tree is None:
            tree = bpy.data.node_groups.new(EFFECT_NAME, "CompositorNodeTree")
            tree[EFFECT_KEY] = True
        slot = scene.compositor_effects.get(scene.get(SLOT_KEY, ""))
        if slot is None or slot.node_group is not None:
            slot = scene.compositor_effects.new(EFFECT_NAME)
        slot.node_group = tree
        scene[SLOT_KEY] = slot.name
    else:
        tree = bpy.data.node_groups.new(EFFECT_NAME, "CompositorNodeTree")
        scene.compositing_node_group = tree
    tree[CREATED_KEY] = True
    return tree


def _prepare(scene):
    """Our tree with its Render Layers (masks and alpha) and Group Output."""
    tree = tree_of(scene) or _new_tree(scene)
    if EFFECTS and tree.get(EFFECT_KEY):
        if not any(s.item_type == "SOCKET" and s.in_out == "INPUT" for s in tree.interface.items_tree):
            tree.interface.new_socket("Image", in_out="INPUT", socket_type="NodeSocketColor")
        source = next((n for n in tree.nodes if n.bl_idname == "NodeGroupInput"), None)
        if source is None:
            source = tree.nodes.new("NodeGroupInput")
        if SOURCE_KEY not in tree or tree.get(SOURCE_KEY)[0] not in tree.nodes:
            tree[SOURCE_KEY] = [source.name, source.outputs[0].name]
    render, output = _base_nodes(tree)
    if render is None:
        render = tree.nodes.new("CompositorNodeRLayers")
        render.scene = scene
    if output is None:
        output = tree.nodes.new("NodeGroupOutput")
    if not any(s.item_type == "SOCKET" and s.in_out == "OUTPUT" for s in tree.interface.items_tree):
        tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    if SOURCE_KEY not in tree:
        links = output.inputs[0].links
        src = links[0].from_socket if links else render.outputs["Image"]
        tree[SOURCE_KEY] = [src.node.name, src.name]
    return tree


def _strip(tree):
    """Our nodes out of a tree that is not ours alone: its chain feeds the output again."""
    for node in _own(tree):
        tree.nodes.remove(node)
    render, output = _base_nodes(tree)
    if render and output:
        tree.links.new(_source(tree, render), output.inputs[0])
    tree.pop("cf_bloom_connected", None)
    tree.pop("cf_light_stack", None)
    tree.pop(SOURCE_KEY, None)


def _drop(scene, tree):
    """Our own tree goes, with its effect in 5.3."""
    if EFFECTS:
        for effect in [e for e in scene.compositor_effects if e.node_group == tree]:
            scene.compositor_effects.remove(effect)
        if tree.get(EFFECT_KEY):
            scene.pop(SLOT_KEY, None)
    else:
        scene.compositing_node_group = None
    if not tree.users:
        bpy.data.node_groups.remove(tree)


def migrate(scene):
    """A file graded before 5.3 opens with our nodes inside the effect Blender made of
    its scene node tree. They move into an effect of our own: the curve, the only
    setting that lives in a node, is kept first. True when something moved."""
    if not EFFECTS:
        return False
    old = [e.node_group for e in scene.compositor_effects
           if e.node_group is not None and not e.node_group.get(EFFECT_KEY)
           and (e.node_group.get(CREATED_KEY) or
                (SOURCE_KEY in e.node_group and _own(e.node_group)))]
    if not old:
        return False
    for tree in old:
        node = tree.nodes.get(PREFIX + "Curves")
        if node is not None:
            scene.crypto_color.curves = json.dumps(_curve_points(node))
        if tree.get(CREATED_KEY):
            _drop(scene, tree)
        else:
            _strip(tree)
    if is_on(scene):
        _prepare(scene)
        rebuild(scene)
    return True


def migrate_fills(scene):
    from . import ops
    if not is_on(scene):return
    changed=False
    for it in scene.crypto_color.items:
        changed |= ops.migrate_fill(it)
    if changed:sync(scene)


def migrate_all(*, refresh=False):
    lighting = False
    for scene in bpy.data.scenes:
        if not scene.is_editable:
            continue
        # Older files have no initialization flag. Only adopt an existing
        # CryptoFiner graph or a suspended grade with its saved device.
        settings = scene.crypto_color
        if not settings.is_property_set("grade_initialized") and (
                tree_of(scene) is not None or
                (settings.scene_device and scene.view_settings.view_transform == "Raw")):
            settings.grade_initialized = True
        migrate(scene)
        if not is_on(scene):
            continue
        lighting |= settings.light_pass
        tree = tree_of(scene)
        if tree is not None:
            if EFFECTS and scene.get(SLOT_KEY) != _effect(scene).name:
                scene[SLOT_KEY] = _effect(scene).name
            _remove_old_luma(tree)
        if (tree is None or refresh or tree.get("cf_graph_revision") != GRAPH_REVISION
                or None in _base_nodes(tree)
                or (EFFECTS and not any(n.bl_idname == "NodeGroupInput" for n in tree.nodes))
                or _legacy_vibrance(n.name for n in tree.nodes)):
            rebuild(scene)
        else:
            sync(scene)
        migrate_fills(scene)
    # Neutral lighting has no live rule instances yet. Keep the validated
    # helpers prepared by rebuild, or prime them for an existing saved tree.
    _collect_unused_groups(keep=_selection_groups() if lighting else ())


def _generated_effect(tree):
    """Only complete, local CryptoFiner graphs without extra artist nodes."""
    if (tree.bl_idname != "CompositorNodeTree" or tree.library or tree.override_library
            or not tree.get(EFFECT_KEY) or not tree.get(CREATED_KEY)
            or not (tree.name == EFFECT_NAME or
                    (tree.name.startswith(EFFECT_NAME + ".") and tree.name[len(EFFECT_NAME)+1:].isdigit()))):
        return False
    render, output = _base_nodes(tree)
    inputs = [node for node in tree.nodes if node.bl_idname == "NodeGroupInput"]
    owned = set(_own(tree))
    if not owned or not render or not output or len(inputs) != 1:
        return False
    return all(node in owned or node in (render, output, inputs[0]) for node in tree.nodes)


def _collect_unused_groups(*, keep=()):
    # A parent holds references to its helper groups. Remove parents first.
    # Run only on enable, load and disable, never during an interactive edit.
    for tree in list(bpy.data.node_groups):
        if not tree.users and not tree.use_fake_user and not tree.asset_data and _generated_effect(tree):
            bpy.data.node_groups.remove(tree, do_unlink=False)
    for group in list(bpy.data.node_groups):
        if (group.get(GROUP_KEY) == group.name and group not in keep and not group.users and not group.library
                and not group.override_library and not group.use_fake_user and not group.asset_data):
            bpy.data.node_groups.remove(group, do_unlink=False)


@persistent
def _on_load(*_):
    global _warming,_warm_tick
    _warming=False
    _warm_tick=None
    migrate_all()


def _on_enable():
    migrate_all(refresh=True)
    # An existing Render Result survives disabling the extension. Rebuild
    # the transient mask map even if no Image Editor is currently drawing.
    scene = bpy.context.scene
    if not bpy.app.background and scene and is_on(scene):
        from . import ops
        ops.read_if_missing(scene)


def suspend():
    """Disable removes our graph. Re-enable rebuilds from persistent settings."""
    for scene in bpy.data.scenes:
        if not scene.is_editable or not is_on(scene):
            continue
        tree=tree_of(scene)
        if tree is None:
            continue
        keep_curve(scene)
        owned=set(_own(tree))
        render,output=_base_nodes(tree)
        base={render,output}
        if EFFECTS and tree.get(EFFECT_KEY):
            base.update(n for n in tree.nodes if n.bl_idname=="NodeGroupInput")
        if tree.get(CREATED_KEY) and all(n in owned or n in base for n in tree.nodes):
            _drop(scene,tree)
        else:
            _strip(tree)
    _collect_unused_groups()


def register():
    for handlers, fn in HANDLERS:
        handlers.append(fn)
    bpy.app.handlers.load_post.append(_on_load)
    # Installed or turned on over an open file; props register immediately after us.
    bpy.app.timers.register(_on_enable, first_interval=0.1)


def unregister():
    global _warming,_warm_tick
    if _warm_tick is not None and bpy.app.timers.is_registered(_warm_tick):
        bpy.app.timers.unregister(_warm_tick)
    _warming=False
    _warm_tick=None
    if bpy.app.timers.is_registered(_on_enable):
        bpy.app.timers.unregister(_on_enable)
    bpy.app.handlers.load_post.remove(_on_load)
    for handlers, fn in HANDLERS:
        handlers.remove(fn)


def enter(scene):
    """Initialize the compositor once, using ACES 2.0 for default Blender scenes."""
    if is_on(scene):
        return
    settings = scene.crypto_color
    view = scene.view_settings
    if view.view_transform != "Raw":
        convert_agx = view.view_transform == "AgX"
        if view.view_transform in {i.identifier for i in settings.bl_rna.properties["grade_view"].enum_items}:
            settings.grade_view = "ACES 2.0" if convert_agx else view.view_transform
        settings.grade_look = "None" if convert_agx else view.look
        settings.scene_exposure = view.exposure
        settings.scene_gamma = view.gamma
    settings.scene_device = scene.render.compositor_device
    # With another scene in this mode the 3D views are already ours.
    other = next((s for s in bpy.data.scenes if s != scene and is_on(s)), None)
    settings.scene_viewports = other.crypto_color.scene_viewports if other else _viewport_mode()
    set_viewports("ALWAYS")
    view.view_transform = "Raw"
    view.look = "None"
    view.exposure = 0.0  # applied after the compositor, where it would break the chain
    view.gamma = 1.0
    scene.render.use_compositing = True
    scene.render.compositor_device = "GPU"  # about 4x faster with a dozen masks

    _prepare(scene)
    settings.grade_initialized = True
    migrate_fills(scene)
    rebuild(scene)
