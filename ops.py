import os
from pathlib import Path
from contextlib import contextmanager
import re
import struct
import tempfile
import threading
import time
from typing import NamedTuple

import sys
import bpy
from . import icons
import numpy as np
from . import native, managed_files
from bpy.app.handlers import persistent
from mathutils import Color

from . import colorspace, crypto, grade, gradient_mask, light_mix, photoshop, props

PASS_PROPS = {"CryptoObject": "use_pass_cryptomatte_object",
              "CryptoMaterial": "use_pass_cryptomatte_material",
              "CryptoAsset": "use_pass_cryptomatte_asset"}
GROUP_NAME = "Blender Colors"
MASK_GROUP = "Blender Masks"
ACES2_VIEW = "ACES 2.0"
ACESCG = "ACEScg"


_current_renders = {}
_unsaved_session = os.urandom(16).hex()


def working_path(settings):
    """Keep foreign drive paths in the scene, but never create them under / on macOS."""
    path = settings.out_dir or "//CryptoFiner/"
    if sys.platform == "darwin" and re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", path):
        return "//CryptoFiner/"
    return path


def working_root(settings, project=None):
    project = bpy.data.filepath if project is None else project
    path = working_path(settings)
    if path.startswith("//"):
        if not project:
            return os.path.join(tempfile.gettempdir(), "CryptoFiner", "Unsaved")
        return os.path.abspath(os.path.join(os.path.dirname(project), path[2:]))
    return os.path.abspath(bpy.path.abspath(path))


def out_dir(settings):
    """Resolve the scene's published render without allocating a folder on redraw."""
    root = working_root(settings)
    return _current_renders.get((root, settings.id_data.session_uid),
                                os.path.join(root, "Current"))


def _photoshop_dir(settings):
    parent = managed_files.working_folder(working_root(settings), "Photoshop")
    return str(managed_files._allocate(parent, "Job"))


def _photoshop_inputs(folder, data):
    """Keep asynchronous Photoshop imports independent of future mask reads."""
    folder = Path(folder)
    beauty = Path(data["beauty"])
    if beauty.parent != folder:
        target = folder / beauty.name
        managed_files._copy_new(target, beauty)
        data["beauty"] = target.as_posix()
    for i, item in enumerate(data["items"]):
        source = Path(item["mask"])
        target = folder / f"{i:03d}-{source.name}"
        managed_files._copy_new(target, source)
        item["mask"] = target.as_posix()


def working_protected(exclude=None):
    """Snapshot Blender references before handing paths to a filesystem worker."""
    paths = {Path(bpy.path.abspath(image.filepath, library=image.library)).parent
             for image in bpy.data.images if image.filepath}
    for scene in bpy.data.scenes:
        if scene != exclude:
            paths.update(Path(bpy.path.abspath(item.mask_file, library=scene.library)).parent
                         for item in scene.crypto_color.items if item.mask_file)
    return frozenset(paths)


def working_owner(settings):
    scene = settings.id_data
    scope = ((bpy.data.filepath, scene.name) if bpy.data.filepath else
             (_unsaved_session, scene.session_uid))
    return managed_files._journal_key(scope, Path(working_root(settings)))


def storage_snapshot(root, protected, owner):
    return managed_files.working_size(root), managed_files.render_preview(root, protected, owner)


class _RenderFiles:
    """An incomplete or superseded read cannot replace the last usable render."""
    def __init__(self, settings):
        self.root = working_root(settings)
        self.folder = managed_files.new_render(self.root)
        self.files = {}
        self.published = False

    def write(self, name, writer):
        path = self.folder / name
        if os.path.lexists(path):
            raise FileExistsError(path)
        try:
            writer(str(path))
        except Exception:
            # A failed Blender encoder can leave a partial EXR behind.
            try:
                stamp = managed_files._identity(path)
                if stamp:
                    self.files[path] = stamp
            except OSError:
                pass
            raise
        stamp = managed_files._identity(path)
        if not stamp or not stamp[2]:
            raise OSError("Invalid render file")
        self.files[path] = stamp
        return str(path)

    def discard(self):
        if not self.published:
            for path, stamp in self.files.items():
                try:
                    if managed_files._identity(path) == stamp:
                        path.unlink()
                except OSError:
                    pass
            try:
                self.folder.rmdir()
            except OSError:
                pass

    def publish(self, scene):
        self.published = True
        _current_renders[self.root, scene.session_uid] = str(self.folder)
        _temporary_render.clear()
        if not bpy.data.filepath and working_path(scene.crypto_color).startswith("//"):
            _temporary_render.update(self.files)
        try:
            managed_files.publish_render(working_owner(scene.crypto_color), self.folder, self.files,
                                         scene.crypto_color.previous_count, working_protected())
        except OSError as exc:
            print("CryptoFiner render retention deferred:", exc)


def photoshop_path(context):
    from . import updates
    if updates.pending:
        return updates.pending[0]
    addon = context.preferences.addons.get(__package__)
    return addon.preferences.photoshop_path if addon else ""


_psd_builds = {}


def run_in_photoshop(context, jsx, what, *, build=None):
    """Start the script and pop up whatever error Photoshop or COM reports."""
    job = photoshop.run(jsx, photoshop_path(context))
    if build:
        uid = context.scene.session_uid
        folder, choices = build
        deadline = time.monotonic() + 300
        _psd_builds[uid] = tick_id = object()
        context.scene.crypto_color.psd_path = ""

    def tick():
        if not job.done and (not build or time.monotonic() < deadline):
            return 0.5
        if build:
            if _psd_builds.get(uid) is not tick_id:
                folder.cleanup()
                return None
            try:
                result = (Path(folder.name) / "saved.txt").read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeError):
                result = ""
            if not job.error and result not in choices and time.monotonic() < deadline:
                return 0.5
            _psd_builds.pop(uid, None)
            folder.cleanup()
            scene = next((s for s in bpy.data.scenes if s.session_uid == uid), None)
            if scene is None:
                return None
            if not job.error:
                if result in choices and os.path.isfile(choices[result]):
                    scene.crypto_color.psd_path = choices[result]
                else:
                    job.error = "Could not confirm the saved PSD. Updates are disabled."
        text = job.error or job.result
        if text:
            print("Crypto Color Bridge:", what, text)
            wm = bpy.context.window_manager

            def draw(menu, _ctx):
                for line in text.splitlines()[:8]:
                    menu.layout.label(text=line, icon_value=icons.value("ERROR" if job.error else "INFO"))

            if wm.windows:
                with bpy.context.temp_override(window=wm.windows[0]):
                    wm.popup_menu(draw, title="Photoshop: " + what)
        return None

    bpy.app.timers.register(tick, first_interval=0.5)


@contextmanager
def _image_format(scene):
    """Apply encoder settings only during the write, never in the browser."""
    s = scene.render.image_settings
    keys = ("media_type", "file_format", "color_mode", "color_depth", "exr_codec", "compression",
            "quality", "tiff_codec", "color_management")
    saved = {k: getattr(s, k) for k in keys if hasattr(s, k)}
    try:
        # Use the grading view regardless of the scene's file output override.
        if hasattr(s, "color_management"):
            s.color_management = "FOLLOW_SCENE"
        yield s
    finally:
        for k, v in saved.items():
            try:
                setattr(s, k, v)
            except (TypeError, AttributeError):
                pass


def _save_render(image, scene, path, kind, packed=True, *, fast=False):
    """Keep the internal mask, preview and Photoshop encoders independent of Save."""
    with _image_format(scene) as s:
        if kind == "EXR":
            if hasattr(s, "media_type"):  # Blender 5+
                s.media_type = "MULTI_LAYER_IMAGE"
            s.file_format = "OPEN_EXR_MULTILAYER"
            s.color_depth = "32"  # Cryptomatte ids break in half float
            s.exr_codec = "ZIP"
        else:  # 16-bit PNG through the scene's view transform
            if hasattr(s, "media_type"):
                s.media_type = "IMAGE"
            s.file_format = "PNG"
            s.color_mode = "RGBA"
            s.color_depth = "16"
            if not packed:
                s.compression = 0
            elif fast:
                s.compression = min(s.compression, 10)
        image.save_render(path, scene=scene)


def _write_acescct_beauty(path, combined):
    """Premultiplied scene-linear RGBA -> 16-bit ACEScct PNG with straight alpha."""
    alpha = combined[..., 3:4]
    rgb = np.where(alpha > 1e-6, combined[..., :3] / np.maximum(alpha, 1e-6), 0.0)
    img = np.concatenate([colorspace.to_acescct(rgb), np.clip(alpha, 0.0, 1.0)], axis=-1)
    crypto.write_png(path, crypto.quantize(img, 16))


def _call(op, owner):
    """Run another of our operators from inside one. Blender raises the inner
    operator's error report as RuntimeError, which would pop up as a traceback;
    pass it on as the outer operator's own report instead."""
    try:
        return op()
    except RuntimeError as e:
        owner.report({"ERROR"}, str(e).replace("Error: ", "", 1).strip())
        return {"CANCELLED"}


def _layer_label(layer):
    items = props.CCB_Settings.bl_rna.properties["layer"].enum_items
    return "«%s»" % (items[layer].name if layer in items else layer)


def _missing_layer_text(e,scene=None):
    want = _layer_label(e.wanted)
    if scene and e.wanted in PASS_PROPS:
        layer=grade.view_layer(scene,bpy.context.view_layer)
        if getattr(layer,PASS_PROPS[e.wanted]):
            return "Render missing "+want.strip("«»")+" Cryptomatte. Press F12 to refresh."
    if not e.found:
        return "Enable the %s pass and render again (F12)" % want
    return ("Missing %s masks. Available passes: %s. Select one or enable %s and render again"
            % (want, ", ".join(_layer_label(f) for f in e.found), want))


def _fallback_names(layer):
    if layer == "CryptoMaterial":
        return [m.name for m in bpy.data.materials]
    if layer == "CryptoAsset":
        return [o.name for o in bpy.data.objects if o.parent is None]
    return [o.name for o in bpy.data.objects]


def _keywords(rule):
    words = [k.strip().lower() for k in rule.keywords.split(",") if k.strip()]
    return words


MATERIAL_MATCH = 0.1  # OKLab ΔE: a material colour this close to a rule colour means that colour


def pick_rule(settings, item, render_range, rule_range):
    """The rule for one mask, by the strongest hint available:
    1. a keyword in its name; 2. glow (Emission in its material);
    3. its material's Base Color close to a rule colour (brand colours are
    usually set right there); 4. its colour in the render, within tolerance."""
    name = item.name.lower()
    for rule in settings.rules:
        if any(k in name for k in _keywords(rule)):
            return rule
    if item.glow:
        for rule in settings.rules:
            if rule.glow:
                return rule
    if item.has_material:
        rule = min(settings.rules, key=lambda r: crypto.oklab_distance(item.material, r.source))
        if crypto.oklab_distance(item.material, rule.source) <= MATERIAL_MATCH:
            return rule
    best, best_d = None, None
    for rule in settings.rules:
        d = crypto.match_distance(item.source, rule.source, render_range, rule_range)
        if best_d is None or d < best_d:
            best, best_d = rule, d
    if best and (settings.tolerance <= 0 or best_d <= settings.tolerance):
        return best
    return None


last_unmatched=set()

