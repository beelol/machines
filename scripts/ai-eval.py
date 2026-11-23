#!/usr/bin/env python3
"""Play hidden AI-vs-AI skirmishes in parallel and compare the difficulty tiers.

  scripts/ai-eval.py [--label NAME] [--secs 1500] [--rate 8] [--parallel 3] [--wallclock]
                     [--bin PATH] [--tiers T1,T2,T3 ...] [--clicks SPEC] [--repeat N]
                     [--chart PATH] [--at SECS] [--h2h T1,T2 ...] [--keep-human] [--neutral-human]

Each match is one hidden game (see knowledge/headless-testing.md) with its own state
directory, game log and AI telemetry log under .run/eval/<label>/<n>-<tiers>/.
--tiers gives the tier of each AI in creation order (easy|medium|hard|original); with no
--tiers the three rotations of hard,medium,easy are played, so every tier is tried in
every start position. --clicks replaces the automatic start with scripted menu clicks
(MACH_CLICKS format), e.g. to pick another map before pressing OK. --chart plays every match
with that difficulty chart instead of data/ai_difficulty.dat (MACH_AI_CHART).

Every match's stats are cut at the same game time, --at (default: the shortest match's end),
so a match the machine slowed down is not compared at an earlier time than the others; a
match that ended before --at is flagged SHORT and left out of the averages.

--h2h T1,T2 (repeatable) plays head-to-head matches of two AIs instead: the skirmish is set
to 3 players (the idle human and two AIs, config key "Game Settings\\Num Players") and, unless
--keep-human, MACH_NEUTRAL_HUMAN=1 allies the human with both AIs so they fight only each
other. Each pairing is played in both start positions (T1,T2 and T2,T1), --repeat times. The
pairwise table (printed for every run) reads the telemetry kill sensors (killM_/killC_/killV_<RACE>: machines,
buildings and their cost destroyed of that race): a match is won by eliminating the other AI
(its pod gone) or, failing that, by destroying more value of it by --at.

Timing: every match runs on a fixed-step simulation clock (MACH_SIM_STEP = rate/15 game-s per
frame, MACH_RUN_SIM_TIME = --secs), so machine load changes how long a match takes, not the
game played. --wallclock restores the old MACH_RATE timing. Each match line shows the worst
AI's brain-tick gap (median/max, first 10 game-min); a median over 10 s (5 s expected) is
flagged SLOW: the simulation was starved and the match is not comparable.

Prints one row per AI, then per-tier averages and how often each tier ranked 1st/2nd/3rd
by score; "1inc" is the game time of the first tick with income > 0 and "noinc" counts AIs
that never had income (a failure). Exits non-zero if any match crashed, hung or never started. Standard library only.
"""
import argparse
import json
import re
import os
import shutil
import signal
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "machines-game-data")
ASSETS_DIR = [ASSETS]  # --assets replaces it
# Fixed-step clock: real-time backstop (and watchdog) = this x the nominal real time.
BACKSTOP_FACTOR = 8
DEFAULT_ROTATIONS = ["hard,medium,easy", "medium,easy,hard", "easy,hard,medium"]


