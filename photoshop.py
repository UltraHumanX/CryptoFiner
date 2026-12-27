"""Talk to Photoshop: generate ExtendScript and run it through COM (Windows)
or AppleScript (macOS). No Photoshop plugin is needed on the other side."""

import json
import os
import subprocess
import sys
import threading

JSX_COMMON = r"""
#target photoshop
// Hand the error back to Blender, which shows it. No alert(): a modal dialog
// would block Photoshop until someone clicks it. Anything else a script
// returns is shown in Blender as information.
function fail(msg) {
    return "ERROR: " + msg;
}
var WARNINGS = [];

function cTID(s) { return charIDToTypeID(s); }
function sTID(s) { return stringIDToTypeID(s); }

function rgbDesc(c) {
    var d = new ActionDescriptor();
    d.putDouble(cTID('Rd  '), c[0]);
    d.putDouble(cTID('Grn '), c[1]);
    d.putDouble(cTID('Bl  '), c[2]);
    return d;
}

// New Solid Color fill layer; an active selection becomes its layer mask.
function makeSolidFill(name, c) {
    var desc = new ActionDescriptor();
    var ref = new ActionReference();
    ref.putClass(sTID('contentLayer'));
    desc.putReference(cTID('null'), ref);
    var layer = new ActionDescriptor();
    layer.putString(cTID('Nm  '), name);
    var fill = new ActionDescriptor();
    fill.putObject(cTID('Clr '), cTID('RGBC'), rgbDesc(c));
    layer.putObject(cTID('Type'), sTID('solidColorLayer'), fill);
    desc.putObject(cTID('Usng'), sTID('contentLayer'), layer);
    executeAction(cTID('Mk  '), desc, DialogModes.NO);
    return app.activeDocument.activeLayer;
}

function setSolidColor(c) {
    var desc = new ActionDescriptor();
    var ref = new ActionReference();
    ref.putEnumerated(sTID('contentLayer'), cTID('Ordn'), cTID('Trgt'));
    desc.putReference(cTID('null'), ref);
    var fill = new ActionDescriptor();
    fill.putObject(cTID('Clr '), cTID('RGBC'), rgbDesc(c));
    desc.putObject(cTID('T   '), sTID('solidColorLayer'), fill);
    executeAction(cTID('setd'), desc, DialogModes.NO);
}

function readBinary(f) {
    f.encoding = 'BINARY';
    if (!f.open('r')) throw new Error("Cannot open " + f.fsName);
    var data = f.read();
    f.close();
    return data;
}

// Color Lookup adjustment layer loaded with a .cube file (and its .icc next to it).
function makeColorLookup(name, cubePath) {
    var desc = new ActionDescriptor();
    var ref = new ActionReference();
    ref.putClass(cTID('AdjL'));
    desc.putReference(cTID('null'), ref);
    var layer = new ActionDescriptor();
    layer.putString(cTID('Nm  '), name);
    layer.putObject(cTID('Type'), sTID('colorLookup'), new ActionDescriptor());
    desc.putObject(cTID('Usng'), cTID('AdjL'), layer);
    executeAction(cTID('Mk  '), desc, DialogModes.NO);
    var adj = app.activeDocument.activeLayer;

    var f = new File(cubePath);
    var data = readBinary(f);
    // Photoshop renders the layer from a compiled ICC device link ('profile');
    // the .cube text is only stored. Scripts must supply both.
    var icc = readBinary(new File(cubePath.replace(/\.cube$/i, '.icc')));
    var set = new ActionDescriptor();
    var target = new ActionReference();
    target.putEnumerated(cTID('AdjL'), cTID('Ordn'), cTID('Trgt'));
    set.putReference(cTID('null'), target);
    var lut = new ActionDescriptor();
    lut.putEnumerated(sTID('lookupType'), sTID('colorLookupType'), sTID('3DLUT'));
    lut.putString(cTID('Nm  '), f.name);
    lut.putBoolean(sTID('dither'), true);
    lut.putData(sTID('profile'), icc);
    lut.putEnumerated(sTID('LUTFormat'), sTID('LUTFormatType'), sTID('LUTFormatCUBE'));
    lut.putString(sTID('LUT3DFileName'), f.name);
    lut.putData(sTID('LUT3DFileData'), data);
    set.putObject(cTID('T   '), sTID('colorLookup'), lut);
    try {
        executeAction(cTID('setd'), set, DialogModes.NO);
    } catch (e) {
        WARNINGS.push("Color Lookup created but the LUT failed to load (" + e + "). " +
                      "Open the layer and choose " + f.fsName);
    }
    return adj;
}

function findOpenDoc(path) {
    var target = new File(path).fsName;
    for (var i = 0; i < app.documents.length; i++) {
        try {
            var actual = app.documents[i].fullName.fsName;
            if (actual == target || (File.fs == "Windows" && actual.toLowerCase() == target.toLowerCase()))
                return app.documents[i];
        } catch (e) {} // unsaved document has no fullName
    }
    return null;
}

function findGroup(doc, name) {
    for (var i = 0; i < doc.layerSets.length; i++)
        if (doc.layerSets[i].name == name) return doc.layerSets[i];
    return null;
}

function findLayer(group, name) {
    for (var i = 0; i < group.artLayers.length; i++)
        if (group.artLayers[i].name == name) return group.artLayers[i];
    return null;
}

// Searches sub-groups too: the user may sort the fills into folders.
function findLayerDeep(set, name) {
    for (var i = 0; i < set.layers.length; i++) {
        var l = set.layers[i];
        if (l.name == name) return l;
        if (l.typename == "LayerSet") {
            var found = findLayerDeep(l, name);
            if (found) return found;
        }
    }
    return null;
}

// Select by a mask PNG (soft edges included).
function loadMask(doc, path) {
    var maskDoc = app.open(new File(path));
    app.activeDocument = maskDoc;
    if (maskDoc.mode != DocumentMode.GRAYSCALE) maskDoc.changeMode(ChangeMode.GRAYSCALE);
    var alpha = maskDoc.channels[0].duplicate(doc);
    maskDoc.close(SaveOptions.DONOTSAVECHANGES);
    app.activeDocument = doc;
    doc.selection.load(alpha, SelectionType.REPLACE);
    alpha.remove();
}

// Solid Color fill in mode Color on top of the group, masked by the item's mask PNG.
function addFill(doc, group, it, opacity) {
    loadMask(doc, it.mask);
    doc.activeLayer = group;
    var layer = makeSolidFill(it.name, it.color);
    layer.move(group, ElementPlacement.INSIDE);
    layer.blendMode = BlendMode.COLORBLEND; // the DOM name of the "Color" mode
    layer.opacity = opacity;
    layer.visible = it.enabled;
    doc.selection.deselect();
    return layer;
}

function px(v) { return Math.round(v.as("px")); }
"""


