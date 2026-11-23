# Texture upscaling (AI "HD textures")

**Decision needed:** AI upscaling cannot be done with zero downloads. No ESRGAN-family weights or upscaler binaries are on this Mac. The pipeline is built and verified end to end with placeholder backends, and it already has ESRGAN adapters (PyTorch is installed). Approve one model download (about 64 MB, see the checklist) and the 3D-texture phase can run in minutes. The game also needs a small engine patch (below, not applied) to load the results.

**Incident during this work:** a read-only probe of macOS VideoToolbox super-resolution caused macOS to auto-download an Apple ML model (`isrnet_4x.mlmodelc`, 66 MB, MobileAsset `com_apple_MobileAsset_VideoEffect`) into `/System/Library/AssetsV2`. This broke the no-downloads rule. The probe never called the download method. The tool is now gated (see "VideoToolbox" below).

## Current state (2026-11-15)

### Inventory (`.run/upscale/inventory.csv`)
- 5,534 BMPs in total; all decoded with 0 errors. The 50 under `flics/gui` explain why this is higher than the earlier count of 5,484.
  - By depth: 4,713 are 8-bit palettised, 714 are 24-bit and 107 are 4-bit.
  - No file has a real alpha channel.
- About 3,840 files are used at runtime, with about 2,606 unique contents. The other files are the `texture2` sets, a low-res fallback the game only uses when `models/texture4` is missing (`sdlapp.cpp:465-473`, `plansurf.cpp:99-130`).

| category | used files | "main" textures (companions folded in) | unique jobs | typical sizes |
|---|---|---|---|---|
| model_texture (`models/texture4`, incl. `fire/`, `smoke/`) | 721 | 491 | 485 | 32², 64², 128², 16² (max 256²) |
| terrain (`models/planet/<p>/texture4`) | 1,701 | 1,499 | 507 (992 are identical copies across planets) | 64², 128², 32², 256² |
| gui (incl. 47 planet `map.bmp` minimaps, `flics/gui`) | 1,267 | 1,267 | 1,224 | 38², 24x29, 50², 640x480 |
| cursor | 143 | 143 | 141 | 16²–40² |
| font (`gui/menu/*fnt.bmp`) | 8 | 8 | 8 | 2169x22, 1200x7 strips |

- **FF00FF colour key:** used in 702 files (117 model, 259 terrain, 175 GUI, all 143 cursors, all 8 fonts). 45 more files contain near-magenta pixels that are not the exact key.
- **Transparency naming:** 400 "main" textures have names ending `_t` or `_bt`.
  - 326 of them have an alpha-map companion (`_a`/`_ba`).
  - 305 have a colour-map companion (`_c`/`_bc`).
- **Likely tileable (edges continue):** 1,313 terrain textures and 124 model textures.
- **Race sets** (`data/logos.dat`): 80 sets, 320 files.
- **Numbered sequences** of 3 or more (animation frames such as `bng00..09`, `fl00..`, cursors such as `capture1..8`, terrain variants such as `mud00..03`): 253 groups, 1,637 files.
- **Not power of two:** only the 47 planet `map.bmp` minimaps (134x127), which are GUI images. Every 3D and terrain texture is a power of two.