def match_rules(settings, items=None):
    """Give masks the target colours of their rules (see pick_rule)."""
    last_unmatched.clear()
    if not settings.rules:
        return 0
    if items is None:
        items = settings.items
    # Grey objects and grey rules are compared by lightness within the frame.
    render_range = crypto.lightness_range(
        [tuple(it.source) for it in settings.items if not crypto.is_colour(it.source, render=True)])
    rule_range = crypto.lightness_range(
        [tuple(r.source) for r in settings.rules if not crypto.is_colour(r.source, render=False)])
    changed = 0
    with props.mute_updates():
        for it in items:
            rule = pick_rule(settings, it, render_range, rule_range)
            if not rule:last_unmatched.add(it.name)
            if rule:
                migrate_fill(it)
                it.color = rule.target
                it.fill = 100.0
                changed += 1
    grade.sync(settings.id_data)
    return changed


def _emits(material):
    """True if the material glows: an Emission shader, or a Principled BSDF
    with emission strength and a non-black (or textured) emission colour."""
    tree = material and material.node_tree
    if not tree:
        return False
    for node in tree.nodes:
        if node.type == "EMISSION" and node.outputs[0].is_linked:
            return True
        if node.type == "BSDF_PRINCIPLED":
            strength = node.inputs.get("Emission Strength")
            color = node.inputs.get("Emission Color") or node.inputs.get("Emission")
            if strength and color and (strength.is_linked or strength.default_value > 0):
                if color.is_linked or max(color.default_value[:3]) > 0:
                    return True
    return False


DEFAULT_BASE = (0.8, 0.8, 0.8)  # Principled BSDF default: colour was never set


def _base_color(material):
    """Display hex colour of a material's Base Color as Blender's picker shows
    it, or None when it is textured, default or there is no such input."""
    tree = material and material.node_tree
    if not tree:
        return None
    for node in tree.nodes:
        sock = None
        if node.type == "BSDF_PRINCIPLED":
            sock = node.inputs.get("Base Color")
        elif node.type == "BSDF_DIFFUSE":
            sock = node.inputs.get("Color")
        if sock is None or sock.is_linked or not node.outputs[0].is_linked:
            continue
        rgb = tuple(sock.default_value[:3])
        if all(abs(a - b) < 1e-4 for a, b in zip(rgb, DEFAULT_BASE)):
            return None
        return tuple(Color(rgb).from_scene_linear_to_srgb())
    return None


def _main_material(objects):
    """The material covering the most polygons of these objects."""
    counts = {}
    for ob in objects:
        slots = [s.material for s in getattr(ob, "material_slots", [])]
        if not slots:
            continue
        if ob.type == "MESH" and len(slots) > 1 and ob.data.polygons:
            idx = np.empty(len(ob.data.polygons), dtype=np.int32)
            ob.data.polygons.foreach_get("material_index", idx)
            for i, n in enumerate(np.bincount(idx, minlength=len(slots))[:len(slots)]):
                if slots[i]:
                    counts[slots[i]] = counts.get(slots[i], 0) + int(n)
        elif slots[0]:
            counts[slots[0]] = counts.get(slots[0], 0) + max(len(getattr(ob.data, "polygons", [])), 1)
    return max(counts, key=counts.get) if counts else None


def material_colors(layer):
    """{Cryptomatte name: display colour of its main material's Base Color}."""
    if layer == "CryptoMaterial":
        pairs = ((m.name, m) for m in bpy.data.materials)
    elif layer == "CryptoAsset":
        pairs = ((o.name, _main_material([o] + list(o.children_recursive)))
                 for o in bpy.data.objects if o.parent is None)
    else:
        pairs = ((o.name, _main_material([o])) for o in bpy.data.objects)
    out = {}
    for name, mat in pairs:
        color = _base_color(mat)
        if color is not None:
            out[name] = color
    return out


def glowing_names(layer):
    """Names (as Cryptomatte stores them) of objects/materials that glow."""
    if layer == "CryptoMaterial":
        return {m.name for m in bpy.data.materials if _emits(m)}
    glowing = {o for o in bpy.data.objects
               if any(_emits(slot.material) for slot in getattr(o, "material_slots", []))}
    if layer == "CryptoAsset":  # an asset glows if any object in its hierarchy does
        return {o.name for o in bpy.data.objects if o.parent is None
                and (o in glowing or any(c in glowing for c in o.children_recursive))}
    return {o.name for o in glowing}


def ps_color(display_rgb):
    """Fill colour for Photoshop: the fills sit above the view LUT, on the
    display image, so the hex goes in exactly as written in the guide."""
    return [round(min(max(float(x), 0.0), 1.0) * 255.0, 3) for x in display_rgb]


def _load_display(path):
    """Display-referred RGBA from a PNG Blender saved through the view, top row first."""
    img = bpy.data.images.load(path, check_existing=False)
    try:
        img.colorspace_settings.name = "Non-Color"  # stored display values as is
        w, h = img.size
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape(h, w, 4)[::-1]
    finally:
        bpy.data.images.remove(img)


def script_items(settings):
    masks_written()
    return [{"name": it.name, "mask": bpy.path.abspath(it.mask_file).replace("\\", "/"),
             "color": ps_color(it.color),
             "enabled": bool(it.enabled)}
            for it in settings.items]


_LIGHT_FLAGS = {"Diffuse Direct": "use_pass_diffuse_direct", "Diffuse Indirect": "use_pass_diffuse_indirect",
                "Diffuse Color": "use_pass_diffuse_color", "Glossy Direct": "use_pass_glossy_direct",
                "Glossy Indirect": "use_pass_glossy_indirect", "Glossy Color": "use_pass_glossy_color",
                "Emission": "use_pass_emit",
                "Transmission Direct": "use_pass_transmission_direct",
                "Transmission Indirect": "use_pass_transmission_indirect",
                "Transmission Color": "use_pass_transmission_color"}
_BASE_FLAGS = {"Combined": "use_pass_combined", **PASS_PROPS, "UV": "use_pass_uv"}
_PASS_FLAGS = {**_BASE_FLAGS, **_LIGHT_FLAGS}
_render_config = None
_pass_data = None


def _needs_uv(settings):
    # No image fill is possible with just Blender's render and viewer buffers.
    # Bound this check even when a project contains thousands of textures.
    images = bpy.data.images
    if len(images) <= 2 and all(im.type in {"RENDER_RESULT", "COMPOSITING"} for im in images):
        return False
    def uses_image(owner):
        return any(g.enabled and g.paint == "IMAGE" and g.image for g in owner.layers)
    return uses_image(settings) or any(item.enabled and uses_image(item) for item in settings.items)


def _pass_requirements(context, uv=False, *, missing_only=False):
    """Combined supplies the image, the selected matte supplies mask IDs.
    Only image fills sample UV. Other matte types and lighting are optional."""
    scene, layer = context.scene, context.view_layer
    settings = scene.crypto_color
    required = ["Combined", settings.layer]
    if scene.render.engine not in {"CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"}:
        return (), "Unsupported engine: " + scene.render.engine
    check_uv = not missing_only or not getattr(layer, "use_pass_uv", False)
    if uv or (check_uv and _needs_uv(settings)):
        required.append("UV")
    if _wants_lighting(scene):
        required.extend(_LIGHT_FLAGS)
    for kind in required:
        if kind not in _PASS_FLAGS or not hasattr(layer, _PASS_FLAGS[kind]):
            return (), kind + " unavailable on this engine"
    return required, ""


def missing_passes(context, *, offer_uv=False):
    required, _ = _pass_requirements(context, missing_only=True)
    missing = [kind.removeprefix("Crypto") for kind in required
               if not getattr(context.view_layer, _PASS_FLAGS[kind])]
    # Offer UV alongside a missing matte so the first render is ready for
    # Image Fill. UV alone remains optional until a fill actually needs it.
    if (offer_uv and "UV" not in missing and not getattr(context.view_layer, "use_pass_uv", True)
            and context.scene.crypto_color.layer.removeprefix("Crypto") in missing):
        missing.append("UV")
    return missing


def _pass_source(scene):
    image = bpy.data.images.get("Render Result")
    return (scene.session_uid, scene.render.engine, scene.frame_current,
            image.session_uid if image else None, image.render_slots.active_index if image else None)


def pass_status(context):
    """Viewport preflight. Never save a render or schedule a read from draw."""
    scene, layer = context.scene, context.view_layer
    # When UV is already enabled, inspect fills only if source evidence
    # actually lacks UV. The common complete-render draw stays constant time.
    uv_name = layer.name + ".UV"
    uv_absent = any(record is not None and uv_name not in record[1]
                    for record in (_render_config, _pass_data))
    required, problem = _pass_requirements(context, missing_only=not uv_absent)
    if problem:
        return "UNSUPPORTED", problem
    missing = [k.removeprefix("Crypto") for k in required if not getattr(layer, _PASS_FLAGS[k])]
    if missing:
        return "MISSING", "Missing: " + " + ".join(missing)
    if not layer.use:
        return "UNKNOWN", "View Layer disabled"
    if rendering():
        return "UNKNOWN", "Rendering…"
    source_layer = grade.view_layer(scene, layer)
    if source_layer != layer:
        return "UNKNOWN", "Editor uses " + source_layer.name
    image = bpy.data.images.get("Render Result")
    source = _pass_source(scene)
    if (_render_failed or image is None or
            (not image.has_data and (_pass_data is None or _pass_data[0] != source))):
        return "UNKNOWN", "Configured · No render data"
    if _render_config is not None:
        origin, configured = _render_config
        if origin != source:
            return "STALE", "Source changed · Re-render required"
        if any(layer.name + "." + k not in configured for k in required):
            return "STALE", "Re-render required"
    if _pass_data is None:
        return "UNKNOWN", "Configured · Pass data unverified"
    origin, available = _pass_data
    if origin != source or any(layer.name + "." + k not in available for k in required):
        return "STALE", "Re-render required"
    return "READY", "Required passes available"


def _enable_flags(layer, properties):
    changed = False
    for prop in properties:
        if not getattr(layer, prop):
            setattr(layer, prop, True)
            changed = True
    if changed:
        layer.update_render_passes()
    return changed


def enable_required(context, all_types=False, *, uv=False):
    required, problem = _pass_requirements(context, uv)
    if problem or rendering():
        return False
    layer = context.view_layer
    if all_types and not all(hasattr(layer, prop) for prop in _BASE_FLAGS.values()):
        return False
    legacy = all_types and not layer.ccb_all_passes
    if legacy:
        # Explicit legacy opt-in only. Keep the RNA toggle's restoration state.
        layer.ccb_all_passes = True
    changed = _enable_flags(layer, (_PASS_FLAGS[kind] for kind in required))
    if (changed or legacy) and pass_status(context)[0]!="READY":
        context.scene.crypto_color.status = NO_RENDER
    return True


class CCB_OT_enable_passes(bpy.types.Operator):
    bl_idname = "crypto_color.enable_passes"
    bl_label = "Enable Required Passes"
    bl_description = "Enable Combined, the selected Cryptomatte type and UV for image fills"
    bl_options = {"REGISTER", "UNDO"}
    include_uv: bpy.props.BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        if not enable_required(context, uv=self.include_uv):
            self.report({"WARNING"}, pass_status(context)[1])
            return {"CANCELLED"}
        # The editor owns the render prompt. Restoring a checkbox can make
        # the current render usable immediately, without a new F12.
        if pass_status(context)[0] != "READY":
            self.report({"INFO"}, "Render passes enabled")
        return {"FINISHED"}


def _set_exr_format(fmt):
    """Multilayer EXR, 32-bit float, lossless ZIP, written in ACEScg."""
    if hasattr(fmt, "media_type"):
        fmt.media_type = "MULTI_LAYER_IMAGE"
    fmt.file_format = "OPEN_EXR_MULTILAYER"
    fmt.color_mode = "RGBA"
    fmt.color_depth = "32"  # Cryptomatte ids break in half float
    fmt.exr_codec = "ZIP"  # lossless; DWAA/DWAB would also corrupt the ids
    if hasattr(fmt, "linear_colorspace_settings"):
        fmt.color_management = "OVERRIDE"
        fmt.linear_colorspace_settings.name = ACESCG


