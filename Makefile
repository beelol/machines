# Convenience wrapper around the CMake build for the native macOS port.
# This does NOT replace CMake — it configures and builds the build dirs and
# runs the game with MACH_ROOT wired up so assets resolve.
#
# Every path is derived from the directory make runs in, so the same Makefile
# works in any git worktree: each one gets its own build dirs and asset dir.

# Homebrew cmake is not always on the default PATH.
export PATH := /opt/homebrew/bin:$(PATH)

CMAKE       ?= cmake
JOBS        ?= 8

# Asset root. The engine opens most bitmaps via paths relative to the CURRENT
# DIRECTORY, so the game must be RUN FROM here (not the repo root). MACH_ROOT
# additionally prefixes SysPathName-resolved paths.
ASSET_DIR   := $(CURDIR)/machines-game-data

# The game assets are not in git; the main checkout holds the one real copy.
# A linked worktree gets an asset dir that links to that copy (see `assets`).
ASSET_SRC   ?= $(abspath $(shell git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)/..)/machines-game-data

# Build directories, configured on demand (see configure_if_stale).
DEBUG_DIR   := buildMacOSDebug
RELEASE_DIR := buildMacOS
DEBUG_BIN   := $(CURDIR)/$(DEBUG_DIR)/machines
RELEASE_BIN := $(CURDIR)/$(RELEASE_DIR)/machines

# Dependencies come from Homebrew kegs. openal-soft is pinned explicitly because
# CMake otherwise prefers Apple's deprecated OpenAL.framework over it.
BREW        := $(shell brew --prefix 2>/dev/null || echo /opt/homebrew)
BREW_KEGS   := sdl2-compat sdl2_image glew glm enet openal-soft freetype
empty       :=
space       := $(empty) $(empty)
CMAKE_DEPS  := "-DCMAKE_PREFIX_PATH=$(subst $(space),;,$(addprefix $(BREW)/opt/,$(BREW_KEGS)))" \
               -DOPENAL_INCLUDE_DIR=$(BREW)/opt/openal-soft/include \
               -DOPENAL_LIBRARY=$(BREW)/opt/openal-soft/lib/libopenal.dylib
DEBUG_FLAGS   := -DCMAKE_BUILD_TYPE=Debug $(CMAKE_DEPS)
RELEASE_FLAGS := -DCMAKE_BUILD_TYPE=Release -DDEV_BUILD=OFF $(CMAKE_DEPS)

# Windowed geometry passed to the binary.
WIN         ?= -w 1280 720

# Configure a build dir when it has no cache, or when its cache was generated for a
# different location (a moved or copied checkout): CMake bakes absolute paths into it.
# $(1) = build dir, $(2) = cmake flags
define configure_if_stale
@grep -qsx 'CMAKE_HOME_DIRECTORY:INTERNAL=$(CURDIR)' $(1)/CMakeCache.txt || \
	$(CMAKE) --fresh -S . -B $(1) $(2)
endef

.DEFAULT_GOAL := help

## run: build release, then run it from the asset dir (reaches the menus)
.PHONY: run
run: build-release | $(ASSET_DIR)
	cd "$(ASSET_DIR)" && MACH_ROOT="$(ASSET_DIR)" "$(RELEASE_BIN)" $(WIN)

## run-two: build release, then launch two isolated instances (side-by-side windows,
##          separate MACH_STATE_DIR each) for local multiplayer testing. Ctrl-C closes both.
.PHONY: run-two
run-two: build-release | $(ASSET_DIR)
	scripts/run-two.sh

## debug: build + run the DEBUG binary from the asset dir. Note: debug aborts on
##        debug-only asset preconditions during startup preload that release skips,
##        so it is for diagnosis/backtraces, not for reaching the menus.
.PHONY: debug
debug: build | $(ASSET_DIR)
	cd "$(ASSET_DIR)" && MACH_ROOT="$(ASSET_DIR)" "$(DEBUG_BIN)" $(WIN)

## build: compile the debug build
.PHONY: build
build:
	$(call configure_if_stale,$(DEBUG_DIR),$(DEBUG_FLAGS))
	$(CMAKE) --build $(DEBUG_DIR) -j$(JOBS)