def _pixel_script(body, *, temporary_source=False):
    """Run a pixel-based command, preserving ExtendScript's error line numbers."""
    declare = "    var src = null;\n" if temporary_source else ""
    close = "        if (src) src.close(SaveOptions.DONOTSAVECHANGES);\n" if temporary_source else ""
    return r"""
(function () {
    var oldDialogs = app.displayDialogs;
    var oldUnits = app.preferences.rulerUnits;
    app.displayDialogs = DialogModes.NO;
    app.preferences.rulerUnits = Units.PIXELS;
""" + declare + "    try {" + body + r"""    } catch (e) {
        return fail(e + (e.line ? " (line " + e.line + ")" : ""));
    } finally {
""" + close + r"""        app.displayDialogs = oldDialogs;
        app.preferences.rulerUnits = oldUnits;
    }
})();
"""


JSX_BUILD = _pixel_script(r"""
        var psdPath = DATA.psd;
        var existing = findOpenDoc(psdPath);
        if (existing) {
            if (existing.saved) existing.close(SaveOptions.DONOTSAVECHANGES);
            else {
                psdPath = DATA.psdAlt;
                if (new File(psdPath).exists || findOpenDoc(psdPath))
                    return fail("The alternate PSD already exists. Try again.");
            }
        }
        var doc = app.open(new File(DATA.beauty));
        if (doc.mode != DocumentMode.RGB) doc.changeMode(ChangeMode.RGB);
        // Assign (not convert): the pixels already are what the display should get.
        try { doc.colorProfileName = DATA.profile; } catch (e) {}
        doc.activeLayer.name = DATA.beautyName;
        // Stack, bottom to top: render, view LUT, colours. The fills work on the
        // display image, so a hex from the brand guide shows as that hex.
        if (DATA.lut) makeColorLookup(DATA.lutName, DATA.lut);
        var group = doc.layerSets.add();
        group.name = DATA.group;

        for (var i = 0; i < DATA.items.length; i++)
            addFill(doc, group, DATA.items[i], DATA.opacity);
        var opts = new PhotoshopSaveOptions();
        opts.layers = true;
        opts.embedColorProfile = true; // the file must say it is sRGB on every machine
        doc.saveAs(new File(psdPath), opts, false);
        // A configured executable has no return channel. Only acknowledge
        // the document that Photoshop actually saved, after saveAs succeeds.
        if (DATA.receipt) {
            if (findOpenDoc(psdPath) != doc) return fail("Could not verify the saved PSD.");
            var receipt = new File(DATA.receipt);
            if (!receipt.open("w")) return fail("Could not confirm the saved PSD.");
            try { receipt.write(psdPath == DATA.psd ? "primary" : "alternate"); }
            finally { receipt.close(); }
        }
        return WARNINGS.length ? "Warning: " + WARNINGS.join("\n") : "";
""")