def _exr_ok(fmt):
    ok = (fmt.file_format == "OPEN_EXR_MULTILAYER" and fmt.color_depth == "32"
          and fmt.exr_codec in ("ZIP", "ZIPS", "NONE", "PIZ", "RLE"))
    if ok and hasattr(fmt, "linear_colorspace_settings"):
        ok = (fmt.linear_colorspace_settings.name == ACESCG if fmt.color_management == "OVERRIDE"
              else bpy.data.colorspace.working_space == ACESCG)
    return ok


def scene_checks(context):
    """[(label, ok)] for everything the ACES 2.0 setup would change."""
    scene = context.scene
    settings = scene.crypto_color
    v = scene.view_settings
    checks = []
    if hasattr(bpy.data, "colorspace"):
        checks.append(("ACEScg Working Space", bpy.data.colorspace.working_space == ACESCG))
    checks.append(("ACES 2.0 without a look", v.view_transform == ACES2_VIEW and v.look == "None"))
    checks.append(("Multilayer EXR, 32-bit ZIP, ACEScg", _exr_ok(scene.render.image_settings)))
    nodes = grade.file_output_nodes(scene)
    if nodes:
        checks.append(("Apply to File Output nodes (%d)" % len(nodes), all(_exr_ok(n.format) for n in nodes)))
    checks.append(("Cryptomatte Pass", bool(getattr(context.view_layer, PASS_PROPS[settings.layer]))))
    return checks


class CCB_OT_setup_aces(bpy.types.Operator):
    bl_idname = "crypto_color.setup_aces"
    bl_label = "Configure ACES 2.0"
    bl_description = ("Set ACEScg, ACES 2.0, multilayer EXR, File Output nodes and Cryptomatte")
    bl_options = {"REGISTER", "UNDO"}

    working_space: bpy.props.BoolProperty(
        name="ACEScg Working Space", default=True,
        description="Convert materials and lights to ACEScg to preserve their appearance")
    view: bpy.props.BoolProperty(name="ACES 2.0 View Transform", default=True)
    output: bpy.props.BoolProperty(name="Render to EXR", default=True)
    file_nodes: bpy.props.BoolProperty(name="Compositor File Output Nodes", default=True)
    crypto: bpy.props.BoolProperty(name="Enable Cryptomatte", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        # Same order as scene_checks: each toggle next to what it would fix.
        names = (["working_space"] if hasattr(bpy.data, "colorspace") else []) + ["view", "output"]
        names += (["file_nodes"] if grade.file_output_nodes(context.scene) else []) + ["crypto"]
        col = self.layout.column()
        for name, (label, ok) in zip(names, scene_checks(context)):
            row = col.row()
            row.prop(self, name, text=label)
            row.label(text="", icon_value=icons.value("CHECKMARK" if ok else "ERROR"))

    def execute(self, context):
        scene = context.scene
        done, failed = [], []
        if self.working_space and hasattr(bpy.data, "colorspace"):
            if bpy.data.colorspace.working_space != ACESCG:
                bpy.ops.wm.set_working_color_space(working_space=ACESCG)
                (done if bpy.data.colorspace.working_space == ACESCG else failed).append("ACEScg")
        if self.view:
            try:
                scene.view_settings.view_transform = ACES2_VIEW
                scene.view_settings.look = "None"
                done.append("ACES 2.0")
            except TypeError:
                failed.append("ACES 2.0 requires Blender 5.0 or later")
        if self.output:
            _set_exr_format(scene.render.image_settings)
            done.append("EXR")
        if self.file_nodes:
            for node in grade.file_output_nodes(scene):
                _set_exr_format(node.format)
                node.save_as_render = False  # keep EXR data scene-linear
                done.append(node.name)
        if self.crypto:
            (done if enable_required(context) else failed).append("Cryptomatte")
        scene.crypto_color.color_mode = "ACES"
        if failed:
            self.report({"WARNING"}, "Failed to set %s" % ", ".join(failed))
        else:
            self.report({"INFO"}, "Applied %s. Render again (F12)" % ", ".join(done))
        return {"FINISHED"}


NO_RENDER = "Press F12 to render"
last_saved = ""


# The scenes with a render in memory. has_data alone won't do: it goes off for a
# moment each time the compositor writes a picture, but never comes on without a render.
_rendered = set()
_read_started = set()  # scenes whose render doesn't need a read from the panel


# From 5.3 on, a change after F12 is composited into the viewer image, and only while
# an Image Editor shows it; the Render Result keeps the picture of the render itself.
LIVE_IN_VIEWER = bpy.app.version >= (5, 3, 0)


def viewer_image():
    """By type: its name may be translated."""
    return next((i for i in bpy.data.images if i.type == "COMPOSITING"), None)


def graded_image():
    """The picture with the grade as it is now: what to save, send or measure."""
    if LIVE_IN_VIEWER:
        viewer = viewer_image()
        if viewer is not None and viewer.has_data:
            return viewer
    return bpy.data.images.get("Render Result")


def _make_viewer(scene):
    """Blender 5.3 makes the viewer for a render that ran our effect, or for a Viewer
    node. Before the first grade there is none, and nothing composites
    until an editor shows one: a Viewer node, removed at once, leaves it behind."""
    tree = grade.tree_of(scene)
    if tree is not None:
        tree.nodes.remove(tree.nodes.new("CompositorNodeViewer"))
    return viewer_image()


def show_live(scene):
    """After F12 the render window shows the Render Result, which no longer follows
    the sliders: show the viewer in its place."""
    if not LIVE_IN_VIEWER:
        return
    viewer = viewer_image() or _make_viewer(scene)
    if viewer is None:
        return
    for window in bpy.context.window_manager.windows:
        if window.scene != scene:
            continue
        for area in window.screen.areas:
            space = area.spaces.active
            if area.type == "IMAGE_EDITOR" and space.image is not None and space.image.type == "RENDER_RESULT":
                space.image = viewer


def has_render(scene):
    if scene.name not in _rendered:
        image = bpy.data.images.get("Render Result")
        if image is None or not image.has_data:
            return False
        _rendered.add(scene.name)
    return True


def no_render(scene):
    """Nothing to colour yet: a file doesn't keep its render, so after opening one
    the masks are listed and the sliders move, but the picture is empty."""
    return not has_render(scene) and not bpy.app.is_job_running("RENDER")


def export_folder(scene):
    """Keep the destination of a finished image independent of the working files."""
    saved = scene.crypto_color.export_dir
    if saved and os.path.isdir(bpy.path.abspath(saved)):
        return bpy.path.abspath(saved)
    if bpy.data.filepath:
        return os.path.join(os.path.dirname(bpy.data.filepath), "Exports")
    return os.path.expanduser("~")


def _graded_path(scene):
    folder = export_folder(scene)
    stem = _render_stem() + time.strftime("_%H%M%S")
    path = os.path.join(folder, stem + ".png")
    suffix = 2
    while os.path.lexists(path):
        path = os.path.join(folder, f"{stem} {suffix}.png")
        suffix += 1
    return path


def _render_stem():
    return os.path.splitext(bpy.path.basename(bpy.data.filepath))[0] or "render"


def _output_display(scene, image):
    """Private, straight RGBA after Blender's view transform, before BG Override."""
    with managed_files.Scratch("copy") as directory:
        path = os.path.join(directory, "graded.png")
        _save_render(image, scene, path, "PNG16", packed=False)
        return _load_display(path)


# A finished frame has one image, irrespective of how many passes were captured.
EXPORT_EXTENSIONS = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "TIFF": ".tif",
                     "OPEN_EXR": ".exr", "HDR": ".hdr", "TARGA": ".tga", "BMP": ".bmp"}
LINEAR_FORMATS = {"OPEN_EXR", "HDR"}


def export_path(path, file_format):
    stem, suffix = os.path.splitext(path)
    ext = EXPORT_EXTENSIONS[file_format]
    if suffix.lower() == ext or (file_format, suffix.lower()) in {("JPEG", ".jpeg"), ("TIFF", ".tiff")}:
        return path
    if suffix.lower() in EXPORT_EXTENSIONS.values() or suffix.lower() in {".jpeg", ".tiff"}:
        path = stem
    return path + ext


def _encode_image(scene, image, path, options):
    with _image_format(scene) as settings:
        if hasattr(settings, "media_type"):
            settings.media_type = "IMAGE"
        settings.file_format = options.file_format
        settings.color_mode = options.color_mode
        settings.color_depth = options.color_depth
        if options.file_format == "PNG":
            settings.compression = options.compression
        elif options.file_format in {"JPEG", "WEBP"}:
            settings.quality = options.quality
        elif options.file_format == "TIFF":
            settings.tiff_codec = options.tiff_codec
        elif options.file_format == "OPEN_EXR":
            settings.exr_codec = options.exr_codec
        image.save_render(path, scene=scene)


def _save_output(scene, image, path, options=None):
    from . import output
    if not output.active(scene):
        if options is None:
            return _save_render(image, scene, path, "PNG16", fast=True)
        return _encode_image(scene, image, path, options)
    if options and options.file_format in LINEAR_FORMATS:
        if not options.omit_background:
            raise ValueError("Confirm saving without BG Override for a scene-linear file")
        return _encode_image(scene, image, path, options)
    rgba = _output_display(scene, image)
    output.composite(rgba, scene.ccb_preview)
    if options is None:
        return crypto.write_png(path, crypto.quantize(rgba, 16))
    # The display transform has already run. Blender's float buffer stores
    # associated alpha from the bottom row up, including for straight PNGs.
    h, w = rgba.shape[:2]
    buf = bpy.data.images.new("CryptoFiner Export", width=w, height=h, alpha=True, float_buffer=True)
    try:
        buf.colorspace_settings.name = "Non-Color"
        buf.alpha_mode = "PREMUL"
        rgba[..., :3] *= rgba[..., 3:]
        buf.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).ravel())
        _encode_image(scene, buf, path, options)
    finally:
        bpy.data.images.remove(buf)


def save_graded(scene, filepath, options=None):
    global last_saved
    result = graded_image()
    if result is None or not result.has_data:
        raise ValueError("Render first (F12)")
    path = bpy.path.abspath(filepath) if filepath else _graded_path(scene)
    path = export_path(path, options.file_format if options else "PNG")
    root = Path(working_root(scene.crypto_color)).resolve()
    destination = Path(path).resolve()
    if any(destination.is_relative_to(root / part) for part in ("Current", "Previous", "Photoshop")):
        raise ValueError("Choose a folder outside CryptoFiner's working files")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _save_output(scene, result, path, options)
    last_saved = path
    scene.crypto_color.export_dir = os.path.dirname(path)
    return path


class CCB_OT_save_graded(bpy.types.Operator):
    bl_idname = "crypto_color.save_graded"
    bl_label = "Save"
    bl_description = "Save the graded image as a PNG"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})

    def execute(self, context):
        try:
            path = save_graded(context.scene, self.filepath)
        except (RuntimeError, OSError, TypeError, ValueError, MemoryError) as e:
            self.report({"ERROR"}, "Save failed: %s" % e)
            return {"CANCELLED"}
        self.report({"INFO"}, "Saved %s" % path)
        return {"FINISHED"}


MASK_VALUES = ("feather", "fill_type", "color", "enabled", "fill", "mix_mode", "keep_light", "exposure", "hue", "saturation",
               "highlights", "shadows", "vibrance", "temperature", "contrast", "tint", "level_black", "level_white",
               "level_middle", "curves", *grade.LIGHT_FIELDS)