## crash: build release, run under lldb; navigate to the crash. Dumps a backtrace to scripts/crash.log and closes.
.PHONY: crash
crash: build-release | $(ASSET_DIR)
	BUILD=release scripts/crashrun.sh

## crash-skirmish: like crash, but auto-jumps into the skirmish screen on boot
.PHONY: crash-skirmish
crash-skirmish: build-release | $(ASSET_DIR)
	BUILD=release MACH_AUTO_SKIRMISH=1 MACH_RUN_TIME=30 scripts/crashrun.sh

## ai-test: build release, then play an unattended skirmish per AI difficulty in the
##          background (hidden window, no focus, low priority) and print each AI's stats.
##          Pick tiers with TIERS="easy hard"; see scripts/headless-skirmish.sh for knobs.
.PHONY: ai-test
ai-test: build-release | $(ASSET_DIR)
	scripts/headless-skirmish.sh $(TIERS)

## dev: play in dev mode: AI overlay in game, telemetry log, and the AI viewer following live
.PHONY: dev
dev: build-release | $(ASSET_DIR)
	scripts/dev-run.sh

## record: like dev, and record the match so it can be replayed exactly (make replay REC=...)
.PHONY: record
record: build-release | $(ASSET_DIR)
	scripts/dev-run.sh --record

## replay: replay a recorded match in dev mode: make replay REC=.run/replays/<name>.rec
.PHONY: replay
replay: build-release | $(ASSET_DIR)
	scripts/dev-run.sh --replay "$(REC)"

## ai-view: open the AI viewer on saved logs (newest in .run/ai-logs, or LOG=<file.jsonl>)
.PHONY: ai-view
ai-view:
	@echo "AI viewer: http://127.0.0.1:$(or $(VIEW_PORT),8765)/  (Ctrl-C to stop)"
	python3 tools/ai-viewer/serve.py $(if $(LOG),--log "$(LOG)",--dir .run/ai-logs) --port $(or $(VIEW_PORT),8765)

## ai-eval: play hidden AI-vs-AI matches in parallel and compare the tiers (see scripts/ai-eval.py)
.PHONY: ai-eval
ai-eval: build-release | $(ASSET_DIR)
	scripts/ai-eval.py $(EVAL_ARGS)

## release: compile and run the optimized build from the asset dir (same as run)
.PHONY: release
release: run

## build-release: compile the optimized build only
.PHONY: build-release
build-release:
	$(call configure_if_stale,$(RELEASE_DIR),$(RELEASE_FLAGS))
	$(CMAKE) --build $(RELEASE_DIR) -j$(JOBS)

## configure: (re)generate both build dirs from scratch
.PHONY: configure
configure:
	$(CMAKE) --fresh -S . -B $(DEBUG_DIR)   $(DEBUG_FLAGS)
	$(CMAKE) --fresh -S . -B $(RELEASE_DIR) $(RELEASE_FLAGS)

## assets: give this worktree an asset dir (automatic on first run)
.PHONY: assets
assets: | $(ASSET_DIR)

# Only reached when this checkout has no asset dir, i.e. in a linked worktree. The big
# read-only assets link to the main checkout's copy; data/ is this worktree's own, and
# the writable state (config, saves) is local so worktrees don't clobber each other.
$(ASSET_DIR):
	@[ -d "$(ASSET_SRC)" ] || { echo "Game assets not found at $(ASSET_SRC): copy them to $(ASSET_DIR) or pass ASSET_SRC=<dir>" >&2; exit 1; }
	mkdir -p "$@/savegame"
	@rel=$$(perl -MFile::Spec -e 'print File::Spec->abs2rel(@ARGV)' "$(ASSET_SRC)" "$@"); \
	for entry in "$(ASSET_SRC)"/*; do \
		name=$${entry##*/}; \
		case "$$name" in \
			data|savegame|config.xml*|profiler.dat|*.log) ;; \
			*) ln -s "$$rel/$$name" "$@/$$name" ;; \
		esac; \
	done
	ln -s ../data "$@/data"
	cp "$(ASSET_SRC)/config.xml" "$@/config.xml"

## help: list targets
.PHONY: help
help:
	@echo "Targets:"
	@grep -E '^## ' $(MAKEFILE_LIST) | sed 's/^## /  /'
