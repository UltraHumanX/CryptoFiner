"""Exercise the platform boundaries without touching Photoshop or the clipboard."""
import ctypes as ct
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import clipboard_image
import photoshop


class OutputFailures(unittest.TestCase):
    def test_partial_clipboard_transfer(self):
        for missing, name in ((100, "PNG"), (17, "DIBV5"), (None, None)):
            api = Mock()
            api.RegisterClipboardFormatW.return_value = 100
            api.GetClipboardSequenceNumber.return_value = 7
            api.GlobalAlloc.side_effect = [1, 2]
            api.GlobalLock.return_value = 1
            api.SetClipboardData.side_effect = lambda kind, handle: 0 if kind == missing else handle
            with patch.object(ct, "WinDLL", return_value=api, create=True), patch.object(ct, "memmove"):
                if missing:
                    with self.assertRaisesRegex(OSError, name):
                        clipboard_image.publish((b"png", b"dib"), 7)
                    api.GlobalFree.assert_called_once_with(1 if missing == 100 else 2)
                else:
                    clipboard_image.publish((b"png", b"dib"), 7)
                    api.GlobalFree.assert_not_called()
            api.CloseClipboard.assert_called_once()

    @unittest.skipUnless(shutil.which("node"), "The ExtendScript mock requires Node.js")
    def test_psd_target_and_save_receipt(self):
        js = r"""
const vm = require("vm"), assert = require("assert");
const {common, append, build} = JSON.parse(require("fs").readFileSync(0, "utf8"));
const run = body => vm.runInNewContext(common.replace(/^#target.*$/m,"") + body, ctx);
const unit = {as: () => 10};
function File(p) {
    this.fsName = p;
    this.exists = p !== "alternate.psd";
    this.open = () => true;
    this.write = text => receipt = text;
    this.close = () => {};
}
const doc = name => ({name, fullName:new File(name), layerSets:[{name:"Blender Colors"}],
    artLayers:[{name:"Render previous",visible:true}], width:unit, height:unit, bitsPerChannel:8});
const other = doc("unrelated.psd"), target = doc("intended.psd");
let recipient = null, receipt = null;
const src = {width:unit, height:unit, mode:"RGB", bitsPerChannel:8, layerSets:{add:()=>({})},
    activeLayer:{duplicate:d=>{recipient=d;return {move:()=>{}}}}, close:()=>{},
    saveAs:f=>{src.fullName=f;app.documents.push(src)}};
const app = {activeDocument:other, documents:[other,target], preferences:{},
    open:f=>{assert.equal(f.fsName,"beauty.png");return src}};
const ctx = {app, File, PhotoshopSaveOptions:function(){}, DialogModes:{}, Units:{}, DocumentMode:{RGB:"RGB"},
    ColorProfile:{}, ElementPlacement:{}, SaveOptions:{}, DATA:{psd:"intended.psd", psdAlt:"alternate.psd",
    receipt:"saved.txt", beauty:"beauty.png", group:"Blender Colors", renderPrefix:"Render",
    beautyName:"Render new", items:[], aces:false}};
assert(!run(append).startsWith("ERROR:"));
assert.strictEqual(recipient,target);
assert(other.artLayers[0].visible && !target.artLayers[0].visible);
target.saved = false;
assert.equal(run(build),"");
assert.equal(src.fullName.fsName,"alternate.psd");
assert.equal(receipt,"alternate");
receipt = null;
assert(run(build).startsWith("ERROR:"));
assert.equal(receipt,null);
app.documents = [other];
assert.equal(run(build),"");
assert.equal(receipt,"primary");
"""
        result = subprocess.run(["node", "-e", js], text=True, capture_output=True, input=json.dumps(
            dict(common=photoshop.JSX_COMMON, append=photoshop.JSX_APPEND, build=photoshop.JSX_BUILD)))
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
