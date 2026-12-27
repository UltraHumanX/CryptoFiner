<div align="center">

# CryptoFiner

**Cryptomatte and render pass editing for Blender 5.3+**

[Download](#download) · [Quick start](#quick-start) · [What’s new](#release-highlights) · [Documentation](#documentation)

</div>

Relight a single object, change a material color, replace a label using its UVs, or grade the entire render directly in Blender’s Image Editor. Use **Compare** to check your edits against the original before saving.

## Download

| Platform | Stable 0.8.5 | Pre-release 0.8.2 |
| --- | --- | --- |
| Windows x64 | [Download ZIP](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.5/CryptoFiner-0.8.5-Windows-x64.zip) | [Download ZIP](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.2/CryptoFiner-0.8.2-Windows-x64.zip) |
| macOS Apple Silicon | [Download ZIP](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.5/CryptoFiner-0.8.5-macOS-arm64.zip) | [Download ZIP](https://github.com/UltraHumanX/CryptoFiner/releases/download/v0.8.2/CryptoFiner-0.8.2-macOS-arm64.zip) |

Blender 5.3 or newer is required. Intel Macs are unsupported.

**macOS 0.8.5 update.** If you installed the original Mac ZIP, reinstall the updated ZIP using **Install from Disk** and restart Blender. **Send to Photoshop** now works with Photoshop 2027. After reopening a scene, render once with **F12** to recreate the image and masks.

[All releases](https://github.com/UltraHumanX/CryptoFiner/releases) contain the previous installation ZIPs.

<details>
<summary>Download checksums</summary>

| Release | Asset | SHA-256 |
| --- | --- | --- |
| v0.8.5 | CryptoFiner-0.8.5-Windows-x64.zip | `68697ca6c1ab25ea4128cd9b47df522318cf47ae4f6b2b0751a247999f0ddab3` |
| v0.8.5 | CryptoFiner-0.8.5-macOS-arm64.zip | `8545bdd2ad5c21ac475827f3ddbc22e131e8e094e90933a5f70edfa320b470bf` |
| v0.8.4 | CryptoFiner-0.8.4-Windows-x64.zip | `a005747d1f4a7923c52b41241bf0021ce785125d7e2582a3225e692466ee4c6b` |
| v0.8.4 | CryptoFiner-0.8.4-macOS-arm64.zip | `2e499cdd2d240db2e8f6830f82631e27825c7af5c77d4cb620b31721c8e6ca46` |
| v0.8.3 | CryptoFiner-0.8.3-macOS-arm64.zip | `26fa06d90ed5fdfe415d0c57021ed8d97ce82c0b852bae1751da9b1241f665cc` |
| v0.8.3 | CryptoFiner-0.8.3-Windows-x64.zip | `f33db0eb67fd8dfd8f2aa641afa773221e3d9454a86fa0d1ed555e9852a4eab6` |
| v0.8.2 | CryptoFiner-0.8.2-macOS-arm64.zip | `811d733a96e9e1bcd1d09b26a7bb02b3473759e72aaa2ebcd6e6198507e44ce3` |
| v0.8.2 | CryptoFiner-0.8.2-Windows-x64.zip | `c0a5dcf7bddd7dc1c5a4add9a7eb4a9047e141178a24697753053cb410d86853` |
| v0.8.1 | CryptoFiner-0.8.1-macOS-arm64.zip | `f6c6e8841a0f3cee1fc69b53bfebe1e355e17d46d50f0f56e1925caceb3afe58` |
| v0.8.1 | CryptoFiner-0.8.1-Windows-x64.zip | `6679a8af78eef6db14e185357e12def066e558fe03dfbdf4f96858117a86657f` |
| v0.8.0 | CryptoFiner-0.8.0-Windows-x64.zip | `51dfed8e7b19b53e6591303fe7c856968040d33fac1248576a470c44b57daae0` |
| v0.7.8-rc.1 | CryptoFiner-0.7.8-Windows-x64.zip | `bee073f6b71964165dc1dde0eaf6959f94b43fe3f216b27bf0a2bd1c75134f17` |
| v0.7.7 | CryptoFiner-0.7.7-Windows-x64.zip | `2d532aa406c6ba63a521e06d15db5a73de2dc26ce6ab76e64a54b6cd434c4925` |
| v0.7.6 | CryptoFiner-0.7.6-Windows-x64.zip | `110e719a134322129bf510db62551f82389e63b33405823adf532019c19018f3` |
| v0.7.5 | CryptoFiner-0.7.5-Windows-x64.zip | `7518ec6d05a1b5dbc8035a62c7a4b3b5397664beb9002534946fa34b0baa15e9` |
| v0.6.8 | CryptoFiner-0.6.8-Windows-x64.zip | `4c8ddcaede1c4b760f392a1b1880f5e88d1d8686f0d0a2639d34379c81e618c4` |
| v0.6.7 | CryptoFiner-0.6.7-Windows-x64.zip | `8f527b376f1583faaea194f4d55390f8868cce1295c02fe6e617b073ea9d30e0` |
| v0.6.6 | CryptoFiner-0.6.6-Windows-x64.zip | `21f7c6d04f88a97ae8d3cd0b84c1dcd4fe6559e80223c6c0f15850435d92c812` |
| v0.6.5 | CryptoFiner-0.6.5-Windows-x64.zip | `23d63c1103734a29f12e3ae8ee1079ddc946882445f6cb597cfbc59c7cfbb75e` |
| v0.6.4 | CryptoFiner-0.6.4-Windows-x64.zip | `d61caf6647c80e8c51f2b468aa5e4d828558ce831019538ba552054a104972e1` |
| v0.6.3 | CryptoFiner-0.6.3-Windows-x64.zip | `ea8227f6b7f8df7204c0e10e3e4c6603d4c9abe82f2adf101b6897eadbf29155` |
| v0.6.2 | CryptoFiner-0.6.2-Windows-x64.zip | `850d42dfbfaf9007cd4488d0ab99051d27d34895dd15000b5b4504ac3fd9f01a` |
| v0.6.1 | CryptoFiner-0.6.1-Windows-x64.zip | `79369a1fcf2cf45d0187c36bac77ae77052e0ad215b92dea2d0a8cfd4633b3d5` |
| v0.6.0 | CryptoFiner-0.6.0-Windows-x64.zip | `9e564a04ac10428c9f7fe44088ef33c7993995d22978d9031e454e57183e5d40` |
| v0.5.1 | CryptoFiner-0.5.1-Windows-x64.zip | `e16a8d668658d7a9af9222bcafe973225f19fbd5ebb454728d26ab5fdeff5b64` |
| v0.5.0 | CryptoFiner-0.5.0-Windows-x64.zip | `263535dab3ae6bc189aee296a490ef26773e6a72f5e013de0fbf337638de72b2` |
| v0.4.2-rc.2 | CryptoFiner-M01-r8-Windows-x64.zip | `040c8c0f28d92dae0bb82134e6b9455377462853a5972891c2f8b09f70f87cbf` |
| v0.4.2-rc.1 | CryptoFiner-0.4.2-rc.1-Windows-x64.zip | `d940090c8346aac26f36d01e7e9b96b9a0bb1d370ede498e1053a0ec6d664571` |
| v0.4.1 | CryptoFiner-0.4.1-Windows-x64.zip | `01d103dc2cf277681a7aa6e05b604b8f7dda64e1986ab68f209dfa16b2758b04` |
| v0.4.0 | CryptoFiner-0.4.0-Windows-x64.zip | `c4bf56eb490b28802a4030e0ecc81a37c33fcb7ca0403feb12cb471322c4065b` |

</details>

[Windows source](https://github.com/UltraHumanX/CryptoFiner/tree/93eeb0292de9c8b039d834f50e130e06e87f3172) · [macOS source](https://github.com/UltraHumanX/CryptoFiner/tree/7534a681d1f79d699c7b134581fd372fdd8a9999)

## Quick start

1. **Install the extension.** Download the ZIP for your platform. In Blender, open **Edit → Preferences → Add-ons**, choose **Install from Disk** from the drop-down menu, and select the ZIP without extracting it. Keep only one copy of CryptoFiner enabled.
2. **Prepare the render.** In the 3D Viewport, press <kbd>N</kbd> and open **CryptoFiner**. Choose **Enable Missing Passes** if prompted. For UV image fills, enable **All Cryptomatte + UV** before rendering.
3. **Render and edit.** Press <kbd>F12</kbd> to render with the enabled passes, then choose **Open Editor** in the CryptoFiner panel.

| Tab | What you can do |
| :--- | :--- |
| **Global** | Adjust the entire image with curves, levels, and global layers. |
| **Objects** | Select the objects you want to edit using Cryptomatte masks. |
| **Layers** | Stack solid colors, gradients, and UV image fills. Fine-tune opacity and blend modes. |

**Tip** Use <kbd>←</kbd> and <kbd>→</kbd> on a focused slider. Hold <kbd>Shift</kbd> for smaller steps.

## Release highlights

### [0.8.5](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.5) · Relight Your Render, Object by Object

**Render once. Relight each object.** Imagine a product shot where the label is too dark, the cap catches too much light, and the glass needs a cooler tint. In 0.8.5 you can make all three changes directly in Blender’s Image Editor, without rendering the scene again.

#### Edit lighting object by object

Pick an object and open **Edit Lighting**. Adjust the strength and color of up to seven contributions independently.

- **Highlights & Reflections** — soften a hot spot or bring back detail in a polished surface.
- **Direct Light & Bounce** — brighten a face or cool the light spilling into the shadows.
- **Glass Direct & Glass Indirect** — balance the light passing through glass while keeping the surrounding objects intact.
- **Emission** — dial in a glowing screen or an illuminated logo.

The panel starts with the passes that matter most for the selected object. **Show All Passes** reveals subtler contributions. Click the button on the right to mute a pass, or hold it and drag across the rows to see what each one adds. Bypass the whole lighting edit to compare with the original.

#### Change a color and keep the light

**Selection Colors** builds a palette from the selected object. Pick a swatch or use the eyedropper, hold **Show Mask** to check the edges, then adjust hue, saturation and lightness. Tolerance and feather let you refine the selection while the original texture and shading come through.

#### Keep the shadow when you swap the background

**BG Override** can now use the Cycles **Shadow Catcher** pass. Place a product on a new background and adjust the shadow strength to keep it grounded.

#### A smoother editing workflow

- Preview lighting edits alongside curves, layered corrections, Bloom and Show Clipping on Windows and Apple Silicon.
- Move the lighting panel and color picker independently. Keep the picker open as you switch between passes.
- Set **Interface Scale** to fit your display and choose one of six animation speeds from 0.5× to 2×.
- Fine-tune **Curves & Levels** on a single object. Type exact In and Out values or right-click a point to remove it. Hold Shift while dragging sliders for precise changes.

#### Spend less time waiting for previews

CryptoFiner decodes uncached object picks in the background and prepares UV data separately. When you switch from lighting to curves, the GPU preview can reuse the object crop and lighting data it already has.

#### Choose how you deliver the image

**Save** opens Blender’s file browser with format options for PNG, JPEG, WebP, TIFF, OpenEXR, Radiance HDR, Targa and BMP. PNG defaults to 16-bit RGBA. CryptoFiner remembers your export folder and keeps working render data separate from finished images.

**To get started**, choose Cycles, turn on **Settings → Render & Passes → Light Passes**, and render once. Open **Objects**, pick your subject and choose **Edit Lighting**. Light passes increase EXR size. For background shadows, enable **Shadow Catcher** and set up a catcher object before rendering.

Requires Blender 5.3 or later. Download the ZIP for your platform and choose **Install from Disk** in Blender Preferences.

### [0.8.4](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.4) · Adaptive Preview Resolution & Background Export

**Adaptive preview resolution keeps layered edits responsive.** Place a high-resolution label on a small part of your render and CryptoFiner uses a smaller texture for the live preview. Scale the label up and the preview gains detail. **Final output always uses the original image at full resolution.**

- **Place artwork directly on the render.** Move, rotate and scale an image fill with on-canvas handles, or use the Placement controls for precise adjustments.
- **Choose what happens to the background.** Turn on **Include in Output** to include a solid color, gradient or image when you copy to the clipboard or save a PNG. Leave it off to keep the background in the preview only. EXR and Photoshop output are unchanged.
- **See which passes you need.** The viewport now shows what’s missing on the active view layer. **Enable Required Passes** sets up Combined, the selected Cryptomatte type and UV when needed. You decide when to render.
- **Find grading controls faster.** Offset now sits in **Light & Color**, and **Show Clipping** is next to **Preview**. A quiet notice explains temporary color shifts during rendering and clears when you finish or cancel.

### [0.8.2](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.2) · Live preview performance

- **Windows · Vulkan.** The GPU skips masks outside each tile in scenes with separated objects and reuses unchanged textures during slider edits.
- **Apple Silicon · Metal.** Full-resolution previews now handle 3000 × 3000 RGBA frames with a direct Image pass-through before CryptoFiner. Hold Command for larger arrow steps. Control + Arrow stays available to macOS.

### [0.8.1](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.1) · Apple Silicon and clearer notifications

- **Native Mac support.** The ARM64 build uses Rust for image processing, Metal for GPU previews, and AppKit for trackpad scrolling.
- **Actionable notifications.** Short titles make issues easier to scan. Missing camera warnings identify the scene and explain how to fix it.
- **Easier file selection.** Long file and preset names keep their endings visible so you can distinguish similar versions.

### [0.8.0](https://github.com/UltraHumanX/CryptoFiner/releases/tag/v0.8.0) · Faster previews on Windows

- **Responsive editing.** Move between sliders, gradients, and color stops while the previous compositor update finishes.
- **Efficient previews.** CryptoFiner reuses GPU data across edits, skips fully transparent layer stacks, and keeps GPU previews active in split Compare mode.

## Updates

**Stable releases** · Starting with 0.8.3, the stable catalog provides Windows x64 and macOS Apple Silicon packages. In **Preferences → Get Extensions → Repositories**, add the [CryptoFiner repository](https://ultrahumanx.github.io/CryptoFiner/index.json) using the URL below. Enable **Allow Online Access** and **Check for Updates on Startup**.

```text
https://ultrahumanx.github.io/CryptoFiner/index.json
```

If you installed a stable ZIP manually, choose **Enable Update Checks** in CryptoFiner preferences and restart Blender. For a managed installation, use **Update** in the Image Editor or **Install Available Updates** in Blender.

**Pre-releases** · Download the platform ZIP from [GitHub Releases](https://github.com/UltraHumanX/CryptoFiner/releases). The stable catalog excludes pre-releases.

## Documentation

[Build and platform guide](PLATFORMS.md) · [Architecture](docs/architecture.md) · [Changelog](CHANGELOG.md)
