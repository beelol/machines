#!/usr/bin/env python3
"""Play every skirmish map hidden and classify each run OK / HUNG / CRASH / DID-NOT-START.

  scripts/map-sweep.py [--label NAME] [--bin PATH] [--minutes 4] [--speed 4] [--parallel 3]
                       [--modes tiered,original] [--only SUBSTR[,SUBSTR...]] [--menu-wait 15]
                       [--spawn-test]

The map list is read from the SKIRMISHES section of machines-game-data/data/sceninfo.dat
(game type Normal/Battle/Special = SMALL/MEDIUM/LARGE, then terrain, then scenario), so it
matches the skirmish screen row for row. Each run boots hidden into the skirmish screen
(MACH_AUTO_SKIRMISH) and clicks game type, terrain, scenario and OK with MACH_CLICKS at
MACH_RATE=1; play runs at MACH_SIM_SPEED=<speed>, which speeds up only the simulation clock.

Modes: "tiered" = MACH_AI_TIERS=hard,medium,easy; "original" = MACH_AI_TIERS=original.

Per run, the watchdog reads the AI telemetry log (MACH_AI_LOG):
  OK            game time reached --minutes (the game is then killed)
  WRONG-MAP     the meta line names another scenario/planet than the one clicked
  HUNG          started, then game time stopped advancing for --stall real seconds
                (stack sampled with `sample` into hang.txt, then killed)
  ENDED         game time stopped because the match ended (the sampled stack is in the
                startup/debrief screens, not the simulation); the human player (RED, idle)
                is usually eliminated: Battle maps with random start positions can give it
                no pod. Replayed up to --retry-ended times (default 2); if every try ends, the
                last ENDED counts as a pass.
  CRASH         the process exited before the target; [CRASH] backtrace from game.log
  DID-NOT-START no meta line within --start-timeout real seconds (stack sampled, killed)
--only keeps maps whose "<type>/<terrain>/<scenario>/<planet>" contains any of the substrings.
--spawn-test sets MACH_SPAWN_TEST=1 (one machine of every type for one AI, see
knowledge/headless-testing.md) and adds its [SPAWN] summary to each row.
Writes .run/sweep/<label>/<run>/{game.log,ai.jsonl,hang.txt} and .run/sweep/<label>/summary.json;
exits non-zero if any run is not OK. Standard library only. Only processes it started are killed.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "machines-game-data")
SYSTEMS = {"SMALL": ("Normal", 162), "MEDIUM": ("Battle", 173), "LARGE": ("Special", 184)}
TERRAIN_Y0, SCEN_Y0, ROW, LIST_X, OK_XY = 274, 452, 11, 405, (692, 556)
MODES = {"tiered": "hard,medium,easy", "original": "original"}


def read_maps():
    """[(system, type name, terrain, terrain row, scenario, planet, scenario row)] from sceninfo.dat."""
    maps, system, t_row, s_row, terrain = [], None, -1, -1, None
    in_sk = False
    with open(os.path.join(ASSETS, "data", "sceninfo.dat"), encoding="latin-1") as f:
        for raw in f:
            line = raw.split("//")[0].strip()
            if not line:
                continue
            w = line.split()
            if w[0] == "SKIRMISHES":
                in_sk = True
            elif not in_sk:
                continue
            elif w[0] in SYSTEMS:
                system, t_row = w[0], -1
            elif w[0] == "TERRAIN":
                terrain, t_row, s_row = w[1], t_row + 1, -1
            elif w[0] == "SCENARIO":
                s_row += 1
                planet = w[w.index("PLANET") + 1]
                maps.append((system, SYSTEMS[system][0], terrain, t_row, w[1], planet, s_row))
            elif w[0] == "END" and system is None:
                break
            elif w[0] == "END":
                system = None
    return maps


def clicks_for(m, wait):
    system, _, _, t_row, _, _, s_row = m
    gy = SYSTEMS[system][1]
    return "%d:%d,%d;%d:%d,%d;%d:%d,%d;%d:%d,%d" % (
        wait, LIST_X, gy, wait + 2, LIST_X, TERRAIN_Y0 + ROW * t_row,
        wait + 4, LIST_X, SCEN_Y0 + ROW * s_row, wait + 6, OK_XY[0], OK_XY[1])


def start(m, mode, args, root, attempt=1):
    system, tname, terrain, _, scen, planet, _ = m
    name = "%s-%s-%s-%s-%s" % (tname.lower(), terrain, scen, planet, mode) + ("-try%d" % attempt if attempt > 1 else "")
    d = os.path.join(root, name)
    if os.path.isdir(d):
        shutil.rmtree(d)
    state = os.path.join(d, "state")
    os.makedirs(state)
    shutil.copyfile(os.path.join(ASSETS, "config.xml"), os.path.join(state, "config.xml"))
    ai_log = os.path.join(d, "ai.jsonl")
    env = dict(os.environ)
    for k in ("MACH_DEV", "MACH_AUTO_START", "MACH_SHOT_EVERY", "MACH_SHOT_DIR", "MACH_AI_CHART", "MACH_SPAWN_TEST"):
        env.pop(k, None)
    target = args.minutes * 60
    env.update({
        "MACH_ROOT": ASSETS, "MACH_STATE_DIR": state, "MACH_HEADLESS": "1", "MACH_AUTO_SKIRMISH": "1",
        "MACH_RATE": "1", "MACH_SIM_SPEED": str(args.speed), "MACH_CLICKS": clicks_for(m, args.menu_wait),
        "MACH_RUN_TIME": str(int(args.menu_wait + 60 + target / args.speed * 6 + 600)),
        "MACH_AI_LOG": ai_log, "MACH_AI_TIERS": MODES[mode], "MACH_AI_TRACE": "1",
        "ALSOFT_DRIVERS": "null", "SDL_AUDIODRIVER": "dummy",
    })
    if args.spawn_test:
        env["MACH_SPAWN_TEST"] = "1"
    out = open(os.path.join(d, "game.log"), "wb")
    proc = subprocess.Popen(["taskpolicy", "-c", "utility", "nice", "-n", "10", args.bin, "-w", "640", "480"],
                            cwd=ASSETS, env=env, stdout=out, stderr=subprocess.STDOUT)
    now = time.time()
    return {"name": name, "map": m, "mode": mode, "attempt": attempt, "dir": d, "proc": proc, "out": out, "ai_log": ai_log,
            "start": now, "pos": 0, "meta": None, "t": 0.0, "t_real": now, "status": None, "detail": "",
            "target": target}


def poll_log(r):
    """Read new complete lines of the telemetry log; track meta and the latest game time."""
    try:
        with open(r["ai_log"], "rb") as f:
            f.seek(r["pos"])
            data = f.read()
    except OSError:
        return
    end = data.rfind(b"\n")
    if end < 0:
        return
    r["pos"] += end + 1
    for raw in data[:end].split(b"\n"):
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        if o.get("type") == "meta":
            r["meta"] = o
        elif o.get("type") == "snapshot":
            r["snap"] = o
        t = o.get("t")
        if isinstance(t, (int, float)) and t > r["t"]:
            r["t"], r["t_real"] = float(t), time.time()


def sample_and_kill(r):
    path = os.path.join(r["dir"], "hang.txt")
    with open(path, "wb") as f:
        subprocess.run(["sample", str(r["proc"].pid), "3"], stdout=f, stderr=subprocess.DEVNULL)
    r["proc"].send_signal(signal.SIGKILL)
    r["proc"].wait()
    return summarize_sample(path)


def summarize_sample(path):
    """Deepest game frames of the heaviest main-thread stack in a `sample` report."""
    try:
        text = open(path, encoding="latin-1").read()
    except OSError:
        return ""
    frames = []
    for line in text.splitlines():
        if "Thread_" in line and frames:
            break  # only the first (main) thread
        mm = re.search(r"[+!:| ]\s*\d+\s+(\S.*?)\s+\(in machines", line)
        if mm:
            frames.append(re.sub(r"\(.*", "", mm.group(1)).strip())
    keep = [f for f in frames if "Mach" in f or "Sim" in f or "Phys" in f]
    return " <- ".join(reversed(keep[-4:])) if keep else " <- ".join(reversed(frames[-4:]))


def player_state(r):
    """The human player's (race index 0) units and buildings in the last snapshot."""
    snap = r.get("snap") or {}
    units = sum(1 for u in snap.get("u", []) if u[0] == 0)
    blds = sum(1 for b in snap.get("b", []) if b[0] == 0)
    return "human player had %d units, %d buildings at the last snapshot%s" % (
        units, blds, " (eliminated: idle player lost)" if units == 0 and blds == 0 else "")