GRADIENT_VALUES = ("pos_a","pos_b","image_x","image_y","image_scale","image_rotation","paint", "label", "enabled", "color_a", "color_b", "alpha_a", "alpha_b", "kind", "mode", "opacity", "angle",
                   "scale", "offset")


def _values(owner, names):
    return {k: tuple(getattr(owner, k)) if "color" in k or k == "offset" else getattr(owner, k) for k in names}


def gradient_values(gradient):
    values = _values(gradient, GRADIENT_VALUES)
    if gradient.image:
        values["image_name"] = gradient.image.name
        values["image_path"] = _image_path(gradient.image)
    values["stops"] = [{"color": tuple(s.color), "alpha": s.alpha, "position": s.position} for s in gradient.stops]
    return values


def stack_values(owner):
    return dict(layers=[gradient_values(g) for g in owner.layers],
                stack_mode=owner.stack_mode, stack_opacity=owner.stack_opacity,
                layer_index=owner.layer_index)


def _mask_values(item):
    from . import selection_colors
    values = _values(item, MASK_VALUES)
    values["selections"] = [dict(_values(rule, selection_colors.FIELDS[2:]),
                                 source_color=tuple(rule.source_color), replacement=tuple(rule.replacement))
                            for rule in item.selections]
    values["selection_index"] = item.selection_index
    values.update(stack_values(item))
    for name in ("ramp", "grad1", "grad2"):
        values[name] = gradient_values(getattr(item, name))
    return values


def _image_path(image):
    return bpy.path.abspath(image.filepath, library=image.library) if image.filepath else ""


def _gradient_image(name, path):
    image = bpy.data.images.get(name) if name else None
    if not path:
        return image
    path = os.path.normpath(bpy.path.abspath(path))
    if image and os.path.normcase(os.path.normpath(_image_path(image))) == os.path.normcase(path):
        return image
    if os.path.isfile(path):
        return bpy.data.images.load(path, check_existing=True)
    return None


def _retire_tint(values):
    """Old scene layers and preset dictionaries use the same stored keys."""
    if "tint_source" not in values:
        return
    if values["tint_source"] and values.get("label") == "Material tint":
        values["label"] = ""
    del values["tint_source"]


def _set_gradient(gradient, values):
    values = dict(values)
    _retire_tint(values)
    name, path = values.pop("image_name", ""), values.pop("image_path", "")
    gradient.image = _gradient_image(name, path)
    values.setdefault("pos_a",0.0)
    values.setdefault("pos_b",100.0)
    stops = values.pop("stops", ())
    if "fade" in values:  # a recipe from before the points: its end went see-through by this much
        values["alpha_b"] = 100.0 - values.pop("fade")
    for key, value in values.items():
        setattr(gradient, key, value)
    gradient.stops.clear()
    for point in stops[:grade.MAX_STOPS]:
        stop = gradient.stops.add()
        stop.color, stop.alpha, stop.position = point["color"], point["alpha"], point["position"]


def _set_mask_values(item, values):
    from . import selection_colors
    for key, value in values.items():
        if key == "selections":
            item.selections.clear()
            for data in value[:selection_colors.LIMIT]:
                rule = item.selections.add()
                for field in selection_colors.FIELDS:
                    setattr(rule, field, data[field])
            continue
        if key == "layers":
            item.layers.clear()
            for data in value:
                _set_gradient(item.layers.add(),data)
        elif key in ("ramp", "grad1", "grad2"):
            _set_gradient(getattr(item, key), value)
        else:
            setattr(item, key, value)


def migrate_fill(item):
    """Move a legacy gradient into the stack without disturbing rule colors."""
    if item.fill_type != "GRADIENT":
        return False
    with props.mute_updates():
        g=item.layers.add()
        _set_gradient(g,gradient_values(item.ramp))
        g.paint="GRADIENT"
        g.label="Gradient"
        g.enabled=True
        item.layers.move(len(item.layers)-1,0)
        if len(item.layers)>1:item.layer_index+=1
        item.fill_type="SOLID"
        item.fill=0
        return True


def _typical_colors(mask, combined, display):
    """A mask's usual colour in scene light and off grey on display values. The
    median doesn't follow light of another colour falling on a part of it."""
    if (native.lib and combined.shape == display.shape == mask.shape + (4,)
            and combined.dtype == display.dtype == mask.dtype == np.float32):
        m, raw, rgb = map(native.array, (mask, combined, display))
        out = np.empty(6, np.float32)
        if native.lib.typical(m.ctypes.data, raw.ctypes.data, rgb.ctypes.data, m.size, out.ctypes.data):
            return tuple(out[:3].tolist()), tuple(out[3:].tolist())
    if not all(np.isfinite(a).all() for a in (mask, combined, display)):
        return (0.,)*3, (0.,)*3
    alpha = np.maximum(combined[..., 3], 1e-5)
    solid = (mask / alpha > 0.9)&(combined[...,3]>0)
    if solid.sum() < 16:
        solid = (mask > 0)&(combined[...,3]>0)
    if not solid.any():return (0.,)*3,(0.,)*3
    with np.errstate(over="ignore", invalid="ignore"):
        light = combined[..., :3][solid] / alpha[solid][:, None]
        shown = display[..., :3][solid]
        chroma = shown - crypto.ps_luminosity(shown)[:, None]
    if not np.isfinite(light).all() or not np.isfinite(chroma).all():
        return (0.,)*3, (0.,)*3
    # Average the central pair in double precision, just like native median.
    return tuple(tuple(np.median(a.astype(np.float64), axis=0).tolist())
                 for a in (light, chroma))


def _bounds(mask, window,frame=None):
    """Left, bottom, right, top of a mask in the frame, 0 to 1, y up."""
    part = mask if frame else mask[window]
    rows = np.flatnonzero(part.max(axis=1) > 0.02)
    cols = np.flatnonzero(part.max(axis=0) > 0.02)
    if not rows.size:
        return (0.0, 0.0, 1.0, 1.0)
    height, width = frame or mask.shape
    top, left = window[0].start + rows[0], window[1].start + cols[0]
    bottom, right = window[0].start + rows[-1] + 1, window[1].start + cols[-1] + 1
    return (left / width, 1.0 - bottom / height, right / width, 1.0 - top / height)


_writer = None


def masks_written(batch=None, *, discard=False):
    """Publish a complete generation only after its worker succeeds."""
    global _writer
    if batch is None:
        batch, _writer = _writer, None
    if batch is None:
        return
    scope, directory, thread, box = batch
    thread.join()
    files = _waited(box)
    if discard:
        managed_files._retire(directory, files)
        return
    scene = next((s for s in bpy.data.scenes if
                  (s.name if scope[0] else s.session_uid) == scope[1]), None)
    managed_files.publish_batch(scope, directory, files, protected=working_protected(scene))
    return directory


def _write_masks(scope, directory, jobs, *, staged=False):
    """Off the main thread: numpy and zlib need nothing from Blender."""
    global _writer

    def encode(path, mask, window, shape):
        image=np.zeros(shape,np.uint8)
        image[window]=crypto.quantize(mask,8)
        crypto.write_png(path,image)

    if not staged:
        masks_written()
    batch = (scope, directory, *_aside(lambda: managed_files._encode(directory, jobs, encode)))
    if not staged:
        _writer = batch
    return batch


def _mask_jobs(scene, folder, masks, *, staged=False):
    project = bpy.data.filepath
    current = managed_files.working_folder(working_root(scene.crypto_color), "Current")
    directory = managed_files.generation(current)
    scope = (managed_files.working_scope(project, scene.name) if project else
             (None if working_path(scene.crypto_color).startswith("//") else "", scene.session_uid))
    jobs = []
    for i, mask in enumerate(masks):
        safe = re.sub(r"[^\w.-]+", "_", mask["name"])[:60]
        jobs.append((directory / ("%03d_%s.png" % (i, safe)), mask["mask"],
                     mask["window"], mask["frame_shape"]))
    return _write_masks(scope, directory, jobs, staged=staged), jobs


# Which mask owns each pixel, bottom row first: for showing a mask on the picture
# and picking one by clicking. 0 is no mask, otherwise a position in mask_owners + 1.
# It lives as long as the render does, in memory, and belongs to one scene. The
# names tell which is which: undo or another read may reorder the list of masks.
mask_map = None
preview_masks = {}
mask_map_version = 0
uv_pass=None
uv_valid=None
preview_source=None
raw_preview_source=None
display_prefix = None
_prefix_capture = None
mask_map_scene = ""
_mask_source = None
mask_owners = []


# Render Result is shared across scenes. Never reuse another scene's result.
_render_scene = None
_render_active = False
_render_failed = False


def rendering():
    return _render_active or bpy.app.is_job_running("RENDER")


def _can_read(scene):
    return (not rendering() and not _render_failed
            and _render_scene in (None, scene.session_uid))


def _source_key(scene):
    result = bpy.data.images.get("Render Result")
    slot = result.render_slots.active_index if result else None
    return (scene.session_uid, scene.crypto_color.layer, slot)


class LightingSession(NamedTuple):
    origin: tuple
    layer: str
    view_layer: str
    mixer: light_mix.Mixer
    names: tuple
    masks: list
    profiles: list
    transmission: bool
    shadow: tuple | None = None
    preview_factors: dict | None = None
    mask_version: int = -1

    @property
    def influence(self):
        return [profile.influence for profile in self.profiles]


lighting = None
_retained_lighting = None


def _wants_lighting(scene):
    return scene.render.engine == "CYCLES" and getattr(scene.crypto_color, "light_pass", False)


def configure_lighting(context):
    """Run on the main thread when the owner opts into Cycles light passes."""
    global lighting, _retained_lighting
    if lighting is not None:
        _retained_lighting = lighting
    lighting = None
    if not _wants_lighting(context.scene) or rendering():
        return False
    layer = grade.view_layer(context.scene, context.view_layer)
    if not all(hasattr(layer, prop) for prop in _LIGHT_FLAGS.values()):
        return False
    _enable_flags(layer, _LIGHT_FLAGS.values())
    # A toggle changes the next render's flags, never the existing EXR.
    # Reinstate only data still matching this mask generation and source.
    lighting = _matching_lighting(context.scene, _retained_lighting)
    return True


def lighting_for(scene):
    """Return only the current render's session, including after undo/slot changes."""
    global lighting
    current = _matching_lighting(scene, lighting or _retained_lighting)
    if current is not None and lighting is None:
        # RNA undo can re-enable passes without firing configure_lighting.
        # The draw pass also consumes this validated pointer.
        lighting = current
    return current


def lighting_unavailable(scene):
    """Report which source changed without trying to read an EXR from draw."""
    session = lighting or _retained_lighting
    if rendering() or reading:
        return "Reading render passes…"
    if _render_failed:
        return "Render cancelled. Render again."
    if session is not None:
        origin = session.origin
        source = _pass_source(scene)
        if origin[:2] == source[:2]:
            if origin[2] != source[2]:
                return f"Return to rendered frame {origin[2]}"
            if origin[4] != source[4] and origin[4] is not None:
                return f"Return to render slot {origin[4]+1}"
            if origin[3] != source[3]:
                return "Render Result changed. Render again."
            if session.layer != scene.crypto_color.layer:
                return f"Select {session.layer} masks"
            if session.view_layer != grade.view_layer(scene, bpy.context.view_layer).name:
                return "Switch to " + session.view_layer
    return "Render again with Light Passes enabled"