### Built (all under `tools/upscale/`, outputs under `.run/upscale/`)
| file | what |
|---|---|
| `bmpio.py` | Pure-stdlib BMP decoder: 1/4/8/16/24/32-bit, RLE4/RLE8, bitfields, top-down and bottom-up. |
| `assets.py` | Engine naming rules (`_t/_bt/_a/_ba/_c/_bc`), categories, race sets and sequence detection. |
| `inventory.py` | Writes `inventory.csv` and prints a summary. Stdlib only; about 5 s with 4 workers. |
| `pipeline.py` | Resumable pipeline. Steps: decode, engine-accurate alpha, colour bleed, wrap or mirror padding, backend, crop, alpha clean-up, then a PNG plus `manifest.json`. Identical inputs are processed once and copied. Writes `--format png` (HD override files) or `--format bmp-key` (drop-in BMPs with FF00FF reapplied and `_bc/_ba` pairs). |
| `backends.py` | Backends: `nearest`, `lanczos` (Pillow), `magick-lanczos`, `realesrgan-ncnn` (CLI adapter, binary absent), `esrgan-torch` (in-process PyTorch, weights absent) and `vtsr`. |
| `esrgan_arch.py` | RRDBNet, old-ESRGAN key mapping and SRVGGNetCompact, so `.pth` weights run without basicsr or spandrel. |
| `sample.py`, `verify.py`, `compare.py` | Sample selection (40 textures in 10 buckets), programmatic checks, and the static comparison page. |
| `vtsr/main.swift`, `vtsr/build.sh` | VideoToolbox super-resolution probe and upscaler. Refuses to run unless `VTSR_ALLOW_SYSTEM_ASSETS=1`. |

Python note: `python3` (3.14) has no numpy or Pillow. Use `/opt/homebrew/bin/python3.11`, which has Pillow 12.1, numpy 2.2, torch 2.4 (MPS) and cv2 4.13. `inventory.py` runs on any Python 3.

### Verified
- **Sample run:** 40 textures, `nearest-x4` and `lanczos-x4`, in `.run/upscale/sample/`; page at `.run/upscale/sample/index.html`.
- **`verify.py` results:**
  - `nearest`: 40 of 40 pass.
  - `lanczos`: 39 of 40 pass. The one flag is `gui/cursor/large/const7.bmp`: Lanczos ringing gives a purple halo on a pure-green 4-bit cursor (pixels around 116,90,116). It is not magenta leakage, because no magenta reaches the backend.
- **What the checks cover:**
  - Exact 4x dimensions.
  - No near-magenta and no "more magenta than the source" opaque pixels. As a negative control, an unbled Lanczos run gives 126–3,254 tinted pixels per sprite; the pipeline gives 0.
  - Binary alpha for all 10 colour-keyed sources, with coverage within 3% of the source.
  - Seam continuity for the 21 tileable textures.
- **Resume:** a rerun with unchanged inputs and settings skips all 40.
- **`esrgan-torch`:** ran end to end (6 textures, MPS) with random-init RRDBNet weights. The arch loader round-trips new, old-ESRGAN and SRVGG layouts. It has not been tested with real weights.

## How the engine loads textures (constraints for replacements)

**Name resolution**
- `RenISurfaceManagerImpl::createSurfOrTex` (`surfmgri.cpp:78-160`) returns an already-loaded texture shared by leaf name.
  - Lookup is case-insensitive: `lowerString`, `nameMap_` (`surfmgri.cpp:255-266`, `:403-411`).
  - Leaf-name sharing is always on for textures (`:92-93`), so the first file loaded with a given leaf name wins.
- A bare leaf name is tried against `directorySearchList_` in order (`:127-132`, `:207-231`). The list starts with `.` (`:33`).
  - The game appends `models/texture4`, `/exp`, `/fire` and `/smoke` (`sdlapp.cpp:492-495`).
  - Or it preloads every `*.bmp` under `models/texture4` with `RenTextureSet` (`sdlapp.cpp:507-516`; `texseti.cpp:92-131` skips `_a/_c` maps).
  - Planets add `models/planet/<p>/texture4` (`plansurf.cpp:132-145`).
- File-existence checks use `std::ifstream` (`pathname.cpp:247-258`). macOS's case-insensitive filesystem therefore hides case mismatches.
- `.bmp` is the only extension anywhere: in model data, `logos.dat`, preload globbing and naming rules.
- `models.bin` (persisted meshes, `preload.cpp:1180-1221`) stores texture names only, about 157 unique `*.bmp` leaf names. It holds no pixels.