def crash_text(r):
    try:
        log = open(os.path.join(r["dir"], "game.log"), "rb").read().decode("latin-1")
    except OSError:
        return ""
    i = log.find("[CRASH]")
    if i < 0:
        return ""
    lines = log[i:].splitlines()[:30]
    return "\n".join(lines)


def spawn_summary(r):
    try:
        log = open(os.path.join(r["dir"], "game.log"), "rb").read().decode("latin-1")
    except OSError:
        return ""
    lines = [l for l in log.splitlines() if l.startswith("[SPAWN]")]
    return lines[-1] if lines else ""


def check(r, args):
    """Return True when the run is finished (status set)."""
    poll_log(r)
    code = r["proc"].poll()
    now = time.time()
    m = r["map"]
    if r["meta"] is not None and r["status"] is None:
        if (r["meta"].get("scenario"), r["meta"].get("planet")) != (m[4], m[5]):
            r["status"] = "WRONG-MAP"
            r["detail"] = "loaded %s/%s" % (r["meta"].get("scenario"), r["meta"].get("planet"))
    if r["status"] == "WRONG-MAP":
        if code is None:
            r["proc"].send_signal(signal.SIGKILL)
            r["proc"].wait()
        return True
    if code is not None:
        crash = crash_text(r)
        if r["t"] >= r["target"] and not crash:
            r["status"] = "OK"
        elif r["meta"] is None and not crash:
            r["status"], r["detail"] = "DID-NOT-START", "exit %d before the match loaded" % code
        else:
            r["status"] = "CRASH"
            r["detail"] = (crash.splitlines()[0] if crash else "exit %d" % code)
            r["crash"] = crash
        return True
    if r["t"] >= r["target"]:
        r["proc"].send_signal(signal.SIGKILL)
        r["proc"].wait()
        r["status"] = "OK"
        return True
    if r["meta"] is None and now - r["start"] > args.start_timeout:
        r["status"], r["detail"] = "DID-NOT-START", sample_and_kill(r)
        return True
    if r["meta"] is not None and now - r["t_real"] > args.stall:
        where = sample_and_kill(r)
        if "StartupScreens" in where and "MachLog" not in where:
            # Not stuck: the match is over and the game sits in the end-of-game screens.
            r["status"] = "ENDED"
            r["detail"] = "match over at game %s, game back in the menus; %s" % (clock(r["t"]), player_state(r))
        else:
            r["status"] = "HUNG"
            r["detail"] = "at game %s: %s" % (clock(r["t"]), where)
        return True
    return False


