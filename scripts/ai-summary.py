#!/usr/bin/env python3
"""Summarise AI telemetry logs (tools/ai-viewer/SCHEMA.md) written by MACH_AI_LOG / MACH_DEV.

  scripts/ai-summary.py LOG.jsonl [LOG.jsonl ...]

For each AI: one row with its tier, final state and stats, when it first built a military
unit and first attacked, how many assaults it launched and the time spent in each state;
then every state transition with its time and reason. Standard library only.
"""
import json
import sys


def clock(t):
    if t is None:
        return "-"
    t = max(0, int(t))
    return "%d:%02d" % (t // 60, t % 60)


def read_log(path):
    lines = []
    with open(path, "rb") as f:
        for raw in f:
            if not raw.endswith(b"\n"):
                break  # a live log's partial last line
            try:
                lines.append(json.loads(raw))
            except ValueError:
                pass
    return lines


def summarise(path):
    lines = read_log(path)
    meta = next((o for o in lines if o.get("type") == "meta"), None)
    if meta is None:
        print("%s: no meta line" % path)
        return
    states = [s["id"] for s in meta.get("fsm", {}).get("states", [])]
    ais = [r for r in meta.get("races", []) if r.get("controller") == "AI"]
    end = next((o for o in lines if o.get("type") == "end"), None)
    t_end = end["t"] if end else max((o.get("t", 0) for o in lines if "t" in o), default=0)

    info = {}
    for r in ais:
        info[r["race"]] = {"tier": r.get("tier", ""), "script": r.get("script", ""), "last": None,
                           "first_mil": None, "first_assault": None, "assaults": 0,
                           "state": None, "since": None, "time": {}, "transitions": []}

    def advance(a, t):
        if a["state"] is not None:
            a["time"][a["state"]] = a["time"].get(a["state"], 0.0) + max(0.0, t - a["since"])
            a["since"] = t

    for o in lines:
        typ = o.get("type")
        a = info.get(o.get("race"))
        if a is None:
            continue
        if typ == "tick":
            if a["state"] is None:
                a["state"], a["since"] = o.get("state"), o["t"]
            advance(a, o["t"])
            a["state"] = o.get("state")
            a["last"] = o
            if a["first_mil"] is None and o.get("s", {}).get("milBuilt", 0) > 0:
                a["first_mil"] = o["t"]
        elif typ == "transition":
            if a["state"] is None:
                a["state"], a["since"] = o.get("from"), o["t"]
            advance(a, o["t"])
            a["state"] = o.get("to")
            a["transitions"].append(o)
            if o.get("to") == "ASSAULT":
                a["assaults"] += 1
                if a["first_assault"] is None:
                    a["first_assault"] = o["t"]
    for a in info.values():
        advance(a, t_end)

    print("== %s" % path)
    print("   %s / %s, %s, %s" % (meta.get("scenario"), meta.get("planet"), clock(t_end),
                                 "ended: %s" % end.get("reason") if end else "no end line"))
    cols = ["race", "tier", "state", "score", "milBuilt", "kills", "losses", "mines", "carriers", "army",
            "1st mil", "1st assault", "assaults"]
    used_states = [s for s in states if any(s in a["time"] for a in info.values())]
    cols += ["t " + s for s in used_states]
    rows = []
    for r in ais:
        a = info[r["race"]]
        s = (a["last"] or {}).get("s", {})
        row = [r["race"], a["tier"], a["state"] or "-"]
        row += [str(s.get(k, "-")) for k in ("score", "milBuilt", "kills", "losses", "mines", "carriers", "army")]
        row += [clock(a["first_mil"]), clock(a["first_assault"]), str(a["assaults"])]
        row += [clock(a["time"].get(st)) if st in a["time"] else "-" for st in used_states]
        rows.append(row)
    widths = [max(len(c), *(len(row[i]) for row in rows)) if rows else len(c) for i, c in enumerate(cols)]
    print("   " + "  ".join(c.ljust(widths[i]) for i, c in enumerate(cols)))
    for row in rows:
        print("   " + "  ".join(v.ljust(widths[i]) for i, v in enumerate(row)))
    for r in ais:
        a = info[r["race"]]
        print("   %s %s (%s): %d transitions" % (r["race"], a["tier"], a["script"], len(a["transitions"])))
        for tr in a["transitions"]:
            print("     %6s  %-9s -> %-9s  %s" % (clock(tr["t"]), tr.get("from"), tr.get("to"), tr.get("why") or "(no reason)"))
    print()


def main():
    if len(sys.argv) < 2:
        print(__doc__.strip())
        sys.exit(2)
    for path in sys.argv[1:]:
        summarise(path)


if __name__ == "__main__":
    main()
