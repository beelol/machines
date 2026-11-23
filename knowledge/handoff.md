# Handoff: skirmish AI, dev tooling, texture upscaling (session of 2026-11-14/15)

Read this, then `knowledge/ai-difficulty.md` (AI design, current), `knowledge/headless-testing.md` (hidden test mode, env switches), `tools/ai-viewer/README.md`, `knowledge/texture-upscaling.md`.

## Where things are
- Repo `~/projects/machines-remaster/machines`, branch `remaster`. **Nothing is committed**: 38 modified + 18 untracked files (the AI difficulty WIP that predates this session plus everything below). The owner chose to keep the work on `remaster`.
- `~/projects/machines-remaster/machines-pathing` is a git worktree of the same repo (branch `remaster-pathing`, clean). Worktree links are relative (`extensions.relativeworktrees`, Git ≥ 2.48), so the folder can move. That branch has no Makefile; use `make -f ../machines/Makefile`.
- `.run/` is git-ignored and holds all test output: `.run/eval/<label>/` (match logs), `.run/bin/machines-{A,B,C,D}` (saved builds; D == current `buildMacOS/machines`), `.run/charts/` (tuning variants + `mk.py`), `.run/replays/`, `.run/upscale/`.

## Owner's rules
- **Campaign: zero impact.** Campaign AIs get `AI_DIFFICULTY_ORIGINAL`: no brain, original script, subsidy, mine loop, timings, random-number sequence and save format. Every new hook must check for an AI controller with a tier other than ORIGINAL first.
- **No downloads or installs** without explicit approval (see the upscaling incident below).
- **Never run the game visibly**: the owner uses the machine. Use hidden mode only, at low priority (`taskpolicy -c utility nice -n 10`), one build at a time. Evaluations during a build give distorted results.
- No commits or pushes unless asked. No new worktrees under `~/projects`.
- AI must stay tweakable (the chart) and observable (viewer, overlay, replays), with all of it visible only in dev mode.
- Short, plain reports. The owner asked for Opus 5.5 at medium effort for coding subagents, with the lead agent doing design and review.