JSX_UPDATE = r"""
(function () {
    var oldDialogs = app.displayDialogs;
    app.displayDialogs = DialogModes.NO;
    try {
        var doc = findOpenDoc(DATA.psd);
        if (!doc) {
            var f = new File(DATA.psd);
            if (!f.exists) return fail("Send a render to Photoshop first");
            doc = app.open(f);
        }
        app.activeDocument = doc;
        var group = findGroup(doc, DATA.group);
        if (!group) return fail("Missing group '" + DATA.group + "'");
        var keep = doc.activeLayer;
        var missing = [];
        for (var i = 0; i < DATA.items.length; i++) {
            var it = DATA.items[i];
            var layer = findLayer(group, it.name);
            if (!layer) { missing.push(it.name); continue; }
            doc.activeLayer = layer;
            setSolidColor(it.color);
            layer.visible = it.enabled;
        }
        try { doc.activeLayer = keep; } catch (e) {}
        if (missing.length) return fail("Missing layers for " + missing.join(", ") +
                                        ". Send the render again to add them");
        return "";
    } catch (e) {
        return fail(e + (e.line ? " (line " + e.line + ")" : ""));
    } finally {
        app.displayDialogs = oldDialogs;
    }
})();
"""

JSX_APPEND = r"""
// Add a new render to a PSD built earlier without touching what is there: the
// render goes right above the previous one (which is hidden, not deleted), so
// the user's own layers above it apply to it too; only masks that have no fill
// yet get one.
function topLayers(doc, test) {
    var out = [];
    for (var i = 0; i < doc.artLayers.length; i++)
        if (test(doc.artLayers[i].name)) out.push(doc.artLayers[i]);
    return out; // top to bottom
}
""" + _pixel_script(r"""
        var doc = findOpenDoc(DATA.psd);
        if (!doc) {
            var f = new File(DATA.psd);
            if (!f.exists) return fail("Missing file " + f.fsName + ". Select New PSD to rebuild");
            doc = app.open(f);
        }
        app.activeDocument = doc;
        var group = findGroup(doc, DATA.group);
        if (!group) return fail("Document " + doc.name + " has no group '" + DATA.group + "'. Select New PSD to rebuild");
        var luts = topLayers(doc, function (n) { return n.indexOf("View: ") == 0; });
        if (DATA.aces != (luts.length > 0))
            return fail(doc.name + (DATA.aces ? " has no LUT but ACES is active"
                                              : " uses a LUT but Display sRGB is active") +
                        ". Select New PSD to rebuild");
        var renders = topLayers(doc, function (n) { return n.indexOf(DATA.renderPrefix) == 0; });

        src = app.open(new File(DATA.beauty));
        if (px(src.width) != px(doc.width) || px(src.height) != px(doc.height))
            return fail("Render " + px(src.width) + "×" + px(src.height) + ", document " + doc.name + " " +
                        px(doc.width) + "×" + px(doc.height) + ". Masks will not align. " +
                        "Select New PSD to rebuild");
        if (src.mode != DocumentMode.RGB) src.changeMode(ChangeMode.RGB);
        if (src.bitsPerChannel != doc.bitsPerChannel) src.bitsPerChannel = doc.bitsPerChannel;
        // Assign the PSD's profile so the pixels arrive as they are, unconverted.
        try {
            if (doc.colorProfileType == ColorProfile.NONE) src.colorProfileType = ColorProfile.NONE;
            else src.colorProfileName = doc.colorProfileName;
        } catch (e) {}
        if (src.activeLayer.isBackgroundLayer) src.activeLayer.isBackgroundLayer = false;
        var render = src.activeLayer.duplicate(doc, ElementPlacement.PLACEATBEGINNING);
        src.close(SaveOptions.DONOTSAVECHANGES);
        src = null;
        app.activeDocument = doc;
        render.name = DATA.beautyName;
        if (renders.length) render.move(renders[0], ElementPlacement.PLACEBEFORE);
        else render.move(luts.length ? luts[luts.length - 1] : group, ElementPlacement.PLACEAFTER);
        for (var i = 0; i < renders.length; i++) renders[i].visible = false;

        var added = [], kept = 0;
        for (var i = 0; i < DATA.items.length; i++) {
            var it = DATA.items[i];
            if (findLayerDeep(group, it.name)) { kept++; continue; }
            addFill(doc, group, it, DATA.opacity);
            added.push(it.name);
        }
        doc.activeLayer = render;
        var lines = [doc.name + ": new layer «" + DATA.beautyName + "»" +
                     (renders.length ? ", previous render hidden" : "")];
        lines.push(added.length ? "New masks (" + added.length + "): " + added.join(", ")
                                : "No new masks");
        if (kept) lines.push("Preserved fills: " + kept);
        lines.push("Review the document and save it manually");
        return lines.concat(WARNINGS).join("\n");
""", temporary_source=True)