def clock(t):
    t = max(0, int(t))
    return "%d:%02d" % (t // 60, t % 60)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--bin", default=os.path.join(REPO, "buildMacOS", "machines"))
    ap.add_argument("--minutes", type=float, default=4.0, help="game minutes per run")
    ap.add_argument("--speed", type=float, default=4.0, help="MACH_SIM_SPEED during play")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--modes", default="tiered,original")
    ap.add_argument("--only", default="", help="comma-separated substrings of type/terrain/scenario/planet")
    ap.add_argument("--menu-wait", type=int, default=15, help="app seconds before the first menu click")
    ap.add_argument("--start-timeout", type=int, default=150, help="real seconds to wait for the match to load")
    ap.add_argument("--stall", type=int, default=90, help="real seconds without game-time progress = hung")
    ap.add_argument("--spawn-test", action="store_true", help="set MACH_SPAWN_TEST=1")
    ap.add_argument("--retry-ended", type=int, default=2,
                    help="replay an ENDED run up to N more times (random start positions differ)")
    args = ap.parse_args()
    args.parallel = max(1, min(args.parallel, 4))
    args.bin = os.path.abspath(args.bin)
    if not os.access(args.bin, os.X_OK):
        sys.exit("binary not found: %s" % args.bin)
    modes = [x for x in args.modes.split(",") if x]
    for x in modes:
        if x not in MODES:
            sys.exit("unknown mode %s (tiered, original)" % x)
    maps = read_maps()
    if args.only:
        subs = [s.lower() for s in args.only.split(",") if s]
        maps = [m for m in maps if any(s in "/".join((m[1], m[2], m[4], m[5])).lower() for s in subs)]
    if not maps:
        sys.exit("no maps selected")
    root = os.path.join(REPO, ".run", "sweep", args.label)
    os.makedirs(root, exist_ok=True)
    pending = [(m, mode, 1) for m in maps for mode in modes]
    running, done = [], []
    print("sweep %s: %d runs, %s, %.1f game-min at %gx, bin %s" % (
        args.label, len(pending), ",".join(modes), args.minutes, args.speed, args.bin), flush=True)
    try:
        while pending or running:
            while pending and len(running) < args.parallel:
                m, mode, attempt = pending.pop(0)
                running.append(start(m, mode, args, root, attempt))
            time.sleep(2)
            for r in list(running):
                if check(r, args):
                    r["out"].close()
                    r["secs"] = time.time() - r["start"]
                    if args.spawn_test:
                        r["spawn"] = spawn_summary(r)
                    running.remove(r)
                    print("  %-62s %-13s %s" % (r["name"], r["status"], r["detail"][:160]), flush=True)
                    if r["status"] == "ENDED" and r["attempt"] <= args.retry_ended:
                        pending.insert(0, (r["map"], r["mode"], r["attempt"] + 1))
                    else:
                        done.append(r)
    finally:
        for r in running:  # interrupted: kill only our own children
            if r["proc"].poll() is None:
                r["proc"].send_signal(signal.SIGKILL)
                r["proc"].wait()

    order = {(m, mode): i for i, (m, mode) in enumerate((m, mode) for m in maps for mode in modes)}
    done.sort(key=lambda r: order[(r["map"], r["mode"])])
    print()
    print("%-8s %-9s %-9s %-9s | %s" % ("type", "terrain", "scenario", "planet", "  ".join("%-13s" % x for x in modes)))
    rows = []
    for m in maps:
        cells = {r["mode"]: r for r in done if r["map"] == m}
        print("%-8s %-9s %-9s %-9s | %s" % (m[1], m[2], m[4], m[5], "  ".join(
            "%-13s" % (cells[x]["status"] if x in cells else "-") for x in modes)))
        for x in modes:
            if x not in cells:
                continue
            r = cells[x]
            row = {"type": m[1], "terrain": m[2], "scenario": m[4], "planet": m[5], "mode": x,
                   "status": r["status"], "detail": r["detail"], "game_secs": r["t"], "real_secs": round(r["secs"]),
                   "attempts": r["attempt"], "dir": os.path.relpath(r["dir"], REPO), "loaded": (r["meta"] or {}).get("planet")}
            if r.get("crash"):
                row["crash"] = r["crash"]
            if args.spawn_test:
                row["spawn"] = r.get("spawn", "")
            rows.append(row)
    with open(os.path.join(root, "summary.json"), "w") as f:
        json.dump({"bin": args.bin, "minutes": args.minutes, "speed": args.speed, "runs": rows}, f, indent=1)
    bad = [r for r in rows if r["status"] not in ("OK", "ENDED")]
    print("\n%d/%d OK or ENDED; summary: %s" % (len(rows) - len(bad), len(rows), os.path.join(root, "summary.json")))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
