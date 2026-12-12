# Texture upscaling (AI "HD textures")

**State (2026-12-11):** everything is ready to upscale every loadable 3D and terrain texture with free local models. 13 AI weights are downloaded (9 were later retired to the Trash; `RealESRGAN_x4plus` is back in the registry as the benchmark baseline, re-downloaded and matching its pin because the Trash is not readable from the agent's shell), plus 7 diffusion SR configurations (see "Diffusion SR benchmark leaders") (owner-approved, SHA256 pinned in `models.sha256`, cross-checked against Hugging Face / OpenModelDB hashes where published) and have run on the 28-texture 3D/terrain sample only; no full AI run yet. The engine hook `MACH_HD_TEXTURES` is applied and proven in hidden runs. What is left needs the owner: pick models in the playground (per category, or per texture), run, review one PR per category, and decide where the images live (see "Open decisions").

**Recommendation from the sample (2026-12-11):** `4x-PBRify_UpscalerV4` (CC0) for terrain, machines, buildings, weapons and effects. `4x-UltraSharpV2` is as good or slightly cleaner on hard shapes but non-commercial. The heavy photo models (HAT-L, DRCT-L, AuraSR) are worse on this art (see below), and so are the diffusion SR benchmark leaders (PiSA-SR, OSEDiff, SeeSR, DiffBIR, InvSR, HYPIR): they top the photo benchmarks but invent structure on 8–128 px painted textures. Sheet: `.run/upscale/sample/compare-sheet.png` (`compare_sheet.py`).

**Sample results (`make upscale-sample`, M5 Max, MPS, `nice -n 10`; 28 textures, 0.110 input Mpx). s/Mpx = per-texture time incl. pipeline overhead (~20 s/Mpx, see lanczos), excl. model load. Full run = s/Mpx x 11.9 Mpx; `audit.py plan` (dedup, padding) predicts ~40 % less. Earlier runs varied ~3x, so treat as ranges.**

| model | arch, licence | s/Mpx | full run | verify fails (sample) | look |
|---|---|---|---|---|---|
| **4x-PBRify_UpscalerV4** | DAT2, CC0 | 57 | ~11 min | 0 | Best overall. Coherent, painterly detail: rock/leaf structure on `ramp_b`, cracks on `crater_b`, keeps `fctpa1_b` blotches, soft natural `ex03_bt`. Clean `brrla_t`, slightly asymmetric. |
| 4x-UltraSharpV2 | DAT2, **NC** | 54 | ~11 min | 0 | Close to PBRify V4, a bit smoother and cleaner on hard shapes (`brrla_t` symmetric, `dome_b` spikes). |
| 4x-UltraSharpV2_Lite | RealPLKSR, **NC** | 32 | ~6 min | 0 | Like V2 with more grain; good, fast. |
| 4x-PBRify_RPLKSRd_V3 | RealPLKSR, CC0 | 30 | ~6 min | 0 | Soft; mangles small shapes (`brrla_t` turns blobby). |
| 4xTextureDAT2_otf | DAT2, CC BY | 52 | ~10 min | `wat12_b` tint | Invents a glyph row on the `asleg3_b` grass strip; dark rim on `ex03_bt`; grainy terrain. |
| 4xTextures_GTAV_rgt-s | RGT-S, CC BY | 54 | ~11 min | 0 | Embossed outlines on terrain, noisy edges on `dome_b`. |
| 4xBHI_small_hat-l | HAT-L, CC BY | 111 | ~22 min | `asleg3_b` seam | Photo model for clean input: treats the source pixel grid as structure: blocky, maze/circuit pattern on `brrla_t`, speckle on `fctpa1_b`. |
| 4xNomos2_hq_drct-l | DRCT-L, CC BY | 123 | ~24 min | `agnfg2_b`, `beac4_b` seams | Same failure as HAT-L, milder: dotted `fctpa1_b`, polygonal `mud03_b`. |
| AuraSR-v2 | GigaGAN, CC BY-SA | 137 | ~27 min | `wat12_b` tint, `cheq1_b` seam | Worst: circuit-board hallucination on `brrla_t`, blotches on `fctpa1_b`. Stochastic (seeded per call). |
| 4x-UltraSharp (v1) | ESRGAN, **NC** | 58 | ~12 min | `brrlb_t` tint | Fine noisy grain everywhere, strong grass blades; distorts `brrla_t`. |
| realesr-general-x4v3 | SRVGG, BSD code | 45 | ~9 min | 0 | Smooth, waxy; safest, least detail. |
| RealESRGAN_x4plus / anime_6B | RRDB | 59 / 51 | ~12 / 10 min | seams (`crater_b`, `hump_b`, `cheq1_b`) / `cheq1_b` | Waxy / posterised. |
| lanczos (reference) | - | 20 | ~4 min | 0 | Soft. |

**Incident (2026-11-15, earlier work):** a read-only probe of macOS VideoToolbox super-resolution made macOS auto-download an Apple ML model (`isrnet_4x.mlmodelc`, 66 MB) into `/System/Library/AssetsV2`. The `vtsr` tool is gated behind `VTSR_ALLOW_SYSTEM_ASSETS=1`.

## Local HD build: `make hd` (2026-12-12)
Upscaled art is **not distributed**. Everyone builds it from their own game files; the repo ships only the recipe (`models.json` + `models.sha256`, `picks.json`, `choices.json`).
- `make upscale-setup`: creates `tools/upscale/.venv` (`setup-venv.sh`; uv or Python >= 3.10; torch, torchvision, spandrel, numpy, Pillow; ~1 GB download).
- `make hd` (`export_hd.py`, `nice -n 10`):
  1. Builds the inventory and category manifest if missing.
  2. Resolves each texture's model: its pick, else its category's choice, else `--default-model` (`4x-PBRify_UpscalerV4`). Plain weights files that are missing are downloaded and checked against their SHA256 pins (`fetch-models.sh`). A model this machine can't run, such as the diffusion ones without `ext-setup.sh`, is replaced by `--fallback-model` (PBRify V4) and listed; `HD_ARGS=--strict` fails instead. The resolved files go to `.run/upscale/export/{choices,picks}.json`; other tools read the picks through `UPSCALE_PICKS`.
  3. Runs `fullrun.py` into `.run/upscale/hd`. This is resumable: rerun `make hd` after an interruption.
  4. Runs `audit.py check` and installs nothing if it finds gaps.
  5. Copies the result to `machines-game-data/hd` and swaps it in atomically, with `README.txt`, `manifest.json` and the marker `.machines-hd` (models used, fallbacks, file count, date). It refuses to replace an `hd` folder that doesn't have the marker.
- **The engine uses it by default:** with `MACH_HD_TEXTURES` unset, `hdtex.cpp` uses `<MACH_ROOT>/hd` (or `./hd`) when `hd/models` exists, so `make run` shows HD.
  - `MACH_HD_TEXTURES=off` (or `0`/`none`) turns it off; `make run-original` does this. `MACH_HD_TEXTURES=<dir>` still overrides.
  - The startup line says `(default hd folder; ...)`.
  - `audit.py`'s C++ edge cases cover the default and `off`: 15/15 pass.
  - `hook-test.sh` "off" runs now set `off`.
- Headless and AI-eval runs from the main asset dir also load `hd` when it exists.

## How to run (after approving downloads)
```sh
# from the machines/ checkout
make upscale-models                              # registry + which weights are on disk
make upscale-fetch                               # done 2026-12-11 (all four); re-run verifies pins, downloads nothing
tools/upscale/ext-setup.sh                       # diffusion SR repos, venvs, weights (~35 GB; done 2026-12-11)
make upscale-sample MODEL=4x-PBRify_UpscalerV4   # 3D/terrain sample per model (+ verify + compare page); no GUI
tools/upscale/python.sh tools/upscale/compare_sheet.py   # .run/upscale/sample/compare-sheet.png
python3 tools/upscale/picks.py                   # per-texture picks: progress and wins per model per category
make upscale-playground                          # http://127.0.0.1:8766/ : compare; pick per category (Save) or per texture (keys)
make upscale-audit                               # plan: zero gaps, jobs/disk/time per category
make upscale-run                                 # full run into .run/upscale/hd (resumable)
make upscale-check                               # every expected output exists and passes verify.py
make upscale-stage                               # .run/upscale/staged/<category>/{hd/,MANIFEST.json}
make upscale-hook-test                           # hidden runs, MACH_HD_TEXTURES unset vs set
make run-hd                                      # play with the HD textures
```
Single category: `make upscale-run UPSCALE_ARGS="--only machines"`. In game, one category alone: `MACH_HD_TEXTURES=.run/upscale/staged/<cat>/hd`.

**Python:** `tools/upscale/.venv` (git-ignored; `uv venv --python 3.12`, then `uv pip install torch torchvision spandrel numpy pillow`): Python 3.12.13, torch 2.15.0 (MPS), spandrel 0.4.2, numpy 2.5.5, Pillow 13.0.0. spandrel itself needs Python >= 3.10 (no upper bound on PyPI). `python.sh` order: `$UPSCALE_PY`, this venv, `~/.venvs/upscale`, Homebrew `python3.11`. `inventory.py`, `categories.py`, `models.py`, `picks.py`, `stage.py` are stdlib only.

## Files (`tools/upscale/`, outputs in `.run/upscale/`, git-ignored)
| file | what |
|---|---|
| `models.json`, `models.py`, `models.sha256` | Model registry (arch, scale, URL, size, licence note, rough speed). `pipeline.py --model NAME` uses it. Pins are written on first download. |
| `fetch-models.sh` | User-run download into `~/models/esrgan` (`UPSCALE_MODELS_DIR`); idempotent; pins SHA256 in `models.sha256` on first use and refuses mismatches later. |
| `backends.py` `spandrel` | Any arch spandrel loads (`.pth`/`.safetensors`; registry `kind: spandrel`). Per model, a 48 px probe compares MPS with CPU (tolerance: max(2/255, 1.5x the model's own run-to-run noise)); failing models run on CPU, and an MPS error mid-run switches that model to CPU. Tiles inputs over 320 px (16 px overlap); every padded 3D/terrain texture fits in one tile. Seeds torch before every call (AuraSR is stochastic). All 9 spandrel models pass on MPS. Pipeline behaviour (pad, wrap, bleed, alpha) is unchanged: backends only see RGB. |
| `backends.py` `external` | Registry `kind: external` (`runner`, `python`, `args`, `canvas`, `multiple`, `requires`). Starts `runners/sr_<model>.py --serve` once in that model's venv and sends it one directory of RGB PNGs per call (JSON lines on stdin/stdout). Mirror-pads each input onto a canvas (>= 128 px, multiple of 16), centre-crops exactly 4x back; fails the job if the runner returns any other size. Pipeline pad/wrap/bleed/alpha/crop unchanged. |
| `runners/` | `common.py` (serve loop, seed per image, peak RSS/MPS stats, `torch.load` forced to `map_location=cpu, weights_only=True`), one `sr_*.py` per model, `patch_device.py` (CUDA -> `SR_DEVICE`, default mps) and `patches/<repo>.patch` (all edits to the cloned repos, 2-14 lines each). |
| `ext-setup.sh`, `ext/` | Clones the diffusion repos at pinned commits into `ext/` (git-ignored), applies the patches, creates `ext/.venv-{sd025,seesr,hypir,invsr,diffbir}` (Python 3.11, torch 2.15 MPS, each repo's diffusers API version), downloads weights to `~/models/diffusion-sr`. |
| `picks.py`, `picks.json` | Per-texture best model from the playground: a model, `original` or `none` (both keep the original; `none` = needs manual work), with time, note and `picked_on` (the path picked, on other members). Stored per file, written for every member of the pick group at once: the transitive closure of race set, sequence and **identical copies**. Clearing clears the whole group. `fullrun.py` runs per (category, model) and a pick beats `choices.json`; `categories.kept_reason` treats `original`/`none` as kept, so audit and stage agree; `audit.py` expects the picked model and prints picks progress (distinct pictures and files) and wins. `python3 tools/upscale/picks.py` prints them; `--spread` copies picks to group members without one (the playground runs it at start); `--duplicates` writes the report below. |
| `compare_sheet.py` | One PNG: original + models x 8 representative textures, nearest-neighbour only, crops instead of downscaling. Default columns: PBRify V4, UltraSharpV2, RealESRGAN_x4plus and the 7 diffusion configurations; the header flags diffusion and NON-COMMERCIAL models. |
| `refs.py` | Every texture reference: `models.bin` (texture -> preceding mesh path or `MachPhys*` class), planet `.psb`/`.x`/`.lod`/`.agt`, code literals in `machphys/*.cpp` (comments stripped), `parmdata.dat` trails, `logos.dat`. |
| `engine.py` | Python model of the engine's texture sets (readdir order, `*bmp` case-sensitive, `_a/_c` skipped, leaf sharing first-wins, `TEX_NOPRELOAD` search) and of the hook's path rule. |
| `categories.py` | Category manifest `.run/upscale/categories.json` (rules below). Sizes are those of the file the engine decodes (`_bc` for `_bt`: `talonth8/sun_bt` is 64² but loads a 32² `_bc`). `KEPT_ORIGINAL` + `kept_reason()` is the single exclusion rule for pipeline, audit and stage. |
| `pipeline.py` | Resumable upscaler (unchanged design). New: `--model`, `--texture-category`, lower-case hook paths; v4 resamples `_ba` alpha maps bilinear (Lanczos ringing shifted mean opacity); v6: a 3D texture with an opaque name (not `_t/_bt`) is written fully opaque with FF00FF texels painted black, as the original draws them (only `models/planet/home/texture4/hedge_b.bmp` has any); transparency is part of the dedup key (`hedge_b`/`hedge_t` share content). 2D keys stay transparent. |
| `fullrun.py` | Runs every category with its model from `choices.json` into one HD root. |
| `choices.json` | Model per category (written by the playground; all `null` now). Also `scale` 4, `min_size` 8. |
| `audit.py` | Coverage audit (`plan` before, `check` after the run). |
| `stage.py` | Per-category staging after a run. Copies by default; `--link` hard-links (shares inodes with the HD root). |
| `playground/` | `serve.py` + `index.html` (127.0.0.1:8766). Deferred 2D (GUI, cursors, fonts) is hidden unless "deferred 2D" is ticked. Keys (not while typing in a text field or a select): Up/Down texture (scrolls into view), Left/Right focus a model tile (slider: B side; tiled: source), Enter pick focused, 1-9 pick model, 0 keep original, X none good, Backspace clear; tiles are also clickable. "next after pick" advances; "unpicked" filters; the right panel shows picked/total distinct pictures (files in the tooltip) and wins per category. **One list entry per distinct picture** (2026-12-12): identical copies are grouped (e.g. `moon_bt · 7 planets: 1o1, 1o2, …`), the entry lists its member paths, shows every member's outputs from every tree, and a pick covers all of them. Planet filter and search match any member. View only: no file is changed or removed. |
| `hdtex_check.cpp` | Builds the engine's C++ path rule standalone so the audit compares it with Python. |
| `hook-test.sh` | Hidden runs proving the hook. |
| `python.sh` | Interpreter picker (above). |
| `sample.py` | 3D/terrain buckets only (28 textures); `--with-2d` adds the GUI/cursor/font buckets. |
| `verify.py` | `--paths-file` limits a check to listed sources (the sample target uses it). Premultiplies before the seam test and accepts seams no rougher than the output's own rows; `_ba` sources compare mean opacity. Unreadable/truncated PNGs are a `unreadable` fail, not a crash; opaque 3D names must have no alpha < 255. |
| unchanged | `bmpio.py`, `assets.py`, `inventory.py`, `esrgan_arch.py`, `compare.py`, `vtsr/` |

## Identical copies (2026-12-12)
- **Rule:** same engine-rendered sources byte for byte (the file, or for `_bt` the `_bc` colour + `_ba` alpha map), same transparency class, same tiling flags. `picks.copies()`; similar-looking pictures are never grouped.
- **Matches the pipeline dedup key:** `pipeline.py` hashes the source files (plus the `_bt` file itself) with tiling and mode/opaque. Including or excluding the `_bt` file gives the same 981 groups on the current data, and `audit.py plan` fails (`copies-differ-from-dedup-key`) if the grouping ever diverges from its dedup key. So one output serves every copy.
- **Numbers:** 1,944 loaded files = 981 distinct pictures; 339 groups of 2+ hold 1,302 files, all byte-verified. One group crosses categories (`sent4_b`/`zapc4_b`: shared + machines). Example: `bsnd1_b` is on 14 planets as 3 pictures (6 + 3 + 5).
- **Report:** `.run/upscale/duplicates.json` (members, planets, categories, sources, `verified_identical` from a full byte comparison), written by `audit.py plan` and at playground start. Input for a later decision on deduplicating the game data; nothing is deduplicated now.
- `audit.py plan` gaps if a pick does not cover its whole group (`pick-not-applied-to-whole-group`); `--show-picks` lists each picked group and the model the run uses per member.

## Categories (one PR each)
`categories.py`, by what uses each texture:

| category | loaded | jobs (unique) | kept original | est. disk at 4x |
|---|---|---|---|---|
| terrain (all `models/planet/<p>/texture4`, incl. sky) | 1458 | 482 | 34 | ~300 MB |
| machines (machine and locomotion meshes) | 195 | 187 | 5 | ~15 MB |
| buildings (factory, lab, mine, smelter, beacon, pod, garrison, emplacements) | 85 | 81 | 2 (incl. `static.bmp`) | ~11 MB |
| weapons (weapon and projectile meshes, `stglwep/bolter/wepdata.cpp`) | 29 | 29 | 0 | ~3 MB |
| effects (explosions, fire, smoke, splats, auras, debris, demolition) | 55 | 55 | 0 | ~1 MB |
| shared (used by 2+ of the above) | 109 | 108 | 1 | ~13 MB |
| misc (preloaded, no static reference: logos, eyes, a few effects) | 13 | 10 | 3 | <1 MB |
| deferred: gui 1267, cursor 143, font 8 | - | - | - | phase 3 |

- **Sharing rule:** usage categories come from every reference to the leaf name. Race-set members and animation-sequence frames take the union of their group (transitively), so a set or sequence never spans two PRs. One usage -> that category; two or more -> `shared`. No reference -> inherit from the sequence, else `misc`. `shared` is large because the art reuses textures (e.g. `edges.bmp`, `co256.bmp`, `beac*`); review it against every user and land it first.
- **Attribution heuristic:** in `models.bin` a texture belongs to the latest mesh path or persisted class name before it. It is good enough to group PRs, not exact.
- **Not jobs:** 431 `_a/_ba/_c/_bc` companions (folded into the main PNG), 1694 `texture2` files (unused fallback), 45 planet files shadowed by a `models/texture4` file with the same leaf (identical content; never read).

## Coverage audit (`make upscale-audit`)
Result of the plan run (2026-12-11, after the review fixes): **0 unexplained gaps.**
- **Loadable:** 1,944 textures (491 `models/texture4` + 1,453 planet files; 45 more planet files shadowed). 1,899 get an output, 45 kept original by design: 44 at <= 8 px and `models/texture4/static.bmp` (screen-space noise from `graduatedNoisePolygon`, `device.cpp:1424`, drawn in 2D pixel units, so upscaling only changes the grain). 954 unique jobs.
- **References:** 3,327 in 715 leaf names all resolve, except 76 to files absent from the assets, which the original game cannot load either. These are `fb212-228/300-310/402-416_bt` and `ptop_bt` in live code, and planet skies (`sky01_b` on deepspac/guns/space/suicide, `sky_b`/`sky2_b`/`sky3_b`/`drksky_b`/`sun_bt`/`wat08_b` on some planets). 100 leaves are spelled with upper case in the data; the engine and the hook both match case-insensitively.
- **Other checks:** 80/80 race sets complete; 71 sequences, none with holes, none split; companions same size; no order-dependent leaf collisions; `TEX_NOPRELOAD` resolves to the same files.
- **Hook simulation:** 15,454 paths (root set, unset, trailing slash, lower-cased root as the game passes it, `./`, relative `MACH_ROOT` like `../machines-game-data`, `MACH_ROOT` containing `..`, every `TEX_NOPRELOAD` spelling) give 0 Python mismatches, and the compiled C++ rule agrees on all of them. The audit also runs the real engine wrapper (`hdtex-check --resolve`: env, canonicalisation, file probe) on 13 edge cases in a scratch tree: relative/`..`/symlinked `MACH_ROOT`, relative and trailing-slash `MACH_HD_TEXTURES`, missing HD dir (warning printed), unset (silent). All pass.
- **Oddities found:** `models/planet/hilly/sky/sky_b.bmp` sits outside any texture directory (unreachable), `models/texture4/clouds_bc.bmp` has no `clouds_bt` main, and `models/texture4/exp/` (in the no-preload search list) does not exist.
- **Pipeline cross-check:** the audit runs `pipeline.select_rows` per category and requires exactly the planned set with no overlap.
- **Check mode, end-to-end proof with the `lanczos` placeholder (fresh run, `.run/upscale/hd-lanczos2`, ~336 MB):** 1899/1899 present, 0 missing, 0 orphans, 0 from the wrong model, 0 unreadable, 0 opaque-name outputs with alpha. `verify.py` fails 1: `kftal1_b` Lanczos ringing makes a purple tint, which is a real quality flag. Negative controls are detected: a deleted output, a stray PNG, a PNG for a kept-original texture, a truncated PNG (`unreadable-output`), and alpha in `hedge_b.png` (`alpha-in-opaque-name-output`).

## Engine hook (applied)
`MACH_HD_TEXTURES=<dir>`: `RenITexBody::read` (`texbody.cpp`) asks `RenIHdTex::overridePath` (`src/libdev/render/hdtex.cpp`, `include/libdev/render/internal/hdtex.hpp`) for `<dir>/<path relative to MACH_ROOT or cwd, lower case, .png>`. If the file is there, `readHdOverride` does the following:
- `IMG_Load` it, then convert to ABGR8888.
- Check power of two and max 2048 without asserting.
- Upload straight RGBA with the new `RenISurfBody::copyRGBA`, `MAG=LINEAR`. Mipmaps (`MIN=LINEAR_MIPMAP_LINEAR`) at every size, **except non-bilinear `_t` sprites** (`MIN=LINEAR`, no mips). Reason: `flush3DAlpha` draws those with depth writes and an alpha test of only `GREATER 0` (`device.cpp:828`), so averaged mip alpha would grow their silhouettes into halos at a distance; the original never mipmapped them below 129 px either. Least invasive: one flag, no pipeline change. Bilinear `_bt` textures keep mips (blended, smooth alpha).
- Set `alpha_ = transparent name` exactly like the original, and keep the `.bmp` name, so sorting, sharing, race sets and persistence are unchanged. Opaque names get opaque PNGs from the pipeline.

At the first texture, `MACH_HD_TEXTURES` and `MACH_ROOT` are made absolute against the start directory and canonical (`realpath`), and one line always goes to stderr: `[HDTEX] enabled: <dir>`, plus `[HDTEX] warning: ... is not a directory` if missing. Texture paths are matched against `MACH_ROOT` as given, then its realpath, then the texture's realpath (symlinked asset dirs), with `..` resolved lexically. Any failure logs `[HDTEX] fallback ...` and loads the original. `MACH_HD_TEXTURES_LOG=1` prints one line per texture (`override <path> WxH mipmapped|no-mipmaps`). Unset: one cached `getenv` check, then the original code, no output. GUI (`RenISurfBody::read`) is not hooked (phase 3). `src/CMakeLists.txt`: the render glob has `CONFIGURE_DEPENDS`, so the new file is picked up by existing build dirs.

**Proof (`tools/upscale/hook-test.sh`, release build, hidden, utility QoS, fixed-step clock, 40 game-s skirmish on m_desert). Re-run after the review fixes on `.run/upscale/hooktest/lanczos2-release/`: unset 0 lines; set 492 overrides (478/478 good `texture4` files + 14 m_desert), 11 originals, the 2 bad files fell back, 485 mipmapped / 7 no-mipmaps (`boab_t`, `brrla_t`, `brrlb_t`, `brrle_t`, `fangrl_t`, `mark3_t`, `shrub_t`), the summary line printed, no crash, 6 frame pairs byte-identical (on run captured one extra frame). First run (`lanczos-release/`):**
- **Unset:** 0 `[HDTEX]` lines.
- **Set:**
  - 493 overrides: all 479 good `models/texture4` files at boot, plus all 14 m_desert planet textures, 64²–1024².
  - 10 originals: kept-original ≤ 8 px textures, with no HD file and a clean fallback.
  - 2 deliberate bad files fell back: a 96x64 PNG and a truncated PNG.
- **Both runs:** the match started with no crash.
- **Frames:** 8/8 byte-identical between unset and set. Headless frames still render the 3D view black (known regression, `headless-testing.md`), so this only proves the 2D layer is unchanged. Looking at HD textures needs a visible run (`make run-hd`).
- **Debug build:** builds with the hook. Not run: it asserts at start on `savegame/playinfo.bin`, a known issue.

## Open decisions
- [x] **Weights and venv:** 13 weights downloaded 2026-12-11 with owner approval, pinned; `tools/upscale/.venv` created.
- [ ] **Licences** (from the release pages / model cards, verify before shipping): PBRify V4 and RPLKSRd V3 CC0. Phhofm models (TextureDAT2, GTAV rgt-s, HAT-L, DRCT-L) CC BY 4.0 (attribution; the GTAV pair are trained on GTA V textures). AuraSR-v2: repo `LICENSE.md` is CC BY-SA 4.0 although the card tag says Apache-2.0 (assume share-alike). UltraSharp v1, UltraSharpV2 and V2 Lite are CC BY-NC-SA 4.0 (**non-commercial**; the playground marks them). Diffusion: PiSA-SR, OSEDiff, SeeSR, DiffBIR Apache-2.0 (SD2.1 base: CreativeML Open RAIL++-M); SeeSR-turbo and InvSR sit on sd-turbo (Stability AI Community Licence: commercial use needs registration, < USD 1M revenue); **InvSR (NTU S-Lab 1.0) and HYPIR (SupPixel licence) are non-commercial.** Real-ESRGAN code is BSD-3-Clause; its weights state no separate licence.
- [x] **Where the upscaled images live (decided 2026-12-12):** nowhere shared. Each user builds `machines-game-data/hd` locally with `make hd`, and PRs carry tooling and picks only. The older notes below are kept for reference.
  - Earlier options: They are derivatives of copyrighted, git-ignored assets. Options: this repo, Git LFS, or a separate private asset repo (or a submodule). `stage.py` output works for all three: each `staged/<cat>/hd/` is a self-contained HD root mirroring the asset tree, with `MANIFEST.json` (source SHA1, output SHA256, model, settings). Terrain is ~340 MB alone.
- [ ] **Model per category** in the playground (`choices.json` is still all `null`). Start with `4x-PBRify_UpscalerV4` everywhere; override single textures with picks. No weapon texture is in the sample, and effects were judged on one frame: review `bng*`/`ex*` sequences in the playground before deciding.
- [ ] **The 76 references to files missing from the assets** are original-data gaps, not upscale gaps. Fix the data or the code separately if wanted.
- [ ] **VideoToolbox auto-download** from 2026-11-15: accept or undo (`/System/Library/AssetsV2/com_apple_MobileAsset_VideoEffect/`).

## PR plan
One branch/PR per category, in this order: engine hook + tooling (no images) -> shared -> machines -> buildings -> weapons -> effects -> misc -> terrain (largest; could split by planet group using `categories.json` `planet`). Each PR carries that category's `staged/<cat>/` content wherever the storage decision says, plus before/after shots from `make run-hd`. GUI/cursors/fonts are a later project (phase 3 below).

## Inventory (2026-11-15, `.run/upscale/inventory.csv`)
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

## Phase 3: GUI (not started)
- Needs the logical-size change: in `RenISurfBody::read` (`surfbody.cpp:314`) keep `width_`/`height_` at the original BMP size while uploading the HD texture. `renderSurface` UVs are fractions of `surf->width()`, so back-buffer draws then sample HD texels unchanged.
- Known breakers:
  - Blits into off-screen surfaces render at logical resolution (`surfbody.cpp:383-387`).
  - `getPixel`/`glReadPixels` users (`font.cpp:85`, `machgui/map.cpp:1762-1812`).
  - Font width caches.
- Exclude fonts. Per-race GUI sets must stay in sync. A `MACH_HD_GUI=1` switch would follow the 3D hook.
- **Zero-engine-change fallback** (3D/terrain only): `pipeline.py --format bmp-key` writes drop-in BMPs with `_bc`/`_ba` pairs for a mirrored data root.

## Diffusion SR benchmark leaders (2026-12-11)
**Verdict: none replaces PBRify V4.** They lead the real-world photo benchmarks below, but on this art they invent structure (ornaments, leaves, cracks, even an object), lose the source's painted blotches, or blur. Best of them: `PiSA-SR_fidelity` (most faithful diffusion option, softer than PBRify) and `HYPIR` (cleanest hard-edged sprite shapes, e.g. `brrla_t`, but non-commercial and hallucinates on terrain). Sheet: `.run/upscale/sample/compare-sheet.png`.

**Published benchmarks** (PSNR / LPIPS / MUSIQ / CLIPIQA; each paper uses its own protocol; photos, not painted textures. Sources: OSEDiff arXiv 2406.08177, PiSA-SR 2412.03017, TSD-SR 2411.18263):

| model | DrealSR | RealSR |
|---|---|---|
| Real-ESRGAN | 28.64 / 0.2847 / 54.18 / 0.4422 | 25.69 / 0.2727 / 60.18 / 0.4449 |
| SeeSR | 28.17 / 0.3189 / 64.93 / 0.6804 | 25.18 / 0.3009 / 69.77 / 0.6612 |
| OSEDiff | 27.92 / 0.2968 / 64.65 / 0.6963 | 25.15 / 0.2921 / 69.09 / 0.6693 |
| PiSA-SR | 28.31 / 0.2960 / 66.11 / 0.6970 | 25.50 / 0.2672 / 70.15 / 0.6702 |
| TSD-SR | 27.77 / 0.2967 / 66.62 / 0.7344 | 24.81 / 0.2743 / 71.19 / 0.7160 |
| SUPIR | 25.09 / 0.4243 / 58.79 / 0.6749 | - |

**Setup:** `tools/upscale/ext-setup.sh` (repos at pinned commits under `tools/upscale/ext/`, per-repo venvs, weights in `~/models/diffusion-sr`, ~35 GB). Registry `kind: external`; `make upscale-sample MODEL=<name>` and the playground work unchanged. Repo edits are only CUDA -> MPS device strings, a stub for a missing A1111 `modules.mac_specific` import, a local BERT tokenizer path (RAM), float32 instead of float64 in InvSR's patch splitter, and a `torch.Tuple` alias for DiffBIR; xformers is never imported on the paths used (inputs are below the tiled-VAE threshold, PyTorch SDPA attention). Base: `stabilityai/stable-diffusion-2-1-base` is gone from Hugging Face; the `Manojb/stable-diffusion-2-1-base` mirror is used, as OSEDiff's README links.

**Small inputs:** the models expect 128–512 px LR inputs (512 px SD tiles at 4x); our padded textures are 16–144 px. The `external` backend mirror-pads (`np.pad` symmetric, centred) each input to at least 128 px and a multiple of 16 (so SD latents are whole UNet blocks), runs it, and crops the centre back to exactly 4x. The repos' own fallback (bicubic-upscale the LR to 128 px) was rejected: it changes the effective scale and their output size. 8–32 px textures therefore appear 4–16 times mirrored on the canvas, which the models see as a repeating pattern.

**Prompts:** empty, except where the model's own tagger runs: OSEDiff and SeeSR use their DAPE (RAM) tags (e.g. "pattern, square" for `fctpa1_b`); SeeSR keeps its repo suffix/negative prompt. The photo-style default prompts of InvSR ("Cinematic, ... photo-realistic") and DiffBIR (positive "photo-realistic", negative "painting, illustration, drawing, ...") were replaced with empty ones.

**Results (28-texture sample, `nice -n 10`, all on MPS, 0 CPU fallbacks).** s/texture excludes the one-off model load (5–16 s); full-run times scale the sample mix, larger terrain tiles cost more. Peak = runner process RSS / MPS driver allocation. PSNR = the 4x output box-downscaled back to source size vs the source (median over 27 opaque textures; PBRify V4 35.8, UltraSharpV2 36.2), a rough fidelity signal; colour shift = worst per-texture mean channel shift.

| model (registry name) | settings | licence | s/tex | full run (954 jobs) | peak RSS / MPS | verify fails | PSNR / shift | look |
|---|---|---|---|---|---|---|---|---|
| RealESRGAN_x4plus | RRDB baseline | BSD code | 0.08 | ~1.5 min | 0.7 GB | seams `crater_b`, `hump_b`, `cheq1_b` | 28.3 / 15 | Waxy; larger colour shift than PBRify V4 (4) or UltraSharpV2 (6). |
| PiSA-SR | paper default (λpix = λsem = 1), fp32 | Apache-2.0 | 0.50 | ~8 min | 6.0 / 13.8 GB | 0 | 27.6 / 8 | Invents ornate engraving on `fctpa1_b` and the `asleg3_b` grass strip, dark crack networks on `ramp_b`, organic swirls on `mud03_b`; explosion turns into a smooth blob. Clean symmetric `brrla_t`. |
| PiSA-SR_fidelity | λpix 1, λsem 0.5 | Apache-2.0 | 0.85 | ~14 min | 6.0 / 16.9 GB | 0 | 29.3 / 7 | Faint traces of the same ornaments; otherwise soft and faithful in colour. Softer than PBRify on terrain. Best diffusion fidelity. |
| OSEDiff | DAPE tags, fp32 | Apache-2.0 | 0.74 | ~12 min | 7.9 / 12.4 GB | 0 | 25.1 / 8 | Leaves on `mud03_b`, invented cracks, dark outlines on the explosion, distorted `brrla_t` clips; flattens `fctpa1_b`. |
| SeeSR-turbo | sd-turbo, 2 steps, DAPE tags + image embeddings | Apache-2.0 + Stability Community | 1.23 | ~20 min | 9.0 / 11.3 GB | `agnfg2_b` tint (8 px) | 26.4 / 15 | Blurry everywhere (worse than bicubic) with colour bloom. |
| DiffBIR-v2.1 | 10 steps, cfg 8, no captioner, fp16 | Apache-2.0 | 2.25 | ~36 min | 15.4 / 11.0 GB | 0 | 26.7 / 6 | Grainy speckle on flat areas, mangled `brrla_t` clips, speckled explosion. Slowest. |
| InvSR | 1 step, empty prompt, fp16 | **NC** (S-Lab) | 0.49 | ~8 min | 5.4 / 9.1 GB | `crater_b` seam, `ex03_bt` tint | 24.6 / 20 | Worst: brown blob pattern on `ramp_b`, cyan fringes, black dots on `fctpa1_b`, red/white explosion. |
| HYPIR | README settings, empty prompt, bf16 | **NC** (SupPixel) | 0.42 | ~7 min | 5.7 / 4.6 GB | `agnfg2_b` tint (8 px) | 22.4 / 13 | Crisp, CG-like: best `brrla_t` and `dome_b` spikes of any model. But cartoon outline on the explosion, yellow drips on the `asleg3_b` grass, leafy `mud03_b`, and an invented object at the `crater_b` crack. |
| TSD-SR | - | - | - | - | - | - | - | **Not run:** its SD3-medium base (`stabilityai/stable-diffusion-3-medium-diffusers`) is gated (401 without login); the owner must accept that licence on Hugging Face first. |

Why worse here: all are trained to turn degraded photos into sharp photos, with SD priors for natural textures. Low-res painted texels read to them as noise or compression to remove, so they replace the hand-painted blotches with generic photo texture (cracks, foliage, engraving). Seams are not their problem (tileable textures wrap well thanks to the pipeline's wrap padding); invented detail and style change are. They are also stochastic generators: race sets and animation frames would drift further than with PBRify (seeded, but content-dependent).

## Model options for this art
These are low-res, hand-painted 1998 textures of 8–128 px, with hard edges, dithering and binary keys. Licences are as I recall them; verify each before shipping.

| model | needs | strengths / risks | licence |
|---|---|---|---|
| RealESRGAN_x4plus (RRDBNet, 23 blocks) | `.pth` about 64 MB (`esrgan-torch`), or the ncnn binary plus models | General photo/texture model with a strong denoise. Can wax over fine painted detail. **Default start.** | Code BSD-3-Clause; weights state no separate licence. |
| RealESRGAN_x4plus_anime_6B | `.pth` about 17 MB | Flat colours, crisp edges. Good for GUI and icons; can posterise metal and terrain. | as above |
| realesr-general-x4v3 (SRVGG) | `.pth` about 5 MB | Fast and lighter-touch, so less hallucination. Good second opinion for terrain. | as above |
| realesr-animevideov3 (SRVGG) | `.pth` about 2.4 MB; in the ncnn zip | Native 2x/3x/4x; very fast; cartoon bias. | as above |
| 4x-PBRify_UpscalerV4, 4x-UltraSharpV2 (+ Lite), 4x-PBRify_RPLKSRd_V3, 4xTextureDAT2_otf, 4xTextures_GTAV_rgt-s, 4xBHI_small_hat-l, 4xNomos2_hq_drct-l, AuraSR-v2 | `spandrel` backend; 28 MB to 2.4 GB | Results and licences: table at the top. Not added: FDAT (no released x4 fine-tune found), SUPIR. Diffusion SR: see "Diffusion SR benchmark leaders". | see top |
| 4x-UltraSharp (community ESRGAN) | `.pth` about 67 MB (old ESRGAN keys, mapped by `esrgan_arch.py`) | Popular for game textures; keeps detail and adds sharpening artefacts. | CC BY-NC-SA 4.0 (**non-commercial**). |
| Apple VideoToolbox SR (`isrnet_4x`) | Now on disk (auto-downloaded) | Video-oriented: mild, faithful sharpening, best of the non-ESRGAN results on the one tile tried. Input must be 96–960 px, so tiny textures need padding. Low-latency variant works in 4:2:0 YUV (colour subsampled). x4 only from about 128 px. | Apple system component; use allowed by the macOS licence (not checked for redistribution of outputs). |

The registry is `tools/upscale/models.json`; use the playground to compare.

## Quality control
- **Contact sheets:** `compare.py` on every phase sample. Review each race set as a row of 4, and animation sequences (`bng00..09`, `fl*`, `ex*`) in order; flicker between frames means the model is inventing detail.
- **Automated:** `verify.py` must pass: dimensions, magenta, binary alpha and coverage, and seams.
- **In game:** headless skirmish screenshots with and without `MACH_HD_TEXTURES` on 2–3 planets. Check alpha-tested edges at distance (mipmaps are new for opaque and `_bt` textures) and team colours.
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
- **3D categories (machines to misc):** run in minutes after the downloads, plus about 2 h of review per model choice. The hook is done.
- **Terrain:** about 1 day, mostly review and regenerating bad tiles.
- **Phase 3 (GUI):** 1–2 weeks: 2D scaling design, logical-size surfaces, fonts and per-race art.