JSX_MASKS = r"""
// Every mask as its own opaque layer, the object white on black, in a hidden
// group: ready to copy into a layer mask.
// Goes into the document on screen when it is the render's size (the built PSD
// or the user's own), else into a new document opened from the render.""" + _pixel_script(r"""
        function fits(d) { return px(d.width) == DATA.width && px(d.height) == DATA.height; }
        var doc = null;
        if (!DATA.fresh && app.documents.length && fits(app.activeDocument)) doc = app.activeDocument;
        if (!doc && !DATA.fresh && DATA.psd) {
            doc = findOpenDoc(DATA.psd);
            if (doc && !fits(doc)) doc = null;
        }
        if (!doc) {
            // A copy with no file behind it: "build" and "append" open beauty.png
            // again and would otherwise get this document back.
            var png = findOpenDoc(DATA.beauty), opened = !png;
            if (opened) png = app.open(new File(DATA.beauty));
            doc = png.duplicate(DATA.title);
            if (opened) png.close(SaveOptions.DONOTSAVECHANGES);
            if (doc.mode != DocumentMode.RGB) doc.changeMode(ChangeMode.RGB);
            try { doc.colorProfileName = DATA.profile; } catch (e) {}
            doc.activeLayer.name = DATA.renderName || "Render";
        }
        app.activeDocument = doc;

        var group = findGroup(doc, DATA.group);
        var fresh = !group;
        if (fresh) {
            doc.activeLayer = doc.layers[0];
            group = doc.layerSets.add();
            group.name = DATA.group;
            group.move(doc.layers[0], ElementPlacement.PLACEBEFORE);
        }
        var shown = group.visible;
        group.visible = true; // a hidden layer can't be filled
        var white = new SolidColor(), black = new SolidColor();
        white.rgb.red = white.rgb.green = white.rgb.blue = 255;
        black.rgb.red = black.rgb.green = black.rgb.blue = 0;
        var added = 0, kept = 0;
        for (var i = 0; i < DATA.items.length; i++) {
            var it = DATA.items[i];
            if (findLayerDeep(group, it.name)) { kept++; continue; }
            var layer = group.artLayers.add();
            layer.name = it.name;
            doc.selection.selectAll();
            doc.selection.fill(black);
            loadMask(doc, it.mask);
            doc.selection.fill(white);
            doc.selection.deselect();
            added++;
        }
        doc.activeLayer = group; // before hiding: selecting a layer shows it
        group.visible = fresh ? false : shown;
        var lines = [doc.name + ": group «" + DATA.group + "», new masks " + added +
                     (kept ? ", existing " + kept : "")];
        lines.push("Copy the grayscale mask layer and paste it into a layer mask");
        lines.push("Document has not been saved");
        return lines.join("\n");
""")