**Metafiles**
- `mach1.met` (3.3 MB, about 362 entries) and `shaders.met` (4 KB, 6 entries) start with a `META` + "(c) Charybdis Ltd. 1999" header followed by encrypted data.
- The port never reads them: `SysMetaFile::useMetaFile()` returns `false`, `hasFile()` returns `false`, and the stream class is a stub (`metafile.cpp:28-45`, `metaistr.cpp:13-19`).
- So nothing in them shadows loose files; loose files always win. No extractor was written: the format and encryption are not in the source.

**3D texture load** (`RenITexBody::read`, `texbody.cpp:254-376`; capabilities are all on, `capablei.cpp:48-52`):
- **Naming:**
  - `_t`/`_bt` means transparent (`:135-144`).
  - `_b`/`_bt` means "bilinear" (`:177-186`).
  - Alpha map: the character at `len-5` becomes `a` (`:190-197`). Colour map: it becomes `c` (`:203-210`).
- **`_bt` textures:**
  - Load the `_bc` colour map instead of the named file (`:276-288`).
  - Load the `_ba` alpha map. Its size must equal the colour map's (`:301-331`, `ASSERT :329-330`).
  - Alpha comes from the alpha map's blue channel: the top byte of BGRA8888 (`surfbody.cpp:657-690`).
- **`_t` textures** (not bilinear) are always colour-keyed, even when `_a` exists (`:304-305`).
- **Every texture**, transparent-named or not, goes through `copyWithColourKeyEmulation` (`:366`, `surfbody.cpp:697-727`).
  - Exact FF00FF becomes alpha 0 via an SDL colour-key blit onto a zeroed RGBA surface, so keyed texels become (0,0,0,0).
  - For a source that already has alpha, SDL's blend blit multiplies colour by alpha, which darkens straight-alpha edges.
- **Size:** power of two only (`isPowerOf2 :112-131`, check `:222`), max 2048 (`:237-246`). 4x of every 3D or terrain texture is at most 1024.
- **Mipmaps:** generated only when both sides are over 128 (`surfbody.cpp:681`, `:715`).
  - Most 4x outputs will cross that threshold and start using mipmaps.
  - Existing bug: the code sets `GL_TEXTURE_MAG_FILTER` to `GL_LINEAR_MIPMAP_LINEAR` (`:684`, `:718`), which is an invalid enum, so magnification stays `GL_LINEAR`. The filter is `GL_LINEAR` with `GL_REPEAT` (`surfbody.cpp:281-285`).
- **UVs:** mesh UVs are normalised, and UV animations (`uvanim/uvflip/uvtrans.cpp`) do not read pixel sizes, so 3D textures can change resolution freely.
- **Pixel format:** no 8-bit or palette assumption survives the GL port; everything is uploaded as RGBA8.

**Team/race colours:** no palette swap or texture hue shift. `W4dCompositeMaterialVecChanger::fillMaterialMaps` (`mvecccha.cpp:198-290`) does two things:
1. **Texture swap:** materials using the red ("1") texture of a set in `data/logos.dat` get that set's 2, 3 or 4 texture for blue, green or yellow (`racechbo.cpp:370-463`, `mvecccha.cpp:226-247`). There are 80 sets (320 files) of separately painted textures.
2. **Material colour hue rotation:** materials whose diffuse or emissive hue is close to red get rotated to blue 222, green 71 or yellow 50 (`racechbo.cpp:268-290`, `mvecccha.cpp:250-290`). This touches material colours, never texels.

What this means for upscaling:
- 32-bit upscaled textures recolour exactly as before.
- The 4 files of each race set must be upscaled with identical settings and reviewed side by side.
- GUI race art is separate per-race bitmaps: 515 BMPs under `gui/{construc,machines,misc,navigate}/{red,blue,green,yellow}`.