## What exists now
| Piece | Where | State |
|---|---|---|
| Campaign isolation (ORIGINAL tier, save format restored) | `cntrl_ai.cpp`, `cntrlaii.cpp`, `scenario.cpp`, `factory.cpp`, `optskloc.cpp` | Checked against HEAD by diff; no campaign mission played |
| State-machine AI ("commander brain"): BOOTSTRAP, BUILD_UP, ASSAULT, DEFEND, RECOVER over each map's own `.spl` | `machlog/aibrain.*`, hooks in `cntrl_ai.cpp`, `optskatt.cpp`, `squad.cpp`, `factory.cpp`, `opconstr.cpp`, `hwlab.cpp` | Three design rounds done (waves, production focus, economy protection) |
| Fighting smart: matchups (`aimatch.*`), intel (`aiintel.*`), target choice/steering, counter-lean, advantage check, retreat | `machlog/aibrain.*`, hooks in `optskatt.cpp`, `squad.cpp`; telemetry kill tally hook in `races.cpp` | Round 4; measured head to head, not tuned |
| Tier chart (every tunable) | `data/ai_difficulty.dat`, parser `machlog/aidifdat.*`; override with `MACH_AI_CHART=<path>` | Values are first guesses, lightly tuned |
| Telemetry log + in-game overlay | `machlog/aitelem.*`; `MACH_AI_LOG=<path>` or `MACH_DEV=1` | Works; overlay checked in headless frames |
| AI viewer (state diagram, "leaves this state when", waves, map, timeline, tuning and summary drawers; live or replay) | `tools/ai-viewer/` (`serve.py`, `index.html`, `check-log.py`, tests) | Model tests 25/25; looked at in a browser on real logs |
| Hidden test mode (no window, no focus, scripted clicks, screenshots, auto-quit) | `afx/sdlapp.cpp`, `render/device.cpp`, `scrndump.cpp`, `guistuff.cpp` | Works; screenshots regressed (see problems) |
| Test scripts | `scripts/ai-eval.py` (parallel matches + tier table), `ai-summary.py`, `headless-skirmish.sh`, `dev-run.sh` | Working |
| Fast-forward (dev mode): `]` / `[` / `\` in game, or `MACH_SIM_SPEED=<x>`; scales only the simulation clock, original arithmetic at 1x | `sim/manager.cpp`, `machgui/keyboard.cpp`, `guistuff.cpp` | Verified hidden: 8x via keys gave 489 s of game time in 90 s; inert without `MACH_DEV` |
| Make targets | `make dev` (overlay + live viewer), `record`, `replay REC=...`, `ai-view [LOG=...]`, `ai-eval`, `ai-test`; Makefile is per-worktree and reconfigures stale CMake caches | `make dev` used to mean `make run`; it now means dev mode |
| Texture upscaling pipeline + plan | `tools/upscale/`, `knowledge/texture-upscaling.md`, outputs in `.run/upscale/` | Proven with non-AI scalers; real model blocked on approval |

Bugs fixed on the way (details in `headless-testing.md`): three crashes on quit; `MACH_RUN_TIME` did nothing; an endless loop in `MachLogDebris::setLifeTime`; the string table's CRLF line endings.

## Verified, and not
- **Verified:**
  - AI Difficulty dropdown: picked Hard with scripted clicks, and the game started with three Hard AIs and saved the setting.
  - Engine record and replay is exact: a replayed match gave an identical AI log, 36/36 ticks.
  - ORIGINAL skirmish runs make no transitions or decisions.
  - The telemetry logs pass `check-log.py`.
- **Not verified:**
  - Multiplayer sync of the setting.
  - Save and load of a tiered AI (its tier is kept as a `?tier=` suffix on the saved script path).
  - Campaign missions.
  - `make dev`/`record`/`replay` in a visible window, including the browser auto-open.

## Current results (Desert / Canyon Attack, three AIs per match, nominal 25 game-minutes)
| AI | Score | Military built | Kills | Losses | First wave | Source |
|---|---|---|---|---|---|---|
| Original game AI | 1,417 | 30 | 20 | 16 | n/a | `.run/eval/orig1` (5 AIs) |
| Easy | 1,428 | 23 | 26 | 20 | 8:26 | `.run/eval/d1` (9 matches, current code) |
| Medium | 1,438 | 36 | 16 | 22 | 6:27 | same |
| Hard | 1,640 | 34 | 18 | 20 | 8:15 | same |

- Every AI earns income: first ore at about 4:00, and 0 of 27 AIs had none (the previous round had 7 of 30).
- With the reserve forced to 0, 3 of 9 AIs entered RECOVER and all three got out within 36–84 s.
- About 80% of a wave is out of the base 2 minutes after launch.
- **Tier order is not solved.** Two chart variants (`.run/charts/t1.dat`, `t2.dat`, results in `.run/eval/t1`, `t2`) gave Easy ≈ Medium ≈ Hard (1522/1535/1493) and Easy ≈ Medium > Hard (1872/1903/1096).
- Likely reason (my reading, not proven): in a 3-way free-for-all the passive Easy AI racks up kills when others attack into its base defences, since it has the most kills in every run. So FFA score is a poor strength measure.

## v4.3 (2026-11-16, later)
- **Eval clock fixed.** The v4.2 "late-mine stall" (3 matches, first income 12–16 min) was the eval running starved on the wall clock (`MACH_RATE`): AI and every other actor updated every 15–38 game-s. `ai-eval.py` now uses a fixed-step clock (`MACH_SIM_STEP`, `MACH_RUN_SIM_TIME`) and flags SLOW matches; `--wallclock` gives the old way. Results from before v4.3 are not comparable with v4.3 ones. Details: `ai-difficulty.md` (v4.3 section), `headless-testing.md`.
- **Forced attack** (`ATTACK_TIMEOUT`: Easy 0, Medium 600, Hard 240). Head to head (`.run/eval/v43-h2h`): Hard 7–3 Easy, Medium 9–1 Easy, Hard 5–5 Medium; Hard's first wave 5:36 mean. Sweep `.run/sweep/v43-sweep`.
- Debug build: crashes at start reading `machines-game-data/savegame/playinfo.bin` (written 11-15 16:26; release reads it fine). `ai-eval.py --assets <dir>` runs it from a symlinked copy of the asset dir with an empty `savegame/`; it then plays and hits the known FOW assert (`map.cpp:1710`) when the match ends.

## v4.4 (2026-11-18)
- **Forced-wave home guard** (`FORCED_HOME_GUARD <fraction> <min> <threat>`: Easy/Medium 0 0 0, Hard 0.25 2 0.5). A forced Hard wave now keeps 4.5 machines home on average (best defenders by matchup score against the largest known hostile army) and sends 4.9; the `assault` decision lists who stays and why. Head to head (`.run/eval/v44-h2h`): Hard 8–2 Easy, Medium 9–1 Easy, Hard 3–7 Medium (another run of the same chart: 6–4). Hard vs Medium is still a coin flip (19 of 40 over all 25-min guard runs). Details and tried values: `ai-difficulty.md` (v4.4).
- Retreat rule checked, unchanged: Hard's retreats are waves outnumbered by machines, not early triggers (turret weighting changed none of 18).
- `ai-eval.py` real-time backstop raised to 8x nominal (was 3x; heavily loaded runs ended at ~17:40 game time without a SLOW flag).
- Sweep `.run/sweep/v44-sweep`; debug smoke `.run/eval/v44-debug-smoke` (known FOW assert at ~8:30).

## Next steps, in priority order
1. **(Mostly addressed in v4.3 by the forced attack; Hard ≈ Medium remains, and the v4.4 home guard did not change it: forced waves trade badly into Medium's massed home army. Next: aim forced waves at what is in the field, or gate them on a strength ratio; measure with n ≥ 30.) Hard is passive (round 4 finding).** With "attack only with an advantage", Hard (ATTACK_ADVANTAGE 1.2, live intel) compares its ready wave with the target's whole army + defences and often never leaves (none in 3 of 8 head-to-head games, up to 37 machines massed). It beats Easy head to head 3/4 but not Medium (1 win, 2 losses, 1 draw). Options to decide (design, not tuning): compare against the enemy army *at home* plus defences, count the strength already out, or let `BUILD_UP_TIMEOUT` override the check. Results and logs: `knowledge/ai-difficulty.md`, `.run/eval/v4-h2h`, `v4-ffa`, `v4-ffa-neutral`.
   - Measurement is fixed: `ai-eval.py --at` cuts every match at one game time (SHORT flag), `--h2h a,b` plays 2-AI matches (3 players, idle human allied via `MACH_NEUTRAL_HUMAN`), and every run prints pairwise value/machines destroyed (telemetry `killV_/killM_/killC_<RACE>`). Use `--neutral-human` for FFA: tiered AIs now kill the idle human first and end the match early otherwise.
2. **Hard stalls on tech.** On Desert most attack squads' first missing machine needs level-2 tech, so Hard's production focus finds nothing buildable ("no attack squad can be built now") and its first wave waits for the timeout.
3. **Waves move out slowly.** `MachLogTaskAttackOperation::attackSpecificTarget()` halts the lead machine whenever a squad member is more than 70 m behind.
4. **Ice Moon hang: fixed** (see "Stability" below; it was missing map data, not the loop).
5. **Headless screenshots show a black 3D view again** (GUI and overlay render). It rendered on the build of 2026-11-14 ~22:57 (frames in `.run/logs/headless-20261114-225652/hard-shots/`, ~1.3 MB PNGs) and is black on every saved build from `machines-A` (11-15 02:14) on (~148 KB PNGs).
   - The only render-adjacent change in that window is the `MACH_CLICKS` hook in `afx/sdlapp.cpp` `coreLoop()`; start there.
   - `machines-A` only runs with `MACH_AI_TIERS=original` (see gotchas).
6. **Chart keys that do nothing.** `ECON_MILITARY_SPLIT`, `BUDGET_LOOKAHEAD`, `CIVILIAN_CAP` are parsed but unused. (`COUNTER_ENABLED` and the `COUNTER TABLE` were replaced by `COUNTER_LEAN` and the data-derived matchup score.)
   - Matchups between the armies actually fielded on Desert are near 1 (0.9–1.3); counter-lean mostly swaps to GRUNT L3 heavy bolters. Splash is not modelled (no common splash field in `parmdata.dat`).
7. **Viewer.**
   - `transition` lines now carry `rule` (an index into `meta.fsm.transitions`), but `index.html` does not read it yet. Use it to highlight the exact arrow when two rules share a from/to pair.
   - Never checked by eye: arrow-label legibility, the 560 px AI panel on a laptop screen, the drawers over the map, interpolation and trails at 16x, assault markers on the orange band, and pod labels near map edges.
8. **Minor.**
   - `readRules()` spins forever if the script file is missing.
   - The debug build asserts on exit at `machgui/map.cpp:1710` (fog-of-war level). This is pre-existing and happens with ORIGINAL too.

## Stability (2026-11-15)
Every skirmish map now plays 4 game-minutes hidden in both AI modes (`python3 scripts/map-sweep.py`, results in `.run/sweep/<label>/summary.json`).

- **Root cause of the Ice Moon / Dales / every-other-map hang:** the asset dir (`machines-game-data/`) has planet `.csp` config-space files only for `1o1` and `m_desert`. The other 45 are tracked in the repo under `models/planet/` (commit `2c85756`) but were never in the asset dir. A missing `.csp` silently gives a config space with no domains, so `pointIsFree` is always false and the constructor loop at `machlog/oplabour.cpp:192` spins forever (debug builds assert "File not found" instead).
  - Not caused by this session's work or the avoidance merge: `.run/bin/machines-E-prepath` hangs identically, and `planet.cpp`/`oplabour.cpp` were unchanged from `7f3df53`. Only Canyon Attack (m_desert) could ever have run from this asset dir.
  - Fix: `MachPhysPlanetSurface::locateDataFile` (`machphys/plansurf.cpp`) reads a planet `.csp`/`.env`/`.psf` missing under `MACH_ROOT` from `<MACH_ROOT>/../` (the repo, as `data -> ../data` already does). Used in `machlog/planet.cpp` (`.csp`, plus a `[DATA] ... not found` line if it is nowhere) and `plansurf.cpp` (`.env`, `.psf`). Planets now also get their own sky (`.env`) instead of the desert fallback.
  - Campaign: changes only planets whose `.csp` was missing (which hung); `1o1` and `m_desert` read the same files as before. The loop itself is left as the original engine wrote it.
  - Alternative the owner may prefer: link the repo files into the asset dir (`machines-game-data/models/planet/<p>/<p>.{csp,env,psf}` -> repo). Not done: the asset dir is off limits to agents.
- **Battle / Fortress (Seige, Seige 1):** with random start positions the idle human (RED) sometimes gets a podless corner and is eliminated in ~20 s; the game then goes to the debrief screen. Not a hang; the sweep reports it as ENDED and replays it.
- **Machine sweep** (`MACH_SPAWN_TEST=1`): all 55 machine kinds in `data/global.rst` (every type, subtype, hardware level and weapon combo; the level table has no others) spawn, move, and survive on Canyon Attack and Ice Moon in both modes, release and debug (asserts on): no crash, no assert.

Final sweep (`.run/sweep/final`, current `buildMacOS/machines`, 4 game-min at 4x; `tiered` = hard,medium,easy, `original` = no tier). Before the fix (`.run/sweep/base-F`) every map but Canyon Attack hung at 0:00.

| Game type | Terrain | Scenario (planet) | tiered | original |
|---|---|---|---|---|
| Normal | Desert | Canyon Attack (m_desert), Day/Night (daynight) | OK | OK |
| Normal | Ice Moon | ice, icedn, micey, miceydn | OK | OK |
| Normal | Fortress | fortmult, fortmdn, fortseig, fortsdn | OK | OK |
| Normal | Dales | m_dales, mdalesdn, m_green, mgreendn | OK | OK |
| Normal | Moon | 1o2, mmoony, m_moon | OK | OK |
| Normal | Gracko / Volcanic / Midian Interior | mgrack / multidog / m_contrl | OK | OK |
| Battle | Dales / Rolling / Control | b_dales; b_roll3, b_roll2, b_roll1, b_roller; b_contrl | OK | OK |
| Battle | Fortress | seige (seige) | ENDED ×3 here (idle human eliminated at ~0:20), OK in `.run/sweep/fix1-full` | OK |
| Battle | Fortress | seige1 (seige) | OK | OK |
| Special | Interior / Home | sk_space (space) / joust | OK | OK |

Round-4 sweep (`.run/sweep/v4`, fighting-smart build): 60/60 OK or ENDED, no hang or crash. Seige1 tiered ENDED 3x (podless human, as before); Joust tiered now ENDED 3x at 2:55–3:52 because the tiered AIs target the weakest race, the idle human, and eliminate it (original mode OK).

## Waiting on the owner
- **Upscaling incident.** Probing macOS's built-in super-resolution made the OS download a 66 MB Apple model (`isrnet_4x`, under `/System/Library/AssetsV2/com_apple_MobileAsset_VideoEffect/`) without any download call. The tool now refuses those APIs unless `VTSR_ALLOW_SYSTEM_ASSETS=1` is set. Keep or remove the asset: the owner's call.
- **Approval to download model weights.** The main candidate is `RealESRGAN_x4plus.pth`, about 64 MB, from the official Real-ESRGAN GitHub releases. PyTorch with GPU support is already installed. Exact commands and alternatives are in `texture-upscaling.md`; sizes and licences there are from memory.
- **Approval to apply the opt-in HD texture loader** (`MACH_HD_TEXTURES=<dir>`; patch plan in `texture-upscaling.md`, not applied).
- **How and when to commit** this work.

## How to run things
```bash
taskpolicy -c utility nice -n 10 make build-release JOBS=8      # debug: make build
python3 scripts/ai-eval.py --label X --secs 1500 --rate 8 --parallel 6 --repeat 2 [--chart ABS.dat] [--tiers hard,medium,easy]
python3 scripts/ai-eval.py --label X --h2h hard,easy --repeat 2 [--at 1490]          # 2-AI head to head, both positions; pairwise table
python3 scripts/ai-summary.py .run/eval/X/<match>/ai.jsonl     # per-AI row + every transition with its reason
python3 scripts/map-sweep.py --label X [--only ice,dales] [--spawn-test]   # every skirmish map x {tiered, original}: OK/HUNG/CRASH table
python3 tools/ai-viewer/check-log.py .run/eval/X/<match>/ai.jsonl
make ai-view LOG=.run/eval/X/<match>/ai.jsonl                   # viewer on http://127.0.0.1:8765/
python3 .run/charts/mk.py .run/charts/new.dat HARD:WAVE_SIZE=5 EASY:ARMY_SCALE=0.5   # chart variant
```

## Gotchas
- A new `.cpp` under `machlog` needs a CMake re-configure (`file(GLOB)`): `cmake -S . -B buildMacOS && cmake -S . -B buildMacOSDebug`, without `--fresh`.
- `.run/bin/machines-A` predates `BASE_SPL MAP`: with the current chart it hangs in `readRules()`. Run it with `MACH_AI_TIERS=original`.
- macOS has no `timeout` command. `ai-eval.py` and `headless-skirmish.sh` have their own watchdogs; if you launch a game by hand, kill it yourself.
- `MACH_RATE` scales the app timer, which drives `MACH_RUN_TIME`, `MACH_CLICKS` and `MACH_SHOT_EVERY`.
- `.run/eval` folder names list the tiers in AI creation order, not race order. Use `meta.races` in the log to map races to tiers.
- In every match the human player (RED) is idle, so it is a free target.
