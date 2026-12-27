# CryptoFiner Changes

## 0.8.5 - Windows x64 and macOS on Apple Silicon (stable)

[Release](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.5) · [Windows x64](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.5/CryptoFiner-0.8.5-Windows-x64.zip) · [macOS Apple Silicon](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.5/CryptoFiner-0.8.5-macOS-arm64.zip) · [Windows source](https://github.com/UltraHumanX/CryptoFiner/tree/93eeb0292de9c8b039d834f50e130e06e87f3172) · [macOS source](https://github.com/UltraHumanX/CryptoFiner/tree/7534a681d1f79d699c7b134581fd372fdd8a9999)

**macOS fix.** Send to Photoshop now passes the script as UTF-8 text. Scenes with Windows working paths use the project folder on Mac without changing the saved Windows path.

### Relight Your Render, Object by Object

**Render once. Relight each object.** Imagine a product shot where the label is too dark, the cap catches too much light, and the glass needs a cooler tint. In 0.8.5 you can make all three changes directly in Blender’s Image Editor, without rendering the scene again.

### Edit lighting object by object

Pick an object and open **Edit Lighting**. Adjust the strength and color of up to seven contributions independently.

- **Highlights & Reflections** — soften a hot spot or bring back detail in a polished surface.
- **Direct Light & Bounce** — brighten a face or cool the light spilling into the shadows.
- **Glass Direct & Glass Indirect** — balance the light passing through glass while keeping the surrounding objects intact.
- **Emission** — dial in a glowing screen or an illuminated logo.

The panel starts with the passes that matter most for the selected object. **Show All Passes** reveals subtler contributions. Click the button on the right to mute a pass, or hold it and drag across the rows to see what each one adds. Bypass the whole lighting edit to compare with the original.

### Change a color and keep the light

**Selection Colors** builds a palette from the selected object. Pick a swatch or use the eyedropper, hold **Show Mask** to check the edges, then adjust hue, saturation and lightness. Tolerance and feather let you refine the selection while the original texture and shading come through.

### Keep the shadow when you swap the background

**BG Override** can now use the Cycles **Shadow Catcher** pass. Place a product on a new background and adjust the shadow strength to keep it grounded.

### A smoother editing workflow

- Preview lighting edits alongside curves, layered corrections, Bloom and Show Clipping on Windows and Apple Silicon.
- Move the lighting panel and color picker independently. Keep the picker open as you switch between passes.
- Set **Interface Scale** to fit your display and choose one of six animation speeds from 0.5× to 2×.
- Fine-tune **Curves & Levels** on a single object. Type exact In and Out values or right-click a point to remove it. Hold Shift while dragging sliders for precise changes.

### Spend less time waiting for previews

CryptoFiner decodes uncached object picks in the background and prepares UV data separately. When you switch from lighting to curves, the GPU preview can reuse the object crop and lighting data it already has.

### Choose how you deliver the image

**Save** opens Blender’s file browser with format options for PNG, JPEG, WebP, TIFF, OpenEXR, Radiance HDR, Targa and BMP. PNG defaults to 16-bit RGBA. CryptoFiner remembers your export folder and keeps working render data separate from finished images.

**To get started**, choose Cycles, turn on **Settings → Render & Passes → Light Passes**, and render once. Open **Objects**, pick your subject and choose **Edit Lighting**. Light passes increase EXR size. For background shadows, enable **Shadow Catcher** and set up a catcher object before rendering.

Requires Blender 5.3 or later. Download the ZIP for your platform and choose **Install from Disk** in Blender Preferences.

## 0.8.4 - Windows x64 and macOS on Apple Silicon (stable)

[Release](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.4) · [Windows x64](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.4/CryptoFiner-0.8.4-Windows-x64.zip) · [macOS Apple Silicon](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.4/CryptoFiner-0.8.4-macOS-arm64.zip) · [Source](https://github.com/UltraHumanX/CryptoFiner/tree/7beaed2ddd1da83d38d2612c99a42c36834b5044)

### Adaptive Preview Resolution & Background Export

**Adaptive preview resolution keeps layered edits responsive.** Place a high-resolution label on a small part of your render and CryptoFiner uses a smaller texture for the live preview. Scale the label up and the preview gains detail. **Final output always uses the original image at full resolution.**

- **Place artwork directly on the render.** Move, rotate and scale an image fill with on-canvas handles, or use the Placement controls for precise adjustments.
- **Choose what happens to the background.** Turn on **Include in Output** to include a solid color, gradient or image when you copy to the clipboard or save a PNG. Leave it off to keep the background in the preview only. EXR and Photoshop output are unchanged.
- **See which passes you need.** The viewport now shows what’s missing on the active view layer. **Enable Required Passes** sets up Combined, the selected Cryptomatte type and UV when needed. You decide when to render.
- **Find grading controls faster.** Offset now sits in **Light & Color**, and **Show Clipping** is next to **Preview**. A quiet notice explains temporary color shifts during rendering and clears when you finish or cancel.

## 0.8.3 - Windows x64 and macOS on Apple Silicon (stable)

### Faster GPU Previews on Windows & Mac

- Cancel pending fade migration when disabling CryptoFiner immediately after enabling it, preventing a Blender error.
- Bring the Windows Vulkan and Apple Silicon Metal preview improvements together in one source revision.
- On Windows, sparse previews skip layers and masks outside each 32 × 32 pixel tile and reuse unchanged textures during slider edits. Dense scenes retain the full scan.
- On Apple Silicon, larger preview budgets support 3000 × 3000 RGBA frames. Direct Image pass-through can keep a preceding compositor group’s separate file output active.
- On macOS, Command with the arrow keys gives a tenfold numeric step, Command+Delete restores the default, and Command-click removes an interior curve point.
- Keep native Rust processing, Metal previews, AppKit scrolling and Image Editor transparency alignment on Apple Silicon. New Mac installations default to 85% interface scale.
- Show short notification titles with actionable details, identify scenes with missing cameras, and keep the ends of long file and preset names visible.

## 0.8.2 - Live Preview Performance (pre-release)

[Download for Blender 5.3+](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.2) · [Windows x64 source](https://github.com/UltraHumanX/CryptoFiner/tree/source/307c6e427c83) · [Apple Silicon source](https://github.com/UltraHumanX/CryptoFiner/tree/source/8ff2bf1a27f1)

### Windows x64 · Vulkan

- In scenes with separated objects, the GPU skips layers and masks outside each 32 × 32 pixel tile. Dense scenes retain the previous processing path.
- Slider adjustments reuse unchanged curve and layer textures. Preview resolution and final compositing stay the same.

### macOS on Apple Silicon · Metal

- Larger preview budgets keep 3000 × 3000 RGBA frames interactive. A preceding compositor group can pass Image directly through while saving a separate file output. Groups that change the image still use Blender’s compositor.
- Use Command with Left or Right on a focused slider, or Up or Down in a numeric field, for a tenfold step. Command+Delete restores the field default. Command-click removes an interior curve point. Control+Arrow stays available to macOS.

## 0.8.1 - Windows x64 and macOS on Apple Silicon (pre-release)

[Download for Blender 5.3+](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.1) · [Mac build source](https://github.com/UltraHumanX/CryptoFiner/tree/source/142c9b3b95f9)

### New on macOS

- **Native Apple Silicon support.** CryptoFiner now runs on ARM64 Macs with a native Rust core and Metal GPU previews.
- **Faster previews in complex scenes.** Metal can skip masks and layer operations that do not affect the area being drawn.
- **Trackpad scrolling.** Panels and menus use AppKit for scrolling and edge bounce. Scrolling over a panel that already shows all its content leaves the image in place.
- **Consistent transparency previews.** The checkerboard stays aligned with Blender’s Image Editor while you edit and use Compare.
- **Interface scale.** New Mac installations default to 85%. Windows keeps its 100% default. Existing preferences are preserved.

The Mac build requires Apple Silicon. Photoshop integration on macOS has not yet been tested.

### Improvements on both platforms

- Panel notifications now show short titles with details or next steps on a second line. Long messages wrap around the space reserved for buttons.
- Missing camera warnings identify the affected scene and explain how to fix it.
- Long file and preset names keep their endings visible so you can tell similar versions apart.

## 0.8.0 - Windows x64

### Biggest Performance Jump

We've reworked the GPU preview pipeline to make editing faster and more responsive, especially in complex scenes with multiple objects and layers.

#### Performance Improvements

- **GPU Preview Handoff** — switch between sliders, opacity, gradients and color stops without waiting for the previous compositor update to finish.
- **Smarter GPU Caching** — reuse existing preview data across consecutive edits.
- **Reduced Memory Usage** — more compact color buffers and textures without sacrificing image quality.
- **Selective Processing** — skip fully transparent layer stacks and avoid unnecessary compositor updates.
- **Faster Compare** — GPU-accelerated editing remains available in split Compare mode.
- **Optimized Curves** — fewer redundant calculations while dragging control points.

#### Precision Keyboard Controls

Fine-tune your adjustments directly from the keyboard.

- **← / →** — adjust the focused slider.
- **↑ / ↓** — adjust values inside numeric fields.
- **Shift** — finer adjustments.
- **Ctrl** — larger steps.

#### Quality of Life

- Refined mask selection shimmer.
- Smoother eyedropper tracking and persistent magnifier.
- Preset deletion with inline confirmation.
- Improved slider focus and object highlighting.
- Various interface and interaction fixes.

## 0.7.8-rc.1 - Windows x64 prerelease

- Adjust focused sliders with Left and Right. Hold Shift for finer steps or Ctrl for larger steps. In numeric fields, use Up and Down to change the value while Left and Right move the caret.
- Follow mask selection with a softer shimmer that leaves exported pixels unchanged.
- Drag Curves points with fewer preview calculations and keep the final position on release.
- Dismiss Blend Mode menus without leaving clickable rows behind during the closing animation.

## 0.7.7 - Windows x64

- Use the GPU color picker for solid fills and gradient stops. Edit RGB, HSV, HSL and HEX values inline and sample colors with the magnifying eyedropper.
- Scrub gradient stop position and opacity directly in each row. Save opacity with custom palette colors.
- Move and fold tool windows independently. Keep the main panel compact while editing a fill.
- Load project image previews progressively and reuse compatible preview data when deleting layers.

## 0.7.5 - Windows x64

- Compare grip attraction follows image zoom with a radius of 1200 image pixels and tracks the pointer during UV edits. Toggle it in Global > Advanced Settings > Compare Grip Magnet.
- Switches stretch on capture and rebound on release. Fold the panel in 400 ms with a softer rebound and a small pulse on expansion.

- Choose an interface scale from 70% to 125% in Global > Advanced Settings. New installations and section resets use 100%.
- Preview layer blend modes on hover using prepared GPU data. Click to apply, or leave the menu to restore the saved mode. Preview is unavailable during Compare, clipping and upstream preserve-lighting tint changes.
- Keep existing object data visible when changing render passes. Click the output path or Browse to choose a directory.
- Introduce custom icons, expandable color palettes, a smoother Compare handle and circular notification reveals with high-contrast actions.
- Retire the duplicate Image Editor sidebar. The 3D Viewport panel remains available.

## 0.6.8 - Windows x64

- Remove obsolete mask files and their empty folders after successful replacement, including across Blender sessions when ownership records are available.
- Keep modified files, untracked masks and generations still in use by another Blender instance.
- Label new mask and scratch folders with the -CryptoFiner suffix and retry temporarily locked directories.

## 0.6.7 - Windows x64

- Place Skip in a translucent dark capsule to the left of Update. Skip hides just that version.
- Check the CryptoFiner catalog in the background on startup even when Blender's cached listing is less than a day old. Retry failed checks and refresh hourly while idle.
- Respect Allow Online Access and Check for Updates on Startup. Installation still requires confirmation by clicking Update.

## 0.6.6 - Windows x64

- Picking an object in the Image Editor keeps Global, Objects or Layers selected and preserves the main panel scroll position.
- The side inspector follows the selected object's active effect. Gradient handles and remembered solid color pickers remain available across tabs.

## 0.6.5 - Windows x64

- Show a red notice only when Blender finds a newer compatible CryptoFiner release. Update installs this extension alone. Skip hides just that version.
- Use a white Update button with black text and an inverted hover state. Render starts a still render directly from the F12 notice.
- Remove the setup banner. Blender checks the connected catalog at startup. Manual ZIP setup remains in add-on preferences.
- Guard against duplicate registration when both a local ZIP and a managed installation are present.

## 0.6.4 - Windows x64

- Restore the complete Image Editor panel in new scenes and existing projects, even before the first render.
- Remove the Blender / Photoshop mode selector and its operator. Send to Photoshop remains available alongside Copy and Save.
- Use ACES 2.0 for the first grade in scenes with Blender's default AgX view. Preserve existing graded projects.
- Enable the required passes from the red notice. The first compatible render prepares the object masks automatically.

## 0.6.3 - Windows x64

- Connect to the CryptoFiner catalog from the red update prompt or the add-on preferences. Blender checks for stable releases at startup and lets you choose when to install them.
- Enable missing Cryptomatte and UV passes before the first render from the red notice with a white Enable button.
- Existing ZIP users need to install 0.6.3 once, enable online access, choose Enable and confirm Connect. Restart Blender after setup. The old local copy remains disabled.
- New users can add https://ultrahumanx.github.io/CryptoFiner/index.json in Get Extensions → Repositories → Add Remote Repository and enable Check for Updates on Startup.

## 0.6.2 - Windows x64

- Drag across Scene Objects to select or clear rows. Reverse the drag to restore prior states. Use the header checkbox for bulk selection.
- Apply the same reversible gesture to Mute in Objects, Global and Layers.
- Improve Bloom preview stability while adjusting controls and editing individual objects.
- Group the seven primary Light & Color adjustments together and place extra controls below them.
- Remove the workflow selector while retaining Send to Photoshop. Clean up obsolete owned scratch files outside interactive operations.

## 0.6.1 - Windows x64

- Continuous prepared gradient handle and stop preview across successive edits.
- Smooth size-aware dropdown and inspector entrances, elastic switches, and blank editor dismissal.
- Independent prepared preview caches and responsive Global and object adjustment gestures.

## 0.6.1-rc.8 - Windows x64 prerelease

- Close auxiliary tools on a blank Image Editor click while retaining normal handle and object interactions.

## 0.6.1-rc.7 - Windows x64 prerelease

- Gentle horizontal effect inspector reveal with restrained rebound and fixed-size contents.

## 0.6.1-rc.6 - Windows x64 prerelease

- Effect inspector opens and closes with interruptible elastic motion shared by the card and all contents.

## 0.6.1-rc.5 - Windows x64 prerelease

- Elastic switch capture, horizontal pull and two-axis release impulse.
- Placement-aware mirrored side arcs. Vertically aligned menus open directly.

## 0.6.1-rc.4 - Windows x64 prerelease

- Drag switches in either direction with cancellation and existing click behavior.
- Curved opening/closing paths for translating menus, inspectors and notices.
- Prepare selected effects before tab navigation and preserve the fast preview across quick cross-tab grabs.

## 0.6.1-rc.3 - Windows x64 prerelease

- Keep accelerated Global preview active across rapid consecutive slider and curve gestures while the preceding compositor job completes.
- Prevent preview preparation in other editor regions during input and animation.

## 0.6.1-rc.2 - Windows x64 prerelease

- Independent Global and local slider-preview caches. Expensive preparation waits until tab motion and compositing settle.

## 0.6.1-rc.1 - Windows x64 prerelease

- Size-dependent menu damping keeps short-popup bounce and calms the landing of tall lists.
- Three-dot actions have color-only hover and retain click impulse.
- Add Effect once again opens above its trigger when space allows.

## 0.6.0 - Windows x64

- Elastic tabs, buttons, sliders and popups with continuous, interruptible motion.
- Fixed-size dropdown contents and detached opening, refined gradient-stop rows and effect opacity capsules.

## 0.6.0-rc.13 - Windows x64 prerelease

- Neutral dark stop/effect rows, violet selected-stop outline, integrated position fields and fully rounded opacity capsules.
- Dropdowns expand separately below the trigger, with an above-trigger fallback when room is insufficient.

## 0.6.0-rc.12 - Windows x64 prerelease

- Dropdown content retains natural dimensions throughout the body morph and is revealed with synchronized clipping.
- Slowed button hover and hover impulse while retaining click response.

## 0.6.0-rc.11 - Windows x64 prerelease

- Dropdown surface morphs from the actual trigger and returns into it with synchronized content, clipping and hit geometry. Reopening preserves continuous motion.
- Strengthened slider release impulse, restored subtle dropdown hover and highlighted the selected gradient-stop row and marker.
- Tab travel duration increased by 25%.

## 0.6.0-rc.10 - Windows x64 prerelease

- Slower tab travel and more restrained button, field and gradient-stop hover deformation. Full click impulse retained for normal buttons.
- Section headings, Reset, menu options, footer links and layer blend modes use plain hover feedback.
- Dropdown and Add Effect popups expand elastically as a whole with matching hit geometry.

## 0.6.0-rc.9 - Windows x64 prerelease

- Shared Compare-style click impulse across custom UI buttons, Object rows, menus, fields, switches, text/icon actions and dialog buttons.
- Independent arrival and departure hover impulses. Tab capture now receives a velocity impulse before release.

## 0.6.0-rc.8 - Windows x64 prerelease

- Stronger tab capture inflation, more pronounced button hover swell, and velocity-driven elastic impulses on release/click.
- Tabs and sliders retain horizontal overgrip and centered two-axis bounce. Vertical pull and experimental cursor changes were removed.

## 0.6.0-rc.7 - Windows x64 prerelease

- Restored directional tab overgrip with two-axis elastic capture and release. Strengthened slider deformation.
- Slider hover layer follows the white capsule, buttons inflate and deflate with a quick soft jiggle.
- Native pointer, open-hand and closed-hand cursors follow interaction state.

## 0.6.0-rc.6 - Windows x64 prerelease

- Fresh implementation from 0.5.1 with continuous spring-driven tab travel, velocity-derived deformation, elastic button and slider feedback, bounded switch and reveal transitions.
- Preserved the native library and grading pipeline. Matched UI draw p95 9.06 ms versus 9.07 ms with 0.5.1. First Exposure movement after ten rapid tab changes measured 0.31 ms on the 2000×2000 project.

## 0.5.1 - Windows x64

- Prepared preview textures and cached stationary layers before editing. Reused Bloom downsample levels and GPU framebuffers.
- Real 2000x2000 prepared edits measured 99–102 image updates/s for Bloom, 113 for gradient handles and 113 for UV Image. Setup time 0.09–0.22 ms.

## 0.5.0 - Windows x64 preview

- Unified full-resolution interactive pipeline for Light & Color and ordered Solid, Gradient and UV Image stacks, including multiple gradient stops.
- Added GPU scene-light processing using Blender OpenColorIO, with mask, curve, vignette, grain and bloom handling.
- Real 2000x2000 Light & Color edits measured about 89-97 preview updates/s. Bloom strength measured 57/s including initial preparation.
- Saved projects rebuild the CryptoFiner-owned compositor on enable. User nodes are preserved. Native compositor remains authoritative for final output and export.

## 0.4.1 · Windows x64

- Adding and moving gradient points, as well as moving handles, use the full-size preview up to 17 points. For Normal with identical transparency of points in a compatible stack, a full recalculation is performed after release.
- Unnecessary coordinate and color calculations have been removed in Solid, UV Image, and Radial groups.
- The panel and menu no longer accumulate scroll beyond the edge. The wheel above the panel operates independently of handle highlighting.

## 0.4.0 · Windows x64

- The radial gradient locks the opposite end during dragging. The middle handle moves the entire line. Linear and Radial remain in the menu. old formats are still readable.
- Preview speed has been improved with Background Overlay enabled. Adding UV Image and changing texture in a regular stack no longer require full graph recompilation.
- Vibrance has been removed, Saturation has been preserved. The selection binding to the render result has been fixed.
- Known issues include gradient slowdown with the third point and periodic loss of scroll.

## Earlier development previews

- Two-color object gradients update in the mask area during handle movement and preserve overlaps. The native compositor processes the result on release.
- Gradient addition and handle movement were accelerated.
- Old files open without applying Vibrance and preserve Saturation.
- Native processing gained FFI checks, atomic region writes, safe median and MurmurHash3 handling, and EXR validation. Mask ownership follows the render.
- Node search was accelerated during grading synchronization.

## 0.31.6 · Original source

Source checkpoint 9953a4246127fb59366f5ab470d70303bd5396fa.