**GUI/2D:**
- `RenISurfBody::read` (`surfbody.cpp:314-335`) colour-keys and keeps the bitmap's pixel size.
- Widgets size themselves from bitmap dimensions (`Gui::bitmapDimensions`, `gui.cpp:138-143`).
- Blits copy pixel rectangles 1:1 into display-mode pixel space (`RenSurface::simpleBlit`, `surface.cpp:145-226`; `unclippedBlit`, `surfbody.cpp:356-391`).
- UVs are computed as `srcArea / surf->width()` (`device.cpp:2202-2205`).
- Fonts find glyph boundaries by reading the bottom pixel row (`font.cpp:79-88`) and cache widths in `gui/menu/*fnt.bin`.

So a larger GUI bitmap changes layout and font metrics; it does not look sharper.

## Recommended approach
1. **Phase 1: 3D model textures (485 jobs).** Use an ESRGAN model at 4x with `--format png`, then apply the engine patch.
   - Process race sets as groups.
   - Skip textures of 8 px or less with `--min-size 8` (44 across both phases), which are flat colours and gain nothing.
2. **Phase 2: terrain (507 unique jobs).**
   - Wrap padding is on automatically for tileable tiles, and `verify.py` checks the seams.
   - Expect to regenerate rather than upscale some noisy ground tiles (see QC).
   - About 1.7 GB of RGBA plus mips if every planet's x4 set were resident. Only one planet is loaded at a time, so expect about 50–60 MB per planet.
3. **Phase 3: GUI, as its own project.** It needs the "logical size" engine change (below) plus a decision on how the 2D layer scales on modern displays. Today it draws 1:1 in display pixels.
   - Keep fonts and cursors original until then.
   - Per-race GUI sets must stay in sync.

**Zero-engine-change fallback:** `pipeline.py --format bmp-key` writes drop-in 24-bit BMPs (with `_bc`/`_ba` pairs) into a mirrored data root that you run the game from.
- It works for 3D and terrain only.
- `_bt` alpha maps stay smooth; colour-keyed textures get binary alpha, and keyed texels become black, which can give dark mip fringes.

## Engine change (patch plan, not applied)
Switch: environment variable `MACH_HD_TEXTURES=<dir>`. When it is unset, behaviour is byte-for-byte unchanged. `MACH_HD_GUI=1` additionally enables 2D surfaces (phase 3). This follows the existing `MACH_*` switches in `knowledge/headless-testing.md`.

1. **New `src/libdev/render/hdtex.cpp` + `include/libdev/render/internal/hdtex.hpp`:**
   - `bool RenIHdTex::overridePath(const std::string& bmpPath, std::string* png)`.
   - Reads the environment variable once, strips a leading `./`, swaps `.bmp` for `.png`, joins it to the root and checks it exists.
   - Add the file to the render library source list. `CMakeLists.txt`/`Makefile` need one line; do this when the engine is not being edited.
2. **`RenITexBody::read` (`texbody.cpp:254`):**
   - Right after `requestedTextureName` (`:261`), if `overridePath(requestedTextureName.pathname(), &png)`:
     - `IMG_Load(png)`, then `SDL_ConvertSurfaceFormat(…, SDL_PIXELFORMAT_ABGR8888)`.
     - `checkTextureSize` (power of two, max 2048).
     - `allocateDDSurfaces(w, h, …)`, then the new `copyRGBA(surface, true)`.
     - `alpha_ = transparent || anyAlphaBelow255`; `bilinear_` stays name-based.
     - `name(nameAsString)` keeps the `.bmp` name, so sharing, `logos.dat` and persistence (`texture.cpp:40-58`) are unchanged.
     - Return true.
   - On any failure, log `RENDER_STREAM` and fall through to the original code.
3. **New `RenISurfBody::copyRGBA(SDL_Surface*, bool mipmaps)` in `surfbody.cpp`, next to `copyWithAlpha` (`:657`):**
   - `glTexSubImage2D` of the surface pixels directly, with no SDL blit, so straight alpha and the pipeline's colour bleed under transparent texels survive.
   - Then `glGenerateMipmap`, MIN filter `GL_LINEAR_MIPMAP_LINEAR` and MAG filter `GL_LINEAR`.