def clock(t):
    if t is None:
        return "  -  "
    t = max(0, int(t))
    return "%2d:%02d" % (t // 60, t % 60)


def write_config(state, players):
    """The per-run config.xml: the asset dir's, with the skirmish player count if given."""
    with open(os.path.join(ASSETS_DIR[0], "config.xml"), encoding="latin-1") as f:
        text = f.read()
    if players:
        key = '\t<key name="Game Settings\\Num Players\\Value">%d</key>\n' % players
        text = re.sub(r'\s*<key name="Game Settings\\Num Players\\Value">\d+</key>', "", text)
        text = text.replace("</keys>", key + "</keys>")
    with open(os.path.join(state, "config.xml"), "w", encoding="latin-1") as f:
        f.write(text)


def start_match(idx, tiers, args, root):
    name = "%d-%s" % (idx, tiers.replace(",", "_"))
    mdir = os.path.join(root, name)
    state = os.path.join(mdir, "state")
    os.makedirs(state, exist_ok=True)
    h2h = len(tiers.split(",")) == 2 and args.h2h
    write_config(state, 3 if h2h else 0)
    ai_log = os.path.join(mdir, "ai.jsonl")
    if os.path.exists(ai_log):
        os.remove(ai_log)
    env = dict(os.environ)
    for k in ("MACH_DEV", "MACH_CLICKS", "MACH_AUTO_START", "MACH_SHOT_EVERY", "MACH_SHOT_DIR", "MACH_AI_CHART",
              "MACH_NEUTRAL_HUMAN"):
        env.pop(k, None)
    env.update({
        "MACH_ROOT": ASSETS_DIR[0], "MACH_STATE_DIR": state, "MACH_HEADLESS": "1",
        "MACH_AUTO_SKIRMISH": "1", "MACH_AI_TRACE": "1",
        "MACH_AI_LOG": ai_log, "MACH_AI_TIERS": tiers,
        "ALSOFT_DRIVERS": "null", "SDL_AUDIODRIVER": "dummy",
    })
    if args.wallclock:
        # The old way: the whole app timer at --rate. Under load the game time per frame grows
        # and the per-frame CPU budget shrinks to 1/rate, so every actor (the AI controllers
        # too) is updated less often per game second: v4.2 matches 13-15 had AI ticks every
        # 15-38 game-s instead of 5 and first income at 12-16 min.
        env.pop("MACH_SIM_STEP", None)
        env.update({"MACH_RATE": str(args.rate), "MACH_RUN_TIME": str(args.secs)})
    else:
        # Fixed-step clock: each frame (15 FPS cap when headless) advances the game by
        # rate/15 s, so the game played does not depend on how much CPU the machine gives it;
        # load only stretches the real time. MACH_RUN_TIME (real seconds) is a backstop, generous
        # (8x the nominal time) so a match on a loaded machine still reaches --secs.
        for k in ("MACH_RATE", "MACH_SIM_SPEED"):
            env.pop(k, None)
        env.update({"MACH_SIM_STEP": "%.6f" % (args.rate / 15.0), "MACH_RUN_SIM_TIME": str(args.secs),
                    "MACH_RUN_TIME": str(int(args.secs / args.rate * BACKSTOP_FACTOR + 60))})
    if args.chart:
        env["MACH_AI_CHART"] = args.chart
    if (h2h and not args.keep_human) or args.neutral_human:
        env["MACH_NEUTRAL_HUMAN"] = "1"
    if args.clicks:
        env["MACH_CLICKS"] = args.clicks
    else:
        env["MACH_AUTO_START"] = "1"
    if args.shots:
        shots = os.path.join(mdir, "shots")
        os.makedirs(shots, exist_ok=True)
        env["MACH_SHOT_EVERY"] = str(args.shots)
        env["MACH_SHOT_DIR"] = shots
    out = open(os.path.join(mdir, "game.log"), "wb")
    proc = subprocess.Popen(["taskpolicy", "-c", "utility", "nice", "-n", "10", args.bin, "-w", "640", "480"],
                            cwd=ASSETS_DIR[0], env=env, stdout=out, stderr=subprocess.STDOUT)
    return {"name": name, "tiers": tiers, "dir": mdir, "proc": proc, "out": out,
            "start": time.time(), "ai_log": ai_log, "status": "running", "h2h": h2h}


def read_log(path):
    lines = []
    if not os.path.exists(path):
        return lines
    with open(path, "rb") as f:
        for raw in f:
            if not raw.endswith(b"\n"):
                break
            try:
                lines.append(json.loads(raw))
            except ValueError:
                pass
    return lines


def match_end(match):
    """Game time the match's log reaches (its end line, else its last timed line)."""
    lines = read_log(match["ai_log"])
    match["lines"] = lines
    end = next((o for o in lines if o.get("type") == "end"), None)
    return end["t"] if end else max((o.get("t", 0) for o in lines if "t" in o), default=0)


def cadence(lines, until=600.0):
    """Median and max game-time gap between one AI's brain ticks before `until` (worst AI).
    A tiered AI ticks every 5 s; a starved simulation updates its actors far less often."""
    ts = {}
    for o in lines:
        if o.get("type") == "tick" and o.get("state") != "ORIGINAL" and o.get("t", 0) <= until:
            ts.setdefault(o.get("race"), []).append(o["t"])
    worst = None
    for t in ts.values():
        gaps = sorted(b - a for a, b in zip(t, t[1:]))
        if gaps:
            m = (gaps[len(gaps) // 2], gaps[-1])
            if worst is None or m[0] > worst[0]:
                worst = m
    return worst


def analyse(match, at):
    """One row per AI with every stat as of game time `at` (or the match end if earlier)."""
    lines = match.get("lines") or read_log(match["ai_log"])
    meta = next((o for o in lines if o.get("type") == "meta"), None)
    rows = []
    if meta is None:
        return rows
    races = meta.get("races", [])
    t_end = match_end(match)
    short = t_end < at - 1.0
    t_cut = min(at, t_end)
    lines = [o for o in lines if o.get("t", 0.0) <= t_cut + 1e-6]
    last_snap = None
    info = {}
    for i, r in enumerate(races):
        if r.get("controller") == "AI":
            info[r["race"]] = {"race": r["race"], "tier": r.get("tier", "?"), "idx": i, "last": None,
                               "first_mil": None, "first_income": None, "first_assault": None, "assaults": 0, "defends": 0,
                               "recovers": 0, "state": None, "since": 0.0, "time": {}, "peak_army": 0}
    for o in lines:
        typ = o.get("type")
        if typ == "snapshot":
            last_snap = o
            continue
        a = info.get(o.get("race"))
        if a is None:
            continue
        t = o.get("t", 0.0)
        if typ == "tick":
            a["last"] = o
            s = o.get("s", {})
            a["peak_army"] = max(a["peak_army"], s.get("army", 0))
            if a["first_mil"] is None and s.get("milBuilt", 0) > 0:
                a["first_mil"] = t
            if a["first_income"] is None and s.get("income", 0) > 0:
                a["first_income"] = t
            if a["state"] is None:
                a["state"], a["since"] = o.get("state"), t
        elif typ == "transition":
            if a["state"] is not None:
                a["time"][a["state"]] = a["time"].get(a["state"], 0.0) + max(0.0, t - a["since"])
            a["state"], a["since"] = o.get("to"), t
            if o.get("to") == "ASSAULT":
                a["assaults"] += 1
                if a["first_assault"] is None:
                    a["first_assault"] = t
            elif o.get("to") == "DEFEND":
                a["defends"] += 1
            elif o.get("to") == "RECOVER":
                a["recovers"] += 1
    for a in info.values():
        if a["state"] is not None:
            a["time"][a["state"]] = a["time"].get(a["state"], 0.0) + max(0.0, t_cut - a["since"])
        s = (a["last"] or {}).get("s", {})
        alive = True
        buildings = 0
        if last_snap is not None:
            mine = [b for b in last_snap.get("b", []) if b[0] == a["idx"]]
            buildings = len(mine)
            alive = any(b[1] == "P" for b in mine)
        rows.append({"match": match["name"], "race": a["race"], "tier": a["tier"],
                     "state": (a["last"] or {}).get("state", "-"), "score": s.get("score", 0),
                     "milBuilt": s.get("milBuilt", 0), "kills": s.get("kills", 0), "losses": s.get("losses", 0),
                     "army": s.get("army", 0), "peak": a["peak_army"], "mines": s.get("mines", 0),
                     "carriers": s.get("carriers", 0), "bmu": s.get("bmu", 0), "buildings": buildings,
                     "alive": alive, "first_mil": a["first_mil"], "first_income": a["first_income"],
                     "had_income": a["first_income"] is not None, "first_assault": a["first_assault"],
                     "assaults": a["assaults"], "defends": a["defends"], "recovers": a["recovers"],
                     "time": a["time"], "t_end": t_end, "t_cut": t_cut, "short": short,
                     "kills_of": {k[6:]: {"m": s.get(k, 0), "c": s.get("killC_" + k[6:], 0), "v": s.get("killV_" + k[6:], 0)}
                                  for k in s if k.startswith("killM_")},
                     "advantage": s.get("advantage"), "target": s.get("target")})
    ranked = sorted(rows, key=lambda r: -r["score"])
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
    return rows


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--secs", type=int, default=1500, help="game seconds per match")
    ap.add_argument("--rate", type=float, default=8.0,
                    help="game seconds per real second on an idle machine (fixed step rate/15 s per frame)")
    ap.add_argument("--wallclock", action="store_true",
                    help="old timing: MACH_RATE on the app timer (results depend on machine load)")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--bin", default=os.path.join(REPO, "buildMacOS", "machines"))
    ap.add_argument("--tiers", action="append", help="tiers for one match, e.g. hard,medium,easy (repeatable)")
    ap.add_argument("--repeat", type=int, default=1, help="play the match list this many times")
    ap.add_argument("--clicks", default="", help="MACH_CLICKS script to use instead of the automatic start")
    ap.add_argument("--shots", type=int, default=0, help="save a frame every N game seconds")
    ap.add_argument("--chart", default="", help="difficulty chart to use instead of data/ai_difficulty.dat")
    ap.add_argument("--at", type=float, default=0.0,
                    help="game seconds to cut every match's stats at (default: the shortest match's end)")
    ap.add_argument("--h2h", action="append", default=[],
                    help="head-to-head pairing T1,T2 (repeatable): 2 AIs, both start positions, --repeat times")
    ap.add_argument("--keep-human", action="store_true",
                    help="head-to-head: leave the idle human hostile to both AIs (no MACH_NEUTRAL_HUMAN)")
    ap.add_argument("--neutral-human", action="store_true",
                    help="any match: ally the idle human with every AI (MACH_NEUTRAL_HUMAN=1), so AIs fight only each other")
    ap.add_argument("--assets", default=ASSETS,
                    help="game asset dir (MACH_ROOT and working dir), default machines-game-data")
    args = ap.parse_args()
    ASSETS_DIR[0] = os.path.abspath(args.assets)

    if args.chart:
        args.chart = os.path.abspath(args.chart)
        if not os.path.isfile(args.chart):
            sys.exit("chart not found: %s" % args.chart)

    args.bin = os.path.abspath(args.bin)
    if not os.access(args.bin, os.X_OK):
        sys.exit("binary not found: %s" % args.bin)
    if args.h2h:
        specs = []
        for pairing in args.h2h:
            t = pairing.split(",")
            if len(t) != 2:
                sys.exit("--h2h wants two tiers, e.g. hard,easy: %s" % pairing)
            specs += ["%s,%s" % (t[0], t[1]), "%s,%s" % (t[1], t[0])]
        specs = specs * args.repeat
    else:
        specs = (args.tiers or DEFAULT_ROTATIONS) * args.repeat
    root = os.path.join(REPO, ".run", "eval", args.label)
    os.makedirs(root, exist_ok=True)
    limit = args.secs / args.rate * (3 if args.wallclock else BACKSTOP_FACTOR) + 180 + (0 if args.wallclock else 60)
    pending = list(enumerate(specs, 1))
    running, done = [], []
    while pending or running:
        while pending and len(running) < args.parallel:
            idx, tiers = pending.pop(0)
            running.append(start_match(idx, tiers, args, root))
        time.sleep(2)
        for m in list(running):
            code = m["proc"].poll()
            if code is None and time.time() - m["start"] > limit:
                with open(os.path.join(m["dir"], "hang.txt"), "wb") as f:
                    subprocess.run(["sample", str(m["proc"].pid), "1"], stdout=f, stderr=subprocess.DEVNULL)
                m["proc"].send_signal(signal.SIGKILL)
                m["proc"].wait()
                m["status"] = "HUNG"
            elif code is None:
                continue
            else:
                m["status"] = "ok" if code == 0 else "exit %d" % code
            m["out"].close()
            m["secs"] = time.time() - m["start"]
            running.remove(m)
            done.append(m)

    # One cut-off time for every match.
    ends = {m["name"]: match_end(m) for m in done}
    started = [t for t in ends.values() if t > 0]
    at = args.at if args.at > 0 else (min(started) if started else 0.0)

    ok = True
    rows = []
    print("results: %s" % root)
    print("chart: %s" % (args.chart or "data/ai_difficulty.dat"))
    print("stats cut at game time %s%s" % (clock(at).strip(), "" if args.at > 0 else " (the shortest match's end)"))
    for m in sorted(done, key=lambda m: m["name"]):
        with open(os.path.join(m["dir"], "game.log"), "rb") as f:
            crashed = b"[CRASH]" in f.read()
        r = analyse(m, at)
        short = bool(r) and r[0]["short"]
        cad = cadence(m.get("lines") or read_log(m["ai_log"]))
        slow = cad is not None and cad[0] > 10.0
        flag = m["status"] + (" CRASH" if crashed else "") + ("" if r else " NO-TELEMETRY") + (" SHORT" if short else "") \
            + (" SLOW" if slow else "")
        if m["status"] != "ok" or crashed or not r:
            ok = False
        print("match %-24s %s (%.0fs real, game %s, AI tick gap median/max %s)" % (
            m["name"], flag, m["secs"], clock(ends[m["name"]]).strip() if r else "-",
            "%.1f/%.0fs" % cad if cad else "-"))
        for row in r:
            row["h2h"] = m["h2h"]
            row["tick_gap"] = list(cad) if cad else None
            row["slow"] = slow
        rows.extend(r)
    counted = [r for r in rows if not r["short"]]

    hdr = "%-22s %-6s %-6s %-9s %5s %4s %5s %4s %4s %4s %3s %3s %4s %5s %5s %5s %3s %3s %3s  %s"
    print(hdr % ("match", "race", "tier", "end state", "score", "rank", "built", "kill", "loss", "army", "pk",
                 "min", "bld", "1inc", "1mil", "1aslt", "asl", "def", "rec", "time in states"))
    for r in rows:
        times = " ".join("%s %s" % (k[:5], clock(v).strip()) for k, v in sorted(r["time"].items(), key=lambda kv: -kv[1]))
        print(hdr % (r["match"], r["race"], r["tier"], r["state"] + ("" if r["alive"] else "†"), r["score"],
                     r["rank"], r["milBuilt"], r["kills"], r["losses"], r["army"], r["peak"], r["mines"],
                     r["buildings"], clock(r["first_income"]) if r["had_income"] else "never", clock(r["first_mil"]),
                     clock(r["first_assault"]), r["assaults"],
                     r["defends"], r["recovers"], times) + (" SHORT" if r["short"] else ""))

    print()
    print("%-8s %3s %7s %6s %6s %6s %5s %5s %6s %6s %6s %5s %5s %5s  %s" % (
        "tier", "n", "score", "built", "kills", "losses", "peak", "mines", "1inc", "1mil", "1aslt", "aslts", "dead",
        "noinc", "rank 1/2/3"))
    for tier in ("EASY", "MEDIUM", "HARD", "ORIGINAL"):
        rs = [r for r in counted if r["tier"] == tier]
        if not rs:
            continue
        ranks = [sum(1 for r in rs if r["rank"] == k) for k in (1, 2, 3)]
        print("%-8s %3d %7.0f %6.1f %6.1f %6.1f %5.1f %5.1f %6s %6s %6s %5.1f %5d %5d  %d/%d/%d" % (
            tier, len(rs), mean([r["score"] for r in rs]), mean([r["milBuilt"] for r in rs]),
            mean([r["kills"] for r in rs]), mean([r["losses"] for r in rs]), mean([r["peak"] for r in rs]),
            mean([r["mines"] for r in rs]), clock(mean([r["first_income"] for r in rs])).strip(),
            clock(mean([r["first_mil"] for r in rs])).strip(),
            clock(mean([r["first_assault"] for r in rs])).strip(), mean([r["assaults"] for r in rs]),
            sum(1 for r in rs if not r["alive"]), sum(1 for r in rs if not r["had_income"] and r["tier"] != "ORIGINAL"),
            ranks[0], ranks[1], ranks[2]))

    pairwise(counted)

    # summary.json stays a list of rows (tools/ai-viewer/test-model.js reads it); each row names
    # the chart its match was played with.
    for r in rows:
        r["chart"] = args.chart or "data/ai_difficulty.dat"
    with open(os.path.join(root, "summary.json"), "w") as f:
        json.dump(rows, f, indent=1)
    sys.exit(0 if ok else 1)


def pairwise(rows):
    """Who did what to whom: per pair of AIs in a match, value/machines/buildings destroyed of
    each other by the cut time; head-to-head matches also get a win/draw/loss per tier pairing."""
    by_match = {}
    for r in rows:
        by_match.setdefault(r["match"], []).append(r)
    pairs = {}
    print()
    print("pairwise (as of the cut time): A destroyed of B value/machines/buildings, and B of A")
    for name in sorted(by_match):
        ais = by_match[name]
        for i in range(len(ais)):
            for j in range(i + 1, len(ais)):
                a, b = ais[i], ais[j]
                ka = a["kills_of"].get(b["race"], {"m": 0, "c": 0, "v": 0})
                kb = b["kills_of"].get(a["race"], {"m": 0, "c": 0, "v": 0})
                if a["alive"] and not b["alive"]:
                    winner, how = a, "eliminated"
                elif b["alive"] and not a["alive"]:
                    winner, how = b, "eliminated"
                elif ka["v"] != kb["v"]:
                    winner, how = (a if ka["v"] > kb["v"] else b), "value"
                else:
                    winner, how = None, "draw"
                print("  %-24s %s %-6s %5.0f/%2d/%2d  vs  %s %-6s %5.0f/%2d/%2d   -> %s" % (
                    name, a["race"], a["tier"], ka["v"], ka["m"], ka["c"], b["race"], b["tier"], kb["v"], kb["m"], kb["c"],
                    ("%s %s (%s)" % (winner["race"], winner["tier"], how)) if winner else "draw"))
                key = tuple(sorted((a["tier"], b["tier"])))
                st = pairs.setdefault(key, {"n": 0, "wins": {key[0]: 0, key[1]: 0}, "draws": 0, "elim": 0,
                                            "dmg": {key[0]: [], key[1]: []}, "kills": {key[0]: [], key[1]: []},
                                            "h2h": a.get("h2h", False)})
                st["n"] += 1
                st["dmg"][a["tier"]].append(ka["v"])
                st["dmg"][b["tier"]].append(kb["v"])
                st["kills"][a["tier"]].append(ka["m"])
                st["kills"][b["tier"]].append(kb["m"])
                if winner is None:
                    st["draws"] += 1
                else:
                    st["wins"][winner["tier"]] += 1
                    st["elim"] += how == "eliminated"
    if not pairs:
        return
    print()
    print("%-18s %3s %-22s %6s %-26s %-26s" % ("pairing", "n", "wins A/B (draws)", "elim", "A: value/machines killed",
                                                 "B: value/machines killed"))
    for key in sorted(pairs):
        st = pairs[key]
        a, b = key
        if a == b:
            wins = "%d (same tier)" % (st["n"] - st["draws"])
        else:
            wins = "%s %d / %s %d (%d)" % (a, st["wins"][a], b, st["wins"][b], st["draws"])
        print("%-18s %3d %-22s %6d %-26s %-26s" % ("%s-%s" % (a, b), st["n"], wins, st["elim"],
              "%.0f / %.1f" % (mean(st["dmg"][a]) or 0, mean(st["kills"][a]) or 0),
              "%.0f / %.1f" % (mean(st["dmg"][b]) or 0, mean(st["kills"][b]) or 0)))


if __name__ == "__main__":
    main()