def _matching_lighting(scene, session):
    if (session is None or not _wants_lighting(scene) or not _can_read(scene)
            or (_render_config is not None and _render_config[0] != session.origin)
            or session.layer != scene.crypto_color.layer or session.origin != _pass_source(scene)
            # Blender can evict the Render Result display buffer between
            # gestures. The verified EXR planes survive for this exact source.
            or session.origin[3] is None
            or ((_pass_data is None or _pass_data[0] != session.origin)
                and not bpy.data.images["Render Result"].has_data)
            or session.view_layer != grade.view_layer(scene, bpy.context.view_layer).name
            or len(session.names) != len(scene.crypto_color.items)
            or any(item.name != name for item, name in zip(scene.crypto_color.items, session.names))):
        return None
    return session


def _preview_feathers(scene):
    """Snapshot the same name precedence and migration policy as _apply_masks."""
    settings = scene.crypto_color
    saved = ({item.name: item.feather for item in (*settings.stash, *settings.items)}
             if settings.data_version >= 2 else {})
    return saved, props.CCB_Mask.bl_rna.properties["feather"].default


def _decode_render(args, origin, with_lighting, passes, check=lambda: None, *, feathers=None):
    """Worker input is plain Python data. Never retain the file or a Blender object."""
    snapshots = []
    decoded = crypto.decode(*args, check=check, on_passes=passes.append,
                            rgb_passes=light_mix.EMBEDDED if with_lighting else (),
                            optional_rgb_passes=light_mix.TRANSMISSION if with_lighting else (),
                            optional_groups=(("Shadow Catcher",),) if with_lighting else (),
                            on_snapshot=snapshots.append)
    if not snapshots:
        return decoded, None
    _, _, _, masks, combined = decoded
    snapshot = snapshots.pop()
    transmission = all(name in snapshot.passes for name in light_mix.TRANSMISSION)
    mixer = light_mix.Mixer(snapshot, transmission=transmission, check=check)
    shadow = snapshot.passes.get("Shadow Catcher")
    del snapshot
    weights = []
    palettes = []
    preview = {}
    # Share the compact mask budget with _store_mask_map. Skipped masks use
    # the same exact calculation on demand, without affecting light coverage.
    remaining = 128 * 1024**2 - combined[..., 3].nbytes - sum(m["mask"].nbytes for m in masks)
    for mask in masks:
        check()
        factor = gradient_mask.factor(mask["mask"], mask["window"], combined[..., 3], 0.)
        if factor is None:
            raise ValueError("Invalid light pass coverage")
        factor[0].setflags(write=False)
        weights.append(factor)
        palettes.append(mixer.palette(factor))
        if feathers is not None and remaining >= 0:
            saved, default = feathers
            name = mask["name"]
            feather = saved.get(name, default)
            if not feather:
                preview[name] = (feather, *factor)
            elif mask["mask"].nbytes <= remaining:
                try:
                    blurred = gradient_mask.blur_normalized(*factor, combined.shape[:2], feather)
                except MemoryError:
                    remaining = -1
                    continue
                if blurred is not None and blurred[0].nbytes <= remaining:
                    blurred[0].setflags(write=False)
                    preview[name] = (feather, *blurred)
                    remaining -= blurred[0].nbytes
    mixer.palettes = tuple(palettes)
    names = tuple(mask["name"] for mask in masks)
    profiles = mixer.analyze(weights, check=check)
    return decoded, LightingSession(origin, args[1], args[-1], mixer, names, weights, profiles,
                                    transmission, shadow, preview)


def owners_of(scene):
    if (mask_map is not None and scene.name == mask_map_scene
            and _can_read(scene) and _mask_source == _source_key(scene)):
        return mask_map
    return None


def _owner_map(masks,check=lambda:None):
    best=np.zeros(masks[0].get("frame_shape",masks[0]["mask"].shape),np.float32)
    # Zero is background. Keep a single byte per pixel through owner 255.
    owner=np.zeros(best.shape,np.min_scalar_type(len(masks)))
    for i,m in enumerate(masks):
        check()
        win=m["window"] if "frame_shape" in m else np.s_[:,:]
        src=m["mask"]
        better=(src>best[win])&(src>=.05)
        np.copyto(best[win],src,where=better)
        owner[win][better]=i+1
    return np.ascontiguousarray(owner[::-1])


def _store_mask_map(masks, scene=None, owners=None, combined=None, display=None):
    global lighting, _retained_lighting
    global mask_map, mask_map_version, mask_map_scene, mask_owners, uv_pass, uv_valid, preview_source, raw_preview_source, _mask_source
    lighting = _retained_lighting = None
    preview_masks.clear()
    preview_source=None
    raw_preview_source=None
    # Keep compact coverage only for a bounded, single render generation.
    if masks and combined is not None and grade.is_on(scene):
        size = combined.shape[0] * combined.shape[1] * 4
        if size + sum(m["mask"].nbytes for m in masks) <= 128 * 1024**2:
            preview_masks.update((m["name"], (m["mask"], m["window"])) for m in masks)
            preview_masks[None] = np.ascontiguousarray(combined[..., 3])
            if combined.nbytes <= (160 if sys.platform == "darwin" else 128) * 1024**2:
                raw_preview_source=combined
            if display is not None and display.nbytes <= 64*1024**2:
                a=scene.crypto_color
                preview_source=((a.grade_view,a.grade_look,a.scene_exposure,a.scene_gamma),display)
    _mask_source = _source_key(scene) if masks else None
    mask_map_version += 1
    uv_pass=masks[0].get("uv_pass") if masks else None
    uv_valid=masks[0].get("uv_valid") if masks else None
    if not masks:
        mask_map = None
        mask_owners = []
        return
    mask_map_scene = scene.name
    mask_owners = [m["name"] for m in masks]
    mask_map = _owner_map(masks) if owners is None else owners


class CCB_OT_read(bpy.types.Operator):
    bl_idname = "crypto_color.read_masks"
    bl_label = "Extract Masks"
    bl_description = "Extract Cryptomatte masks and sample their colors"
    bl_options = {"UNDO"}  # or Ctrl+Z after a click on this would take the new masks away with it

    def execute(self, context):
        global _read_turn, reading
        scene = context.scene
        if not _can_read(scene):
            self.report({"INFO"}, "Wait for a complete render of this scene")
            return {"CANCELLED"}
        settings = scene.crypto_color
        result = bpy.data.images.get("Render Result")
        if result is None:
            self.report({"ERROR"}, "Render first (F12)")
            return {"CANCELLED"}
        # A manual extraction supersedes any queued or in-flight automatic read.
        _read_turn += 1
        reading = ""
        _store_mask_map([])
        try:
            folder = _RenderFiles(settings)
        except OSError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        try:
            return self._extract(context, scene, settings, result, folder)
        finally:
            folder.discard()

    def _extract(self, context, scene, settings, result, folder):
        global _pass_data
        t0 = time.time()
        try:
            try:
                exr_path = folder.write("render.exr", lambda path: _save_render(result, scene, path, "EXR"))
            except RuntimeError:
                self.report({"ERROR"}, "Render first (F12)")
                return {"CANCELLED"}
            passes = []
            try:
                args = _decode_args(scene, context.view_layer, exr_path)
                origin = _pass_source(scene)
                want = _wants_lighting(scene)
                feathers = _preview_feathers(scene) if want and grade.is_on(scene) else None
                thread, box = _aside(lambda: _decode_render(args, origin, want, passes, feathers=feathers))
                thread.join()
                (base, w, h, masks, combined), session = _waited(box)
            finally:
                _pass_data = (_pass_source(scene), passes[0]) if passes else None
            display = _display_of(scene, result, combined, folder)
        except crypto.MissingLayer as e:
            self.report({"ERROR"}, _missing_layer_text(e,scene))
            return {"CANCELLED"}
        except Exception as e:  # noqa: BLE001 - surface any decode problem to the user
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        try:
            measured = _measure(masks, combined, display)
            _, jobs = _mask_jobs(scene, folder, masks)
            masks_written()
        except Exception as exc:
            settings.status = "Could not write masks: %s" % exc
            self.report({"ERROR"}, settings.status)
            return {"CANCELLED"}
        settings.mask_read_size = args[3]
        matched = _apply_masks(scene, folder, masks, measured, jobs, combined=combined, display=display,
                               session=session)
        settings.status=""
        self.report({"INFO"}, "%s: %d masks in %.1f s%s" % (
            base, len(masks), time.time() - t0, ", rules matched: %d" % matched if matched else ""))
        return {"FINISHED"}


def _decode_args(scene, view_layer, exr_path):
    settings = scene.crypto_color
    return (exr_path, settings.layer, _fallback_names(settings.layer), settings.min_pixels,
            grade.view_layer(scene, view_layer).name)


def _display_of(scene, result, combined, folder):
    """The picture as it looks on screen: colours and brightness are measured on it."""
    settings = scene.crypto_color
    in_blender = grade.is_on(scene)
    if settings.color_mode == "ACES" and not in_blender:
        folder.write("beauty_acescct.png", lambda path: _write_acescct_beauty(path, combined))

    def write_display(path):
        if in_blender:
            _save_clean_display(scene, settings, combined, path)
        else:
            _save_render(result, scene, path, "PNG16")

    return _load_display(folder.write("beauty.png", write_display))


def _measure(masks, combined, display,check=lambda:None):
    """What each mask is like. Only numpy: this can run off the main thread."""
    if display.shape != combined.shape:
        raise crypto.exr.ExrError("Display and Cryptomatte dimensions differ")
    measured = []
    for m in masks:
        check()
        window = m["window"]
        part, shown = m["mask"] if "frame_shape" in m else m["mask"][window], display[window]
        typical, neutral = _typical_colors(part, combined[window], shown)
        measured.append({"source": crypto.lit_color(shown, part), "typical": typical, "neutral": neutral,
                         "bbox": _bounds(m["mask"], window,m.get("frame_shape"))})
    return measured


def _apply_masks(scene, folder, masks, measured, jobs, owners=None, combined=None, display=None, session=None):
    """The new masks into the scene, what was set on them stays with their names."""
    global read_count, lighting, _retained_lighting
    settings = scene.crypto_color
    # Before version 2 colours were stored scene-linear; don't carry them over.
    old = ({it.name: _mask_values(it) for it in [*settings.stash, *settings.items]}
           if settings.data_version >= 2 else {})
    settings.data_version = 2
    selected = settings.items[settings.index].name if settings.index < len(settings.items) else ""
    glowing = glowing_names(settings.layer)
    materials = material_colors(settings.layer)
    with props.mute_updates():
        settings.items.clear()
        for i, (m, found) in enumerate(zip(masks, measured)):
            it = settings.items.add()
            it.name = m["name"]
            it.hash = "%08x" % m["hash"]
            it.pixels = m["pixels"]
            it.mask_file = str(jobs[i][0])
            it.source = found["source"]
            it.glow = m["name"] in glowing
            it.has_material = m["name"] in materials
            if it.has_material:
                it.material = materials[m["name"]]
            it.color = found["source"]
            it.typical, it.neutral = found["typical"], found["neutral"]
            it.bbox = found["bbox"]
            _set_mask_values(it, old.get(m["name"], {}))
            if grade.is_on(scene):migrate_fill(it)
        # A mask gone from the render keeps its settings until it is back.
        settings.stash.clear()
        for name in old.keys() - {m["name"] for m in masks}:
            gone = settings.stash.add()
            gone.name = name
            _set_mask_values(gone, old[name])
    folder.publish(scene)
    matched = 0
    # In Blender a new mask starts without corrections, Match is by hand.
    if settings.auto_match and not grade.is_on(scene):
        fresh = [it for it in settings.items if it.name not in old]
        matched = match_rules(settings, fresh)
    # The list is sorted by area, so a new render may move the selected mask.
    found = settings.items.find(selected)
    settings.index = found if found >= 0 else min(settings.index, max(len(settings.items) - 1, 0))
    _store_mask_map(masks, scene, owners, combined, display)
    if session is not None and session.origin == _pass_source(scene):
        session = session._replace(mask_version=mask_map_version)
        _retained_lighting = session
        lighting = _matching_lighting(scene, session)
    if grade.same_masks(scene):
        grade.sync(scene)
    else:
        grade.rebuild(scene)
    read_count += 1
    return matched