4. **Phase 3 only, `RenISurfBody::read` (`surfbody.cpp:314`):**
   - Same override, but read the original BMP's size first (header only, or `IMG_Load`) and keep `width_`/`height_` at that logical size while uploading the HD texture.
   - `renderSurface` UVs are fractions of `surf->width()`, so drawing to the back buffer samples HD texels unchanged.
   - Known breakers: blits into off-screen surfaces render at logical resolution (`surfbody.cpp:383-387`), `getPixel`/`glReadPixels` users (`font.cpp:85`, `machgui/map.cpp:1762-1812`), and font width caches. Exclude fonts.

Test by running the headless skirmish twice, with `MACH_HD_TEXTURES` set and unset. Then compare `MACH_SHOT_EVERY` screenshots and the `RENDER_STREAM` log for fallbacks.

## Model options for this art
These are low-res, hand-painted 1998 textures of 8–128 px, with hard edges, dithering and binary keys. Licences are as I recall them; verify each before shipping.

| model | needs | strengths / risks | licence |
|---|---|---|---|
| RealESRGAN_x4plus (RRDBNet, 23 blocks) | `.pth` about 64 MB (`esrgan-torch`), or the ncnn binary plus models | General photo/texture model with a strong denoise. Can wax over fine painted detail. **Default start.** | BSD-3-Clause (repo). Weights terms: confirm. |
| RealESRGAN_x4plus_anime_6B | `.pth` about 17 MB | Flat colours, crisp edges. Good for GUI and icons; can posterise metal and terrain. | as above |
| realesr-general-x4v3 (SRVGG) | `.pth` about 5 MB | Fast and lighter-touch, so less hallucination. Good second opinion for terrain. | as above |
| realesr-animevideov3 (SRVGG) | `.pth` about 2.4 MB; in the ncnn zip | Native 2x/3x/4x; very fast; cartoon bias. | as above |
| 4x-UltraSharp (community ESRGAN) | `.pth` about 67 MB (old ESRGAN keys, mapped by `esrgan_arch.py`) | Popular for game textures; keeps detail and adds sharpening artefacts. | Believed CC BY-NC-SA 4.0 (non-commercial). **Uncertain: check.** |
| Apple VideoToolbox SR (`isrnet_4x`) | Now on disk (auto-downloaded) | Video-oriented: mild, faithful sharpening, best of the non-ESRGAN results on the one tile tried. Input must be 96–960 px, so tiny textures need padding. Low-latency variant works in 4:2:0 YUV (colour subsampled). x4 only from about 128 px. | Apple system component; use allowed by the macOS licence (not checked for redistribution of outputs). |

Recommendation: run RealESRGAN_x4plus and realesr-general-x4v3 on the 40-texture sample, choose per category on the comparison page, then run the full phase.

## Needs owner approval
- [ ] **Accept or undo the VideoToolbox auto-download** that already happened: `/System/Library/AssetsV2/com_apple_MobileAsset_VideoEffect/` (66 MB, `isrnet_4x.mlmodelc`, created 02:18:31–02:18:43). macOS manages it and nothing was deleted. Also decide whether `vtsr` may be used (`VTSR_ALLOW_SYSTEM_ASSETS=1`). Any use may trigger more catalog traffic.
- [ ] **Download Real-ESRGAN weights** for the in-process backend. This is the smallest step and needs no binaries or pip:
  ```sh
  mkdir -p ~/models/esrgan && cd ~/models/esrgan
  curl -L -o RealESRGAN_x4plus.pth https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth            # ~64 MB
  curl -L -o realesr-general-x4v3.pth https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth   # ~4.7 MB
  curl -L -o RealESRGAN_x4plus_anime_6B.pth https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth  # ~17 MB (optional)
  shasum -a 256 *.pth > SHA256SUMS
  ```
- [ ] **Optional:** the ncnn/Vulkan CLI from `https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip` (about 45 MB; includes x4plus, x4plus-anime and animevideov3 models).
  - Unverified: whether the binary is arm64 or needs Rosetta.
  - Gatekeeper will need `xattr -dr com.apple.quarantine <dir>`.