JSX_TAG = r"""
(function () {
    if (!app.documents.length) return fail("No document open in Photoshop");
    var doc = app.activeDocument;
    var lines = ["Document: " + doc.name];
    if (doc.colorProfileType == ColorProfile.NONE) {
        // Untagged: it is shown in the working space, so assigning that keeps the look.
        doc.colorProfileType = ColorProfile.WORKING;
        lines.push("Assigned profile " + doc.colorProfileName +
                   ". Press Ctrl+S to save");
    } else {
        lines.push("Embedded profile: " + doc.colorProfileName + ". No changes made");
    }
    if (doc.colorProfileName != DATA.profile)
        lines.push("Warning: profile differs from " + DATA.profile + ". Use Export sRGB for sharing");
    lines.push("Photoshop color settings: " + app.colorSettings);
    return lines.join("\n");
})();
"""

JSX_EXPORT = r"""
(function () {
    if (!app.documents.length) return fail("No document open in Photoshop");
    var doc = app.activeDocument;
    var base;
    try { base = doc.fullName.fsName.replace(/\.[^.\\\/]+$/, ""); }
    catch (e) { return fail("Save the document before exporting"); }
    var oldDialogs = app.displayDialogs;
    app.displayDialogs = DialogModes.NO;
    var copy = null;
    try {
        var untagged = doc.colorProfileType == ColorProfile.NONE;
        copy = doc.duplicate(doc.name + " sRGB", true); // merged: adjustments and LUT baked in
        if (untagged) copy.colorProfileType = ColorProfile.WORKING;
        var from = copy.colorProfileName;
        if (from != DATA.profile) copy.convertProfile(DATA.profile, Intent.RELATIVECOLORIMETRIC, true, true);
        if (copy.bitsPerChannel != BitsPerChannelType.EIGHT) copy.bitsPerChannel = BitsPerChannelType.EIGHT;
        var file;
        if (DATA.format == "JPEG") {
            file = new File(base + "_sRGB.jpg");
            var opts = new JPEGSaveOptions();
            opts.quality = 11;
            opts.embedColorProfile = true;
            copy.saveAs(file, opts, true);
        } else {
            // DOM PNGSaveOptions can't embed the ICC profile; the Save As action can.
            file = new File(base + "_sRGB.png");
            var png = new ActionDescriptor();
            png.putEnumerated(sTID('method'), sTID('PNGMethod'), sTID('quick'));
            png.putEnumerated(sTID('PNGInterlaceType'), sTID('PNGInterlaceType'), sTID('PNGInterlaceNone'));
            png.putEnumerated(sTID('PNGFilter'), sTID('PNGFilter'), sTID('PNGFilterAdaptive'));
            png.putInteger(sTID('compression'), 6);
            var save = new ActionDescriptor();
            save.putObject(sTID('as'), sTID('PNGFormat'), png);
            save.putPath(sTID('in'), file);
            save.putBoolean(sTID('copy'), true);
            save.putBoolean(sTID('embedProfiles'), true);
            executeAction(sTID('save'), save, DialogModes.NO);
        }
        return "Saved: " + file.fsName + "\n" + from +
               (from != DATA.profile ? " → " + DATA.profile : "") + ", 8-bit, embedded profile";
    } catch (e) {
        return fail(e + (e.line ? " (line " + e.line + ")" : ""));
    } finally {
        if (copy) copy.close(SaveOptions.DONOTSAVECHANGES);
        app.displayDialogs = oldDialogs;
    }
})();
"""