def _save_clean_display(scene, settings, combined, path):
    """The render through the view, without corrections. With the Blender
    workflow the Render Result holds the corrected picture, and colours must be
    measured on the clean one."""
    height, width = combined.shape[:2]
    img = bpy.data.images.new("ccb clean", width, height, alpha=True, float_buffer=True)
    view = scene.view_settings
    saved = (view.view_transform, view.look, view.exposure, view.gamma)
    try:
        img.pixels.foreach_set(np.ascontiguousarray(combined[::-1]).ravel())
        view.view_transform = settings.grade_view
        try:
            view.look = settings.grade_look or "None"
        except TypeError:
            view.look = "None"
        view.exposure, view.gamma = settings.scene_exposure, settings.scene_gamma
        _save_render(img, scene, path, "PNG16", packed=False)
    finally:
        view.view_transform, view.look, view.exposure, view.gamma = saved
        bpy.data.images.remove(img)


def _beauty_file(settings, folder):
    """The render picture read_masks wrote for the current colour mode."""
    name = "beauty_acescct.png" if settings.color_mode == "ACES" else "beauty.png"
    return os.path.join(folder, name).replace("\\", "/")


def _beauty_name(settings):
    return "Render (ACEScct)" if settings.color_mode == "ACES" else "Render"


def _prepare_masks(operator, settings, *, reread=True):
    if reread or not settings.items:
        if _call(bpy.ops.crypto_color.read_masks, operator) != {"FINISHED"}:
            return False
    if not settings.items:
        operator.report({"WARNING"}, "No Cryptomatte masks found")
        return False
    return True


class CCB_OT_send(bpy.types.Operator):
    bl_idname = "crypto_color.send_photoshop"
    bl_label = "Send to Photoshop"
    bl_description = ("Build a PSD with a masked Solid Color layer per object")

    reread: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})

    def execute(self, context):
        settings = context.scene.crypto_color
        if not _prepare_masks(self, settings, reread=self.reread):
            return {"CANCELLED"}
        if context.scene.session_uid in _psd_builds:
            self.report({"WARNING"}, "Wait for Photoshop to finish saving")
            return {"CANCELLED"}
        folder = _photoshop_dir(settings)
        psd = os.path.join(folder, _render_stem() + "_color.psd")
        scene = context.scene
        aces = settings.color_mode == "ACES"
        lut = ""
        if aces:
            lut = os.path.join(folder, "view.cube")
            try:
                colorspace.bake_view_lut(scene, lut, _save_render)
            except Exception as e:  # noqa: BLE001
                self.report({"ERROR"}, "View LUT bake failed: %s" % e)
                return {"CANCELLED"}
        data = {
            "beauty": _beauty_file(settings, out_dir(settings)),
            "beautyName": _beauty_name(settings),
            "profile": colorspace.icc_profile(scene),
            "lut": lut.replace("\\", "/"),
            "lutName": "View: " + colorspace.view_label(scene),
            "psd": psd.replace("\\", "/"),
            "psdAlt": psd[:-4].replace("\\", "/") + time.strftime("_%H%M%S.psd"),
            "group": GROUP_NAME,
            "opacity": settings.opacity,
            "items": script_items(settings),
        }
        work = tempfile.TemporaryDirectory(prefix="CryptoFiner-PSD-")
        try:
            _photoshop_inputs(folder, data)
            jsx = os.path.join(work.name, "build.jsx")
            data["receipt"] = (Path(work.name) / "saved.txt").as_posix()
            photoshop.build_script(jsx, data)
            choices = {"primary": psd, "alternate": os.path.normpath(data["psdAlt"])}
            run_in_photoshop(context, jsx, "PSD creation", build=(work, choices))
        except Exception as e:  # noqa: BLE001
            work.cleanup()
            self.report({"ERROR"}, "Failed to start Photoshop: %s" % e)
            return {"CANCELLED"}
        self.report({"INFO"}, "Sent %d layers to Photoshop" % len(settings.items))
        return {"FINISHED"}


def _launch_script(operator, context, jsx, action, success=None):
    """Keep operator reports separate from timer errors and PSD build receipts."""
    try:
        run_in_photoshop(context, jsx, action)
    except Exception as exc:
        if operator is None:
            raise
        operator.report({"ERROR"}, "Failed to start Photoshop: %s" % exc)
        return {"CANCELLED"}
    if success:
        operator.report({"INFO"}, success)
    return {"FINISHED"}


class CCB_OT_append(bpy.types.Operator):
    bl_idname = "crypto_color.append_photoshop"
    bl_label = "Update PSD"
    bl_description = ("Add the new render and missing masks while preserving previous layers")

    def execute(self, context):
        settings = context.scene.crypto_color
        if not settings.psd_path:
            self.report({"WARNING"}, "Create a PSD first")
            return {"CANCELLED"}
        if _call(bpy.ops.crypto_color.read_masks, self) != {"FINISHED"}:
            return {"CANCELLED"}
        folder = out_dir(settings)
        data = {
            "beauty": _beauty_file(settings, folder),
            "renderPrefix": "Render",
            "beautyName": _beauty_name(settings) + time.strftime(" · %d.%m %H:%M"),
            "aces": settings.color_mode == "ACES",
            "psd": settings.psd_path.replace("\\", "/"),
            "group": GROUP_NAME,
            "opacity": settings.opacity,
            "items": script_items(settings),
        }
        jsx = os.path.join(_photoshop_dir(settings), "append.jsx")
        _photoshop_inputs(os.path.dirname(jsx), data)
        photoshop.append_script(jsx, data)
        return _launch_script(self, context, jsx, "new render",
                              "Sent the render and new masks to Photoshop")


def _png_size(path):
    with open(path, "rb") as f:
        return struct.unpack(">II", f.read(24)[16:24])  # IHDR width, height


class CCB_OT_masks(bpy.types.Operator):
    bl_idname = "crypto_color.masks_photoshop"
    bl_label = "Send Masks"
    bl_description = ("Send grayscale masks to the %s group" % MASK_GROUP)

    def execute(self, context):
        settings = context.scene.crypto_color
        if not _prepare_masks(self, settings):
            return {"CANCELLED"}
        folder = out_dir(settings)
        beauty = os.path.join(folder, "beauty.png")
        width, height = _png_size(beauty)
        data = {
            "beauty": beauty.replace("\\", "/"),
            "title": _render_stem() + " masks",
            "width": width,
            "height": height,
            "psd": settings.psd_path.replace("\\", "/"),
            "profile": colorspace.icc_profile(context.scene),
            "group": MASK_GROUP,
            "items": script_items(settings),
        }
        jsx = os.path.join(_photoshop_dir(settings), "masks.jsx")
        _photoshop_inputs(os.path.dirname(jsx), data)
        photoshop.masks_script(jsx, data)
        return _launch_script(self, context, jsx, "masks",
                              "Sent %d masks to Photoshop" % len(settings.items))


class CCB_OT_send_graded(bpy.types.Operator):
    bl_idname = "crypto_color.send_graded"
    bl_label = "Photoshop"
    bl_description = ("Open the graded image with a hidden mask group")

    def execute(self, context):
        scene = context.scene
        settings = scene.crypto_color
        result = graded_image()
        if result is None or not settings.items or (sys.platform == "darwin" and no_render(scene)):
            self.report({"ERROR"}, "Render first (F12)")
            return {"CANCELLED"}
        folder = _photoshop_dir(settings)
        picture = os.path.join(folder, "graded.png")
        try:
            _save_render(result, scene, picture, "PNG16")
        except RuntimeError as exc:
            self.report({"ERROR"}, str(exc) if sys.platform == "darwin" else "Render first (F12)")
            return {"CANCELLED"}
        width, height = _png_size(picture)
        stem = _render_stem()
        data = {
            "beauty": picture.replace("\\", "/"),
            "title": stem + " graded",
            "renderName": "Render graded",
            "fresh": True,
            "width": width,
            "height": height,
            "psd": "",
            "profile": colorspace.icc_profile(scene),
            "group": MASK_GROUP,
            "items": script_items(settings),
        }
        jsx = os.path.join(folder, "graded.jsx")
        try:
            _photoshop_inputs(folder, data)
        except FileNotFoundError:
            self.report({"ERROR"}, "Press F12 to refresh the masks.")
            return {"CANCELLED"}
        photoshop.masks_script(jsx, data)
        # On macOS, the job reports the actual result once Photoshop replies.
        return _launch_script(self, context, jsx, "graded image",
                              None if sys.platform == "darwin" else "Sent to Photoshop")


def update_photoshop(scene, context, operator=None):
    """The timer supplies its own scene. Context is only for launch preferences."""
    settings = scene.crypto_color
    data = {"psd": settings.psd_path.replace("\\", "/"), "group": GROUP_NAME,
            "items": script_items(settings)}
    # Photoshop opens the script asynchronously. Two live scenes may share
    # an output folder, including its Windows .vbs launcher.
    name = "update.jsx" if operator is not None else f"live-{scene.session_uid}.jsx"
    jsx = os.path.join(_photoshop_dir(settings), name)
    photoshop.update_script(jsx, data)
    return _launch_script(operator, context, jsx, "color update")


class CCB_OT_update(bpy.types.Operator):
    bl_idname = "crypto_color.update_photoshop"
    bl_label = "Update Colors"
    bl_description = "Update fill colors in the open PSD"

    def execute(self, context):
        settings = context.scene.crypto_color
        if not settings.psd_path:
            self.report({"WARNING"}, "Send the render to Photoshop first")
            return {"CANCELLED"}
        return update_photoshop(context.scene, context, self)


class CCB_OT_ps_tag(bpy.types.Operator):
    bl_idname = "crypto_color.ps_tag"
    bl_label = "Embed Profile"
    bl_description = ("Assign the current profile to an untagged document")

    def execute(self, context):
        jsx = os.path.join(_photoshop_dir(context.scene.crypto_color), "tag.jsx")
        photoshop.tag_script(jsx, {"profile": colorspace.ICC_FOR_DISPLAY["sRGB"]})
        return _launch_script(self, context, jsx, "document profile")


class CCB_OT_ps_export(bpy.types.Operator):
    bl_idname = "crypto_color.ps_export"
    bl_label = "Export sRGB"
    bl_description = ("Save a flattened 8-bit sRGB copy next to the active document")

    def execute(self, context):
        settings = context.scene.crypto_color
        jsx = os.path.join(_photoshop_dir(settings), "export.jsx")
        photoshop.export_script(jsx, {"profile": colorspace.ICC_FOR_DISPLAY["sRGB"],
                                      "format": settings.export_format})
        return _launch_script(self, context, jsx, "sRGB export")


class CCB_OT_match(bpy.types.Operator):
    bl_idname = "crypto_color.match_rules"
    bl_label = "Match Colors"
    bl_description = ("Match by name, emission, material base color, then rendered color")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        settings = context.scene.crypto_color
        if not settings.rules:
            self.report({"WARNING"}, "Add a rule first")
            return {"CANCELLED"}
        n = match_rules(settings)
        self.report({"INFO"}, "Recolored %d of %d masks" % (n, len(settings.items)))
        if settings.live and n:
            _call(bpy.ops.crypto_color.update_photoshop, self)
        return {"FINISHED"}