- [ ] **Optional:** `4x-UltraSharp.pth` from `https://huggingface.co/Kim2091/UltraSharp/resolve/main/4x-UltraSharp.pth` (about 67 MB). Licence check first.
- [ ] **Apply the engine patch above**, in a window when nobody else is building `src/`.

## Commands once approved
```sh
# from the machines/ checkout
PY=/opt/homebrew/bin/python3.11
python3 tools/upscale/inventory.py                       # refresh inventory (≈5 s)
$PY tools/upscale/sample.py
for W in RealESRGAN_x4plus realesr-general-x4v3; do
  nice -n 10 $PY tools/upscale/pipeline.py --backend esrgan-torch --backend-opt weights=$HOME/models/esrgan/$W.pth \
    --scale 4 --paths-file .run/upscale/sample/paths.txt --out .run/upscale/sample/$W-x4
done
$PY tools/upscale/verify.py .run/upscale/sample/*-x4 --json .run/upscale/sample/verify.json
$PY tools/upscale/compare.py .run/upscale/sample           # open .run/upscale/sample/index.html
# Phase 1 and 2 (resumable; rerun after any interruption)
nice -n 10 $PY tools/upscale/pipeline.py --backend esrgan-torch --backend-opt weights=$HOME/models/esrgan/RealESRGAN_x4plus.pth \
  --scale 4 --category model_texture --min-size 8 --out .run/upscale/hd
nice -n 10 $PY tools/upscale/pipeline.py --backend esrgan-torch --backend-opt weights=$HOME/models/esrgan/realesr-general-x4v3.pth \
  --scale 4 --category terrain --min-size 8 --out .run/upscale/hd
$PY tools/upscale/verify.py .run/upscale/hd
MACH_HD_TEXTURES=$PWD/.run/upscale/hd ./<game binary>     # after the engine patch
```
Using the ncnn CLI instead: `--backend realesrgan-ncnn --backend-opt binary=<dir>/realesrgan-ncnn-vulkan --backend-opt models_dir=<dir>/models --backend-opt model=realesrgan-x4plus --workers 1`.

## Quality control
- **Contact sheets:** `compare.py` on every phase sample. Review each race set as a row of 4, and animation sequences (`bng00..09`, `fl*`, `ex*`) in order; flicker between frames means the model is inventing detail.
- **Automated:** `verify.py` must pass: dimensions, magenta, binary alpha and coverage, and seams.
- **In game:** headless skirmish screenshots with and without `MACH_HD_TEXTURES` on 2–3 planets. Check alpha-tested edges at distance (mipmaps are new) and team colours.
- **Regenerate rather than upscale:**
  - Textures of 8 px or less (flat colour; use the original or a solid fill).
  - Noisy terrain tiles where the model invents structure (look for repeating "worm" patterns on wrap).
  - Logos and text inside textures.
  - Dithered gradients that turn into bands.

## Risks
- AI models hallucinate detail and make race-set variants or animation frames diverge. Mitigate by processing groups with one model and settings, plus contact-sheet review.
- Colour-keyed sprites become binary alpha at 4x: smooth contours, but no anti-aliasing. Optionally move them to smooth alpha later, since the engine patch supports real alpha.
- Licence: several community models are non-commercial. Real-ESRGAN weights terms need confirming before any release.
- VRAM and load time: 16x texels. Model textures are about 236 MB with mips when all are preloaded; fine on Apple Silicon, but load time will grow (PNG decode).
- GUI work will not "just upscale". It needs a 2D scaling design.

## Effort (rough)
- **Phase 1:** about 0.5 day after approval (run in minutes, review about 2 h) plus about 0.5 day for the engine patch and in-game checks.
- **Phase 2:** about 1 day, mostly review and regenerating the bad tiles.
- **Phase 3 (GUI):** 1–2 weeks: 2D scaling design, logical-size surfaces, fonts and per-race art.