def tag_script(path, data):
    write_script(path, data, JSX_TAG)


def export_script(path, data):
    write_script(path, data, JSX_EXPORT)


def write_script(path, data, body):
    # json.dumps with ensure_ascii gives an ES3-valid object literal. The BOM
    # makes ExtendScript read the messages as UTF-8, not the ANSI code page.
    with open(path, "w", encoding="utf-8-sig", newline="\n") as f:
        f.write(JSX_COMMON)
        f.write("var DATA = %s;\n" % json.dumps(data, ensure_ascii=True))
        f.write(body)


def build_script(path, data):
    write_script(path, data, JSX_BUILD)


def update_script(path, data):
    write_script(path, data, JSX_UPDATE)


def append_script(path, data):
    write_script(path, data, JSX_APPEND)


def masks_script(path, data):
    write_script(path, data, JSX_MASKS)


def _com_server(progid):
    """Executable registered for a COM ProgID, or None if it is gone."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + "\\CLSID") as k:
            clsid = winreg.QueryValue(k, None)
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "CLSID\\%s\\LocalServer32" % clsid) as k:
            cmd = winreg.QueryValue(k, None)
    except OSError:
        return None
    exe = cmd.split('"')[1] if cmd.startswith('"') else cmd.split(" /")[0].strip()
    return exe if os.path.isfile(exe) else None


def windows_targets():
    """[(progid, exe)] of installed Photoshops, newest first. Uninstalled
    versions often leave their ProgIDs behind, and Photoshop 2026 registers
    only versioned ids, so plain "Photoshop.Application" can't be trusted."""
    found = []
    for progid in ["Photoshop.Application.%d" % v for v in range(400, 50, -1)] + ["Photoshop.Application"]:
        exe = _com_server(progid)
        if exe and all(exe != e for _, e in found):
            found.append((progid, exe))
    return found


class Job:
    """Photoshop runs the script in the background; `error` is set if it
    failed, `result` holds what a successful script returned."""

    def __init__(self):
        self.done = False
        self.error = ""
        self.result = ""


def _run_job(job, cmd, encoding):
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode != 0:
            out = (p.stderr or p.stdout).decode(encoding, "replace").strip()
            job.error = out or "exit code %d" % p.returncode
        else:
            job.result = p.stdout.decode(encoding, "replace").strip()
            if job.result.startswith("ERROR: "):  # osascript passes the result through
                job.error, job.result = job.result[7:], ""
    except subprocess.TimeoutExpired:
        job.error = "Photoshop timed out after 15 minutes"
    except OSError as e:
        job.error = str(e)
    finally:
        job.done = True