class CCB_OT_reset(bpy.types.Operator):
    bl_idname = "crypto_color.reset_colors"
    bl_label = "Sample Render"
    bl_description = "Restore sampled colors on all masks"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        settings = context.scene.crypto_color
        with props.mute_updates():
            for it in settings.items:
                it.color = it.source
                it.fill = 0.0
        grade.sync(context.scene)
        if settings.live:
            _call(bpy.ops.crypto_color.update_photoshop, self)
        return {"FINISHED"}


class CCB_OT_rule_add(bpy.types.Operator):
    bl_idname = "crypto_color.rule_add"
    bl_label = "Add Rule"
    bl_description = "Create a rule from the selected mask"
    bl_options = {"REGISTER", "UNDO"}

    from_mask: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    def execute(self, context):
        settings = context.scene.crypto_color
        rule = settings.rules.add()
        if self.from_mask and settings.items:
            it = settings.items[settings.index]
            rule.source, rule.target = it.source, it.color
        settings.rule_index = len(settings.rules) - 1
        return {"FINISHED"}


class CCB_OT_rule_remove(bpy.types.Operator):
    bl_idname = "crypto_color.rule_remove"
    bl_label = "Remove Rule"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return len(context.scene.crypto_color.rules) > 0

    def execute(self, context):
        settings = context.scene.crypto_color
        settings.rules.remove(settings.rule_index)
        settings.rule_index = max(0, min(settings.rule_index, len(settings.rules) - 1))
        return {"FINISHED"}


# Brand guide, "3D style / colour" page, plus the greys of the main palette:
# (name, hex, name keywords, for glowing materials). Lime is the guide's
# colour for glow and light contours.
DEFAULT_PALETTE = (
    ("Light Gray (3D)", "E4EFFF", "", False),
    ("Light Grey", "CFD7E8", "", False),
    ("Dark Grey", "ADB0D4", "", False),
    ("Dark Gray (3D)", "303B57", "", False),
    ("White", "FAFAFC", "white", False),
    ("Lime (3D)", "D9F38B", "neon, lime, glow", True),
    ("Red", "FF0032", "red", False),
)


def hex_color(h):
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


class CCB_OT_palette_default(bpy.types.Operator):
    bl_idname = "crypto_color.palette_default"
    bl_label = "Default Palette"
    bl_description = ("Replace rules with the default palette and match masks")
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        if context.scene.crypto_color.rules:
            return context.window_manager.invoke_confirm(self, event)
        return self.execute(context)

    def execute(self, context):
        settings = context.scene.crypto_color
        settings.rules.clear()
        for name, hx, keywords, glow in DEFAULT_PALETTE:
            rule = settings.rules.add()
            rule.name = name
            rule.source = rule.target = hex_color(hx)
            rule.keywords = keywords
            rule.glow = glow
        n = match_rules(settings)
        self.report({"INFO"}, "default palette: %d colors, matched %d of %d masks"
                    % (len(DEFAULT_PALETTE), n, len(settings.items)))
        if settings.live and n:
            _call(bpy.ops.crypto_color.update_photoshop, self)
        return {"FINISHED"}


class CCB_OT_open_folder(bpy.types.Operator):
    bl_idname = "crypto_color.open_folder"
    bl_label = "Open Folder"
    bl_description = "Open the last saved image folder"

    def execute(self, context):
        folder = export_folder(context.scene)
        if not os.path.isdir(folder):
            folder = os.path.dirname(folder)
        bpy.ops.wm.path_open(filepath=folder)
        return {"FINISHED"}


# A read after F12, in the background: what needs Blender runs in short steps on the
# main thread, the numpy work on another one, and the window stays alive in between.
read_count = 0  # finished reads, whoever needs a fresh look at the render watches this
reading = ""  # the scene being read now
_read_turn = 0  # a newer read takes over from one still running


def _redraw_panels():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type in ("IMAGE_EDITOR", "VIEW_3D"):
                area.tag_redraw()


def _aside(work):
    """Run numpy work on a thread: (thread, box for its value or its error)."""
    box = {}

    def run():
        try:
            box["value"] = work()
        except Exception as e:  # noqa: BLE001 - it goes back to the main thread
            box["error"] = e

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


def _waited(box):
    if "error" in box:
        raise box["error"]
    return box["value"]


def _read_steps(name, turn, retry=False):
    """A generator for a timer: each yield hands the main thread back for that long."""
    global reading, _pass_data
    def check():
        if turn!=_read_turn:raise InterruptedError("Superseded render")
    while bpy.app.is_job_running("RENDER"):
        if turn!=_read_turn:return
        yield 0.2
    wm = bpy.context.window_manager
    scene = bpy.data.scenes.get(name)
    window = next((w for w in wm.windows if w.scene == scene), None)
    if scene is None or window is None or turn != _read_turn or not _can_read(scene):
        return
    settings = scene.crypto_color
    if not grade.is_on(scene):
        if not scene.is_editable or not getattr(grade.view_layer(scene, window.view_layer), PASS_PROPS[settings.layer]):
            return
        grade.enter(scene)
    grade.set_viewports("ALWAYS")
    show_live(scene)
    reading = name
    _redraw_panels()
    folder = None
    try:
        folder = _RenderFiles(settings)
        result = bpy.data.images["Render Result"]
        exr_path = folder.write("render.exr", lambda path: _save_render(result, scene, path, "EXR"))
        source = _source_key(scene)
        args = _decode_args(scene, window.view_layer, exr_path)
        origin, passes = _pass_source(scene), []
        want = _wants_lighting(scene)
        feathers = _preview_feathers(scene) if want and grade.is_on(scene) else None
        thread, box = _aside(lambda: _decode_render(args, origin, want, passes, check, feathers=feathers))
        while thread.is_alive():
            yield 0.02
        if turn!=_read_turn:return
        # Publish on the main thread only. A missing matte still yields useful
        # channel metadata for other layers and the explicit rerender action.
        if origin != _pass_source(scene):
            return
        _pass_data = (origin, passes[0]) if passes else None
        (_base, _w, _h, masks, combined), session = _waited(box)
        yield 0.0
        if turn!=_read_turn:return
        display = _display_of(scene, result, combined, folder)
        yield 0.0
        if turn!=_read_turn:return
        thread, box = _aside(lambda: (_measure(masks, combined, display,check), _owner_map(masks,check) if masks else None))
        while thread.is_alive():
            yield 0.02
        if turn!=_read_turn:return
        measured, owners = _waited(box)
        if (not _can_read(scene) or source != _source_key(scene) or folder.root != working_root(settings)
                or args[-1] != grade.view_layer(scene, window.view_layer).name):
            return
        project = bpy.data.filepath
        batch, jobs = _mask_jobs(scene, folder, masks, staged=True)
        while batch[2].is_alive():
            yield 0.02
        if (turn != _read_turn or project != bpy.data.filepath or not _can_read(scene)
                or folder.root != working_root(settings)
                or source != _source_key(scene) or scene.name != name or origin != _pass_source(scene)
                or args[-1] != grade.view_layer(scene, window.view_layer).name):
            masks_written(batch, discard=True)
            return
        try:
            masks_written(batch)
        except Exception as exc:
            settings.status = "Could not write masks: %s" % exc
            return
        with bpy.context.temp_override(window=window):
            settings.mask_read_size = args[3]
            _apply_masks(scene, folder, masks, measured, jobs, owners, combined, display, session)
            # Without its own step, Ctrl+Z after a colour would take the masks away too.
            bpy.ops.ed.undo_push(message="Crypto Color Masks")
        settings.status = ""
        grade.warm_up(scene)
    except crypto.MissingLayer as e:
        settings.status = _missing_layer_text(e,scene)
    except RuntimeError:
        settings.status = "Render first (F12)"
        if not retry and turn == _read_turn and _can_read(scene):
            # The Render Result can be temporarily unavailable while Blender
            # publishes it. Retry once on the same render, without a new F12.
            def retry_read():
                current = bpy.data.scenes.get(name)
                if (turn == _read_turn and current is not None and _can_read(current)
                        and owners_of(current) is None and has_render(current)):
                    _read_later(name, retry=True)
                return None
            bpy.app.timers.register(retry_read, first_interval=.25)
    except Exception as e:  # noqa: BLE001 - it has to reach the panel, not the console
        settings.status = str(e)
    finally:
        if folder:
            folder.discard()
        if turn == _read_turn:
            reading = ""
        _redraw_panels()


def _read_later(name, retry=False):
    if _render_active:
        return
    _invalidate_reads()
    steps = _read_steps(name, _read_turn, retry)

    def tick():
        return next(steps, None)

    bpy.app.timers.register(tick, first_interval=0.1)


def read_if_missing(scene):
    """A picture without its masks: F12 was pressed before grading started, or
    the add-on has just been installed. The list then is of some older render and
    may hold names that match nothing here, so their sliders would do nothing."""
    if (_can_read(scene) and scene.name not in _read_started
            and owners_of(scene) is None and has_render(scene)):
        _read_started.add(scene.name)
        _read_later(scene.name)


def _invalidate_reads():
    global _read_turn, reading
    _read_turn += 1
    reading = ""
    _store_mask_map([])


def _prefix_signature(scene):
    """Only dependencies of the native View output, before display fills."""
    settings = scene.crypto_color
    global_keys = ('grade_view','grade_look','scene_exposure','g_temperature','g_tint',
                   'g_exposure','g_hue','g_saturation','g_brightness','g_contrast','g_gamma','g_offset',
                   'g_highlights','g_shadows','g_whites','g_blacks','level_black','level_white','level_middle',
                   'vignette_enabled','vignette','vignette_size','vignette_soft','glare','glare_strength','glare_threshold',
                   'glare_size','glare_saturation')
    curve = grade.curve_node(scene)
    items = []
    for item in settings.items:
        if not item.enabled:
            continue
        raw = item.mix_mode == 'RAW'
        amount = 0.0 if item.fill_type == "GRADIENT" else item.fill
        color = (amount,item.hue,item.saturation,tuple(item.color)) if raw and (amount or item.hue or item.saturation != 1) else ()
        values = (item.temperature,item.tint,item.exposure,item.contrast,item.highlights,item.shadows)
        tone=(item.level_black,item.level_white,item.level_middle,item.curves)
        if color or any(values) or tone!=(0.,100.,1.,""):
            items.append((item.name,item.feather,values,color,tone))
    return (scene.session_uid, scene.render.compositor_precision, scene.render.compositor_device,
            bpy.data.colorspace.working_space, tuple(getattr(settings,k) for k in global_keys),
            tuple(settings.glare_tint), repr(grade._curve_points(curve)) if curve else '',tuple(items),
            grade.light_edits(settings))