def _mac_command(jsx_path, exe_path):
    # Photoshop 2027 rejects both inline POSIX file references (-1728)
    # and direct alias arguments (8800). Read the generated JSX as UTF-8.
    target = 'application id "com.adobe.Photoshop"'
    if exe_path:
        target = 'application ' + json.dumps(exe_path, ensure_ascii=False)
    script = f"""on run argv
    set jsxFile to (POSIX file (item 1 of argv)) as alias
    set jsxText to read jsxFile as «class utf8»
    with timeout of 890 seconds
        tell {target} to do javascript jsxText
    end timeout
end run"""
    return ["/usr/bin/osascript", "-e", script, jsx_path]


def run(jsx_path, exe_path=""):
    """Run the script in Photoshop without blocking Blender. Returns a Job."""
    jsx_path = os.path.abspath(jsx_path)
    job = Job()
    if sys.platform == "win32":
        if exe_path:
            subprocess.Popen([exe_path, jsx_path])
            job.done = True
            return job
        targets = windows_targets()
        if not targets:
            raise RuntimeError("Set the Photoshop executable in add-on preferences")
        vbs = os.path.splitext(jsx_path)[0] + ".vbs"
        ids = ", ".join('"%s"' % p for p, _ in targets)
        with open(vbs, "w", encoding="utf-16") as f:  # UTF-16 keeps non-ASCII paths intact
            f.write("On Error Resume Next\r\n"
                    "Dim app, id\r\n"
                    "For Each id In Array(%s)\r\n"
                    "  Err.Clear\r\n"
                    "  Set app = CreateObject(id)\r\n"
                    "  If Err.Number = 0 Then Exit For\r\n"
                    "Next\r\n"
                    "If Not IsObject(app) Then\r\n"
                    "  WScript.StdErr.WriteLine \"Cannot connect to Photoshop: \" & Err.Description\r\n"
                    "  WScript.Quit 2\r\n"
                    "End If\r\n"
                    "Dim result, tries\r\n"
                    "For tries = 1 To 20\r\n"  # busy Photoshop rejects calls: retry ~10 s
                    "  Err.Clear\r\n"
                    "  result = app.DoJavaScriptFile(\"%s\")\r\n"
                    "  If Err.Number <> &H8001010A And Err.Number <> &H80010001 Then Exit For\r\n"
                    "  WScript.Sleep 500\r\n"
                    "Next\r\n"
                    "If Err.Number = &H8001010A Or Err.Number = &H80010001 Then\r\n"
                    "  WScript.StdErr.WriteLine \"Photoshop is busy. "
                    "Close open dialogs and retry\"\r\n"
                    "  WScript.Quit 5\r\n"
                    "End If\r\n"
                    "If Err.Number <> 0 Then\r\n"
                    "  WScript.StdErr.WriteLine \"Photoshop: \" & Err.Description & \" (0x\" & Hex(Err.Number) & \")\"\r\n"
                    "  WScript.Quit 3\r\n"
                    "End If\r\n"
                    "If Left(result, 7) = \"ERROR: \" Then\r\n"  # the script's own error
                    "  WScript.StdErr.WriteLine Mid(result, 8)\r\n"
                    "  WScript.Quit 4\r\n"
                    "End If\r\n"
                    "WScript.StdOut.Write result\r\n" % (ids, jsx_path.replace('"', '""')))
        cmd, encoding = ["cscript", "//nologo", "//U", vbs], "utf-16-le"  # //U: UTF-16 output
    elif sys.platform == "darwin":
        cmd, encoding = _mac_command(jsx_path, exe_path), "utf-8"
    else:
        raise RuntimeError("Photoshop runs only on Windows and macOS")
    threading.Thread(target=_run_job, args=(job, cmd, encoding), daemon=True).start()
    return job