def _start_prefix_capture(scene):
    global display_prefix, _prefix_capture
    display_prefix = None
    if (bpy.app.background or not grade.is_on(scene) or not grade.EFFECTS
            or not grade.preview_stack_supported(scene) or scene.render.resolution_percentage != 100
            or scene.render.use_border and scene.render.use_crop_to_border
            or scene.render.resolution_x * scene.render.resolution_y > 4096**2):
        return
    tree = grade.tree_of(scene)
    view = tree.nodes.get(grade.PREFIX + 'View') if tree else None
    if view is None:
        return
    folder = managed_files.Scratch("prefix")
    node = tree.nodes.new('CompositorNodeOutputFile')
    node.name = grade.PREFIX + 'Transient preview prefix'
    node.parent = tree.nodes.get(grade.FRAME)
    try:
        node.directory = folder.name
        node.file_name = 'prefix'
        node.format.file_format = 'OPEN_EXR_MULTILAYER'
        node.format.color_depth = '32'
        node.format.exr_codec = 'ZIP'
        node.save_as_render = False
        node.file_output_items.new('RGBA','prefix')
        tree.links.new(view.outputs[0],node.inputs[0])
        masks = []
        # Save native feather values for the active display stacks where the
        # capture fits a bounded budget. The immutable matte cache covers the rest.
        pixel_bytes = scene.render.resolution_x * scene.render.resolution_y * 4
        limit = max(0,(256 * 1024**2)//pixel_bytes-4)
        for i,item in enumerate(scene.crypto_color.items):
            if len(masks) >= limit:
                break
            if not item.enabled:
                continue
            feather = tree.nodes.get(grade.PREFIX + f'Feather {i}')
            if feather is None:
                continue
            key = f'mask_{i}'
            node.file_output_items.new('FLOAT',key)
            tree.links.new(feather.outputs[0],node.inputs[key])
            masks.append((key,item.name,item.feather))
        _prefix_capture = (scene.name, tree.name, node.name, folder, _prefix_signature(scene),masks)
    except Exception:
        tree.nodes.remove(node)
        folder.cleanup()
        raise


def _finish_prefix_capture(success):
    global _prefix_capture, display_prefix
    capture, _prefix_capture = _prefix_capture, None
    if capture is None:
        return
    scene_name,tree_name,node_name,folder,signature,masks = capture
    tree = bpy.data.node_groups.get(tree_name)
    try:
        if tree and node_name in tree.nodes and tree.nodes[node_name].directory == folder.name:
            tree.nodes.remove(tree.nodes[node_name])
        if not success:
            return
        files = [os.path.join(folder.name,p) for p in os.listdir(folder.name) if p.endswith('.exr')]
        if len(files) != 1:
            return
        _, channels = crypto.exr.read_channels(files[0])
        rgb = [next((v for k,v in channels.items() if k.rsplit('.',1)[-1] == c and 'prefix' in k),None) for c in 'RGB']
        if any(v is None for v in rgb):
            return
        image = np.stack((*rgb,np.ones_like(rgb[0])),axis=-1).astype(np.float32,copy=False)
        scene = bpy.data.scenes.get(scene_name)
        if scene is None or image.shape[:2] != (scene.render.resolution_y,scene.render.resolution_x):
            return
        factors = {}
        for key,name,feather in masks:
            factor = next((v for k,v in channels.items() if key in k.split('.')),None)
            if factor is None or factor.shape != image.shape[:2]:
                continue
            ys,xs = np.nonzero(factor)
            if len(ys):
                window = (slice(int(ys.min()),int(ys.max())+1),slice(int(xs.min()),int(xs.max())+1))
                factors[name] = (feather,np.ascontiguousarray(factor[window],dtype=np.float32),window)
        display_prefix = (signature,image,factors)
    except Exception as exc:
        print('CryptoFiner display cache unavailable:',exc)
    finally:
        folder.cleanup()


@persistent
def _on_render_start(scene, *_):
    global _render_scene, _render_active, _render_failed, _render_config, _pass_data
    _pass_data = None
    _render_config = (_pass_source(scene), frozenset(
        layer.name + "." + kind for layer in scene.view_layers if layer.use
        for kind, prop in _PASS_FLAGS.items() if getattr(layer, prop, False)))
    _render_scene, _render_active, _render_failed = scene.session_uid, True, False
    _invalidate_reads()
    _rendered.clear()
    _read_started.clear()
    try:
        _finish_prefix_capture(False)
        _start_prefix_capture(scene)
    except Exception as exc:
        print('CryptoFiner UV stack cache unavailable:',exc)
    if not bpy.app.background:
        # Some engine failures leave the job without a completion callback.
        # A newer read or render owns its own turn and cannot be cancelled here.
        turn = _read_turn

        def watch_job():
            if turn != _read_turn or not _render_active:
                return None
            if bpy.app.is_job_running("RENDER"):
                return .25
            _on_render_cancel(None)
            _redraw_panels()
            return None

        bpy.app.timers.register(watch_job, first_interval=.25)


@persistent
def _on_render_cancel(scene, *_):
    global _render_active, _render_failed
    _render_active, _render_failed = False, True
    _invalidate_reads()
    if _prefix_capture is not None:
        bpy.app.timers.register(lambda: _finish_prefix_capture(False), first_interval=0.)


@persistent
def _on_render_done(scene, *_):
    """After F12 the mask list follows the new render. Handlers run on the render
    thread, so the work goes to a timer on the main thread."""
    global _render_scene, _render_active, _render_failed, _render_config
    if _render_config is not None:
        # Blender may only create Render Result during the first render.
        origin, configured = _render_config
        _render_config = (origin[:3] + _pass_source(scene)[3:], configured)
    _render_scene, _render_active, _render_failed = scene.session_uid, False, False
    _rendered.add(scene.name)
    if bpy.app.background:
        return
    if _prefix_capture is not None:
        bpy.app.timers.register(lambda: _finish_prefix_capture(True), first_interval=0.)
    if grade.is_on(scene) or (scene.is_editable and any(
            getattr(layer, PASS_PROPS[scene.crypto_color.layer]) for layer in scene.view_layers)):
        _read_started.add(scene.name)
        _read_later(scene.name)
    else:
        _read_started.discard(scene.name)
        if scene.name == mask_map_scene:
            _store_mask_map([])


classes = (CCB_OT_enable_passes, CCB_OT_setup_aces,
           CCB_OT_save_graded, CCB_OT_read, CCB_OT_send, CCB_OT_append,
           CCB_OT_masks, CCB_OT_send_graded, CCB_OT_update, CCB_OT_ps_tag, CCB_OT_ps_export, CCB_OT_match, CCB_OT_palette_default,
           CCB_OT_reset, CCB_OT_rule_add, CCB_OT_rule_remove, CCB_OT_open_folder)


def _migrate_saved_fills():
    """Upgrade editable scene fills once on file load or add-on activation."""
    with props.mute_updates():
        for scene in bpy.data.scenes:
            if not scene.is_editable:
                continue
            settings = scene.crypto_color
            for owner in (settings, *settings.items, *settings.stash):
                for layer in owner.layers:
                    _retire_tint(layer)
                if owner != settings and owner.is_property_set("ramp"):
                    _retire_tint(owner.ramp)
                for gradient in (owner.grad1, owner.grad2):
                    _retire_tint(gradient)
                    if gradient.fade > 0.0:
                        gradient.alpha_b, gradient.fade = 100.0 - gradient.fade, 0.0


_pending_masks = []
_temporary_render = {}


@persistent
def _save_masks(filepath, *_):
    if not filepath or _pending_masks or not filepath.lower().endswith(".blend"):
        return
    target = Path(filepath)
    old = Path(bpy.data.filepath) if bpy.data.filepath else None
    masks_written()
    for scene in bpy.data.scenes:
        settings = scene.crypto_color
        if scene.library or not settings.items:
            continue
        items = list(settings.items)
        original = [it.mask_file for it in items]
        sources = [Path(bpy.path.abspath(name)) for name in original]
        root = Path(working_root(settings, filepath))
        local = all(p.parent.parent == root / "Current" / "masks" for p in sources)
        try:
            promoted = False
            if old == target and all(name.startswith("//") for name in original):
                continue  # Including legacy project-local references.
            if old == target and local:
                batch = managed_files.protect_masks(filepath, scene.name, sources)
                promoted = batch is not None
                paths = sources
            else:
                current = managed_files.working_folder(root, "Current")
                batch = managed_files.stage_masks(current, sources)
                paths = [batch[0] / p.name for p in sources]
            temp = not old and working_path(settings).startswith("//")
            _pending_masks.append((scene, items, original, sources, batch, temp, promoted))
            for it, path in zip(items, paths):
                it.mask_file = ("//" + path.relative_to(target.parent).as_posix()
                                if path.is_relative_to(target.parent) else str(path))
        except (OSError, ValueError) as exc:
            if old and old != target and any(name.startswith("//") for name in original):
                # Save As changes Blender's relative base. A legacy or edited
                # mask that cannot be staged must still point at its source.
                _pending_masks.append((scene, items, original, sources, None, False, False))
                for it, name, source in zip(items, original, sources):
                    if name.startswith("//"):
                        it.mask_file = str(source)
            settings.status = "Could not move masks. Original paths retained."
            print("CryptoFiner mask transfer:", exc)


def _finish_masks(filepath, success):
    pending = _pending_masks[:]
    _pending_masks.clear()
    saved = success and bool(filepath) and Path(bpy.data.filepath) == Path(filepath)
    for scene, items, original, sources, batch, temp, promoted in pending:
        if not saved:  # Save a Copy keeps the current document and its paths.
            for it, path in zip(items, original):
                it.mask_file = path
        if batch is None:
            continue
        try:
            if not success:
                if promoted:
                    managed_files.commit_masks(managed_files.working_scope(filepath, scene.name),
                                               *batch, collect=False)
                else:
                    managed_files._retire(*batch)
                continue
            # Copies, linked scenes and numbered backups can all outlive this save.
            managed_files.commit_masks((filepath, scene.name), *batch, collect=False)
        except OSError as exc:
            # A successful Blender save may already refer to these PNGs.
            scene.crypto_color.status = "Mask cleanup deferred: %s" % exc
            continue
        if saved and temp:
            try:
                if sources[0].parent not in working_protected():
                    managed_files.release_temp(scene.session_uid, sources)
                if _temporary_render and _mask_source == _source_key(scene):
                    render = _RenderFiles(scene.crypto_color)
                    render.files = managed_files.transfer_render(_temporary_render, render.folder)
                    if render.files:
                        render.publish(scene)
                    else:
                        render.discard()
                    _temporary_render.clear()
            except OSError as exc:
                print("CryptoFiner temporary transfer deferred:", exc)


@persistent
def _saved_masks(filepath, *_):
    _finish_masks(filepath, True)


@persistent
def _failed_masks(filepath, *_):
    _finish_masks(filepath, False)


@persistent
def _on_load(*_):
    """A file saved with an active grade, opened without its UI, gets default 3D views."""
    _psd_builds.clear()
    _migrate_saved_fills()
    _temporary_render.clear()
    _current_renders.clear()
    managed_files.release_renders()
    _reset_render()
    scene = bpy.context.scene
    if scene and grade.is_on(scene):
        grade.set_viewports("ALWAYS")


def _reset_render():
    global _render_scene, _render_active, _render_failed, display_prefix, _render_config, _pass_data
    _render_config = _pass_data = None
    display_prefix = None
    _finish_prefix_capture(False)
    _render_scene, _render_active, _render_failed = None, False, False
    _rendered.clear()
    _read_started.clear()
    _invalidate_reads()


def register():
    managed_files.start_recovery()
    for c in classes:
        bpy.utils.register_class(c)
    bpy.app.handlers.render_init.append(_on_render_start)
    bpy.app.handlers.render_cancel.append(_on_render_cancel)
    bpy.app.handlers.render_complete.append(_on_render_done)
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.handlers.save_pre.append(_save_masks)
    bpy.app.handlers.save_post.append(_saved_masks)
    bpy.app.handlers.save_post_fail.append(_failed_masks)
    bpy.app.timers.register(_migrate_saved_fills, first_interval=0.1)  # installed over an open file


def unregister():
    _psd_builds.clear()
    _current_renders.clear()
    managed_files.release_renders()
    if bpy.app.timers.is_registered(_migrate_saved_fills):
        bpy.app.timers.unregister(_migrate_saved_fills)
    bpy.app.handlers.load_post.remove(_on_load)
    bpy.app.handlers.save_pre.remove(_save_masks)
    bpy.app.handlers.save_post.remove(_saved_masks)
    bpy.app.handlers.save_post_fail.remove(_failed_masks)
    _reset_render()
    bpy.app.handlers.render_init.remove(_on_render_start)
    bpy.app.handlers.render_cancel.remove(_on_render_cancel)
    bpy.app.handlers.render_complete.remove(_on_render_done)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
