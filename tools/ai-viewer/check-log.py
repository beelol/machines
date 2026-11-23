#!/usr/bin/env python3
"""Validate an AI telemetry log against SCHEMA.md (version 1) and print a summary.

  python3 check-log.py PATH [--max-errors N] [--quiet]

Violations (exit code 1) break the contract; warnings are suspicious but allowed
(unknown kinds, unknown line types, a trailing partial line from a live log).
Optional fields (meta.races[].pod, snapshot ids, extra sensors) are checked when present;
unknown extra fields are accepted. A further meta line starts a new match: the checks
restart and the summary describes each match.
Standard library only.
"""
import argparse
import collections
import json
import math
import sys

RACES = ("RED", "BLUE", "GREEN", "YELLOW")
CONTROLLERS = ("PLAYER", "AI")
TIERS = ("EASY", "MEDIUM", "HARD", "ORIGINAL")
DECISION_KINDS = ("mine", "construction", "hold", "gate", "assault", "defend", "defcon", "scout",
                  "production", "recover")
UNIT_KINDS = set("ADCRLSTP")
BUILDING_KINDS = set("PFMSHEGB")
KNOWN_TYPES = ("meta", "tick", "transition", "decision", "snapshot", "end")
SCRIPTED = "ORIGINAL"
WAVE_SENSORS = ("armyHome", "armyOut", "ready", "readySquads", "waveTarget")


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def fmt_t(t):
    t = max(0, int(t))
    return "%d:%02d" % (t // 60, t % 60)


class Checker:
    def __init__(self, max_errors):
        self.max_errors = max_errors
        self.errors = []
        self.n_errors = 0
        self.warnings = collections.Counter()
        self.warn_examples = {}
        self.types = collections.Counter()
        self.unknown_types = collections.Counter()
        self.kinds = collections.Counter()
        self.unknown_kinds = collections.Counter()
        self.matches = []
        self.reset_match()

    def reset_match(self):
        self.meta = None
        self.meta_line = None
        self.race_names = []
        self.controller = {}
        self.states = set()
        self.fsm_edges = set()
        self.cur_state = {}
        self.state_time = collections.defaultdict(lambda: collections.defaultdict(float))
        self.last_tick = {}
        self.transitions = collections.defaultdict(list)
        self.t_first = None
        self.t_last = None
        self.last_t = None
        self.snap_max_u = 0
        self.snap_max_b = 0
        self.ended = None
        self.n_fsm_transitions = 0
        self.ids_seen = {"u": False, "b": False}
        self.id_info = {"u": {}, "b": {}}  # id -> (race index, kind) first seen
        self.wave_seen = False
        self.pods = 0

    def err(self, ln, msg):
        self.n_errors += 1
        if len(self.errors) < self.max_errors:
            self.errors.append("line %d: %s" % (ln, msg))

    def warn(self, ln, key, msg=None):
        self.warnings[key] += 1
        if key not in self.warn_examples:
            self.warn_examples[key] = "line %d%s" % (ln, (": " + msg) if msg else "")

    def race_ok(self, ln, r, what="race"):
        if r not in RACES:
            self.err(ln, "%s %r is not one of %s" % (what, r, "/".join(RACES)))
            return False
        if self.meta is not None and r not in self.race_names:
            self.err(ln, "%s %r is not listed in meta.races" % (what, r))
            return False
        return True

    def check_line(self, ln, raw):
        try:
            o = json.loads(raw)
        except ValueError as e:
            self.err(ln, "not valid JSON (%s)" % e)
            return
        if not isinstance(o, dict):
            self.err(ln, "line is JSON but not an object")
            return
        typ = o.get("type")
        if not isinstance(typ, str):
            self.err(ln, "missing string 'type'")
            return
        self.types[typ] += 1
        if ln == 1 and typ != "meta":
            self.err(ln, "first line must be type 'meta' (got %r)" % typ)
        if typ == "meta":
            if ln != 1:
                # SCHEMA: a further meta line means a new match started in the same file
                self.warn(ln, "further meta line: a new match started in this file")
                self.finish_match()
                self.reset_match()
            self.meta_line = ln
            self.check_meta(ln, o)
            return
        if typ not in KNOWN_TYPES:
            self.unknown_types[typ] += 1
            self.warn(ln, "unknown line type", typ)
        t = o.get("t")
        if typ in KNOWN_TYPES:
            if not is_num(t):
                self.err(ln, "%s: 't' must be a number (got %r)" % (typ, t))
                return
            if t < 0:
                self.err(ln, "%s: negative t %r" % (typ, t))
        if is_num(t):
            if self.last_t is not None and t < self.last_t:
                self.err(ln, "t %.3f goes backwards (previous %.3f)" % (t, self.last_t))
            self.last_t = t if self.last_t is None else max(t, self.last_t)
            self.t_first = t if self.t_first is None else self.t_first
            self.t_last = t
        if self.ended is not None and typ in KNOWN_TYPES:
            self.err(ln, "%s line after the 'end' line" % typ)
        getattr(self, "check_" + typ, lambda ln, o: None)(ln, o)

    def check_meta(self, ln, o):
        self.meta = o
        if o.get("version") != 1:
            self.err(ln, "meta.version should be 1 (got %r)" % o.get("version"))
        for k in ("scenario", "planet"):
            if k in o and not isinstance(o[k], str):
                self.err(ln, "meta.%s must be a string" % k)
        w = o.get("world")
        if not isinstance(w, dict) or not all(is_num(w.get(k)) for k in ("minX", "minY", "maxX", "maxY")):
            self.err(ln, "meta.world must have numeric minX, minY, maxX, maxY")
        elif not (w["minX"] < w["maxX"] and w["minY"] < w["maxY"]):
            self.err(ln, "meta.world is empty or inverted: %r" % w)
        races = o.get("races")
        if not isinstance(races, list) or not races:
            self.err(ln, "meta.races must be a non-empty list")
            races = []
        for i, r in enumerate(races):
            if not isinstance(r, dict):
                self.err(ln, "meta.races[%d] is not an object" % i)
                continue
            name = r.get("race")
            if name not in RACES:
                self.err(ln, "meta.races[%d].race %r invalid" % (i, name))
            if name in self.race_names:
                self.err(ln, "meta.races lists %r twice" % name)
            self.race_names.append(name)
            c = r.get("controller")
            self.controller[name] = c
            if "pod" in r:
                pod = r["pod"]
                if not (isinstance(pod, list) and len(pod) == 2 and all(is_num(v) for v in pod)):
                    self.err(ln, "meta.races[%d].pod must be [x, y] numbers (got %r)" % (i, pod))
                else:
                    self.pods += 1
                    self.in_world(ln, pod[0], pod[1], "meta.races[].pod")
            if c not in CONTROLLERS:
                self.err(ln, "meta.races[%d].controller %r invalid" % (i, c))
            if c == "AI":
                if r.get("tier") not in TIERS:
                    self.err(ln, "meta.races[%d] (AI) tier %r not in %s" % (i, r.get("tier"), TIERS))
                if not isinstance(r.get("script"), str):
                    self.err(ln, "meta.races[%d] (AI) needs a string 'script'" % i)
        fsm = o.get("fsm")
        if not isinstance(fsm, dict):
            self.err(ln, "meta.fsm missing")
            return
        for i, s in enumerate(fsm.get("states") or []):
            if not isinstance(s, dict) or not all(isinstance(s.get(k), str) for k in ("id", "label", "goal")):
                self.err(ln, "fsm.states[%d] needs string id, label, goal" % i)
                continue
            if s["id"] in self.states:
                self.err(ln, "fsm state %r defined twice" % s["id"])
            self.states.add(s["id"])
        if not self.states:
            self.err(ln, "fsm.states is empty")
        for i, tr in enumerate(fsm.get("transitions") or []):
            if not isinstance(tr, dict):
                self.err(ln, "fsm.transitions[%d] is not an object" % i)
                continue
            for k in ("from", "to"):
                if tr.get(k) not in self.states:
                    self.err(ln, "fsm.transitions[%d].%s %r is not a state" % (i, k, tr.get(k)))
            for k in ("label", "when"):
                if not isinstance(tr.get(k), str):
                    self.err(ln, "fsm.transitions[%d].%s must be a string" % (i, k))
            self.fsm_edges.add((tr.get("from"), tr.get("to")))
            self.n_fsm_transitions += 1
        if "params" in o and not isinstance(o["params"], dict):
            self.err(ln, "meta.params must be an object")
        elif isinstance(o.get("params"), dict):
            for tier, vals in o["params"].items():
                if not isinstance(vals, dict):
                    self.err(ln, "meta.params.%s must be an object" % tier)
                elif "HOME_RADIUS" in vals and not (is_num(vals["HOME_RADIUS"]) and vals["HOME_RADIUS"] >= 0):
                    self.err(ln, "meta.params.%s.HOME_RADIUS must be a non-negative number" % tier)

    def advance_state(self, race, t):
        cur = self.cur_state.get(race)
        if cur:
            st, t0 = cur
            self.state_time[race][st] += max(0.0, t - t0)
            self.cur_state[race] = (st, t)

    def check_tick(self, ln, o):
        r = o.get("race")
        if not self.race_ok(ln, r):
            return
        if self.controller.get(r) == "PLAYER":
            self.warn(ln, "tick for a PLAYER race", r)
        st = o.get("state")
        if not isinstance(st, str):
            self.err(ln, "tick.state must be a string")
        elif self.states and st not in self.states:
            self.err(ln, "tick.state %r is not in meta.fsm.states" % st)
        elif st == SCRIPTED and self.tier_of(r) not in (None, SCRIPTED):
            self.warn(ln, "tick.state ORIGINAL for a race whose tier is not ORIGINAL", r)
        elif st != SCRIPTED and self.tier_of(r) == SCRIPTED:
            self.warn(ln, "ORIGINAL-tier race in a state-machine state", "%s %s" % (r, st))
        since = o.get("since")
        if not is_num(since):
            self.err(ln, "tick.since must be a number")
        elif since > o["t"] + 1e-6:
            self.err(ln, "tick.since %.3f is after t %.3f" % (since, o["t"]))
        if not isinstance(o.get("goal"), str):
            self.err(ln, "tick.goal must be a string")
        s = o.get("s")
        if not isinstance(s, dict):
            self.err(ln, "tick.s must be an object")
        else:
            bad = [k for k, v in s.items() if not is_num(v)]
            if bad:
                self.err(ln, "tick.s values must be numbers: %s" % ", ".join(bad[:5]))
            if any(k in s for k in WAVE_SENSORS):
                self.wave_seen = True
                neg = [k for k in WAVE_SENSORS if is_num(s.get(k)) and s[k] < 0]
                if neg:
                    self.warn(ln, "negative wave sensor", ", ".join(neg))
        f = o.get("f")
        if f is not None and not isinstance(f, dict):
            self.err(ln, "tick.f must be an object")
        elif isinstance(f, dict):
            bad = [k for k, v in f.items() if not isinstance(v, (bool, str))]
            if bad:
                self.err(ln, "tick.f values must be booleans or strings: %s" % ", ".join(bad[:5]))
        if isinstance(st, str):
            cur = self.cur_state.get(r)
            if cur is None:
                self.cur_state[r] = (st, o["t"])
            else:
                self.advance_state(r, o["t"])
                if cur[0] != st:
                    self.warn(ln, "tick state differs from the last transition/tick (no transition line)",
                              "%s %s -> %s" % (r, cur[0], st))
                    self.cur_state[r] = (st, o["t"])
            last = self.transitions[r][-1] if self.transitions[r] else None
            if last and is_num(since) and last[2] == st and abs(last[0] - since) > 1e-6:
                self.warn(ln, "tick.since differs from the transition time", "%s %s" % (r, st))
        self.last_tick[r] = o

    def tier_of(self, race):
        for r in (self.meta or {}).get("races") or []:
            if isinstance(r, dict) and r.get("race") == race:
                return r.get("tier")
        return None

    def check_transition(self, ln, o):
        r = o.get("race")
        if not self.race_ok(ln, r):
            return
        if SCRIPTED in (o.get("from"), o.get("to")):
            self.warn(ln, "transition into or out of ORIGINAL (documented as having none)", r)
        fr, to = o.get("from"), o.get("to")
        for k, v in (("from", fr), ("to", to)):
            if not isinstance(v, str) or (self.states and v not in self.states):
                self.err(ln, "transition.%s %r is not in meta.fsm.states" % (k, v))
        if not isinstance(o.get("why"), str):
            self.err(ln, "transition.why must be a string")
        if self.fsm_edges and (fr, to) not in self.fsm_edges:
            self.warn(ln, "transition not listed in meta.fsm.transitions", "%s -> %s" % (fr, to))
        cur = self.cur_state.get(r)
        if cur and cur[0] != fr:
            self.warn(ln, "transition.from is not the race's current state", "%s is %s, from=%s" % (r, cur[0], fr))
        self.advance_state(r, o["t"])
        self.cur_state[r] = (to, o["t"])
        self.transitions[r].append((o["t"], fr, to))

    def check_decision(self, ln, o):
        r = o.get("race")
        self.race_ok(ln, r)
        k = o.get("kind")
        if not isinstance(k, str):
            self.err(ln, "decision.kind must be a string")
        else:
            self.kinds[k] += 1
            if k not in DECISION_KINDS:
                self.unknown_kinds[k] += 1
                self.warn(ln, "decision kind not in the documented list", k)
        if not isinstance(o.get("text"), str):
            self.err(ln, "decision.text must be a string")
        hx, hy = "x" in o, "y" in o
        if hx != hy:
            self.err(ln, "decision has only one of x/y")
        elif hx:
            if not (is_num(o["x"]) and is_num(o["y"])):
                self.err(ln, "decision x/y must be numbers")
            else:
                self.in_world(ln, o["x"], o["y"], "decision")

    def in_world(self, ln, x, y, what):
        w = (self.meta or {}).get("world")
        if isinstance(w, dict) and all(is_num(w.get(k)) for k in ("minX", "minY", "maxX", "maxY")):
            if not (w["minX"] <= x <= w["maxX"] and w["minY"] <= y <= w["maxY"]):
                self.warn(ln, "%s position outside meta.world" % what, "(%s, %s)" % (x, y))

    def check_snapshot(self, ln, o):
        n = len(self.race_names) or len(RACES)
        for key, size, kinds in (("u", 4, UNIT_KINDS), ("b", 5, BUILDING_KINDS)):
            ids_here = set()
            arr = o.get(key)
            if arr is None:
                self.warn(ln, "snapshot without '%s'" % key)
                continue
            if not isinstance(arr, list):
                self.err(ln, "snapshot.%s must be a list" % key)
                continue
            bad = 0
            for it in arr:
                if not (isinstance(it, list) and len(it) >= size and is_int(it[0]) and 0 <= it[0] < n
                        and isinstance(it[1], str) and is_num(it[2]) and is_num(it[3])):
                    bad += 1
                    continue
                if key == "b" and it[4] not in (0, 1):
                    bad += 1
                    continue
                if len(it) > size:
                    uid = it[size]
                    if not is_int(uid):
                        self.err(ln, "snapshot.%s: id (element %d) must be an integer (got %r)" % (key, size + 1, uid))
                    else:
                        self.ids_seen[key] = True
                        if uid in ids_here:
                            self.err(ln, "snapshot.%s: id %d appears twice in one snapshot" % (key, uid))
                        ids_here.add(uid)
                        first = self.id_info[key].setdefault(uid, (it[0], it[1]))
                        if first != (it[0], it[1]):
                            self.warn(ln, "snapshot id changed race or kind between snapshots",
                                      "%s id %d: %s -> %s" % (key, uid, first, (it[0], it[1])))
                elif self.ids_seen[key]:
                    self.warn(ln, "snapshot.%s entry without an id after entries with ids" % key)
                if not (is_int(it[2]) and is_int(it[3])):
                    self.warn(ln, "snapshot coordinates not rounded to integers")
                if it[1] not in kinds:
                    self.warn(ln, "unknown snapshot %s kind" % key, it[1])
                self.in_world(ln, it[2], it[3], "snapshot")
            if bad:
                self.err(ln, "snapshot.%s: %d malformed entries (want [raceIndex, kind, x, y%s])" % (
                    key, bad, ", complete" if key == "b" else ""))
        if isinstance(o.get("u"), list):
            self.snap_max_u = max(self.snap_max_u, len(o["u"]))
        if isinstance(o.get("b"), list):
            self.snap_max_b = max(self.snap_max_b, len(o["b"]))

    def check_end(self, ln, o):
        if not isinstance(o.get("reason"), str):
            self.err(ln, "end.reason must be a string")
        self.ended = o
        for r in list(self.cur_state):
            self.advance_state(r, o["t"])


    def finish_match(self):
        """Close the current match: account time up to its end and store its summary lines."""
        if self.meta is None and self.t_first is None:
            return
        if self.ended is None:
            for r in list(self.cur_state):
                if self.t_last is not None:
                    self.advance_state(r, self.t_last)
        self.matches.append(self.match_summary())

    def match_summary(self):
        out = []
        p = out.append
        if self.meta:
            m = self.meta
            p("scenario:  %s / %s, world %s" % (m.get("scenario"), m.get("planet"), m.get("world")))
            for r in m.get("races") or []:
                if isinstance(r, dict):
                    p("  race %-6s %-6s %-8s %-20s%s" % (r.get("race"), r.get("controller"), r.get("tier", ""), r.get("script", ""),
                                                      " pod %s" % (r["pod"],) if "pod" in r else ""))
            p("fsm:       %d states, %d transitions (%d distinct from/to pairs)" % (
                len(self.states), self.n_fsm_transitions, len(self.fsm_edges)))
        if self.t_first is not None:
            p("time span: %s .. %s (%.1f s)%s" % (fmt_t(self.t_first), fmt_t(self.t_last), self.t_last - self.t_first,
                                                 ", ended: %s at %s" % (self.ended.get("reason"), fmt_t(self.ended["t"])) if self.ended
                                                 else ", no end line (live or crashed)"))
        opt = []
        if self.pods:
            opt.append("pod positions")
        if self.ids_seen["u"] or self.ids_seen["b"]:
            opt.append("snapshot ids (%s)" % "/".join(k for k in ("u", "b") if self.ids_seen[k]))
        if self.wave_seen:
            opt.append("wave sensors")
        p("optional:  " + (", ".join(opt) if opt else "none of pod / ids / wave sensors"))
        p("snapshots: max %d machines, %d constructions" % (self.snap_max_u, self.snap_max_b))
        t_end = self.ended["t"] if self.ended else self.t_last
        for r in sorted(set(self.state_time) | set(self.transitions) | set(self.last_tick),
                        key=lambda r: self.race_names.index(r) if r in self.race_names else 99):
            times = self.state_time[r]
            seen = ", ".join("%s %s" % (st, fmt_t(times[st])) for st in sorted(times, key=lambda s: -times[s]))
            p("  %-6s %2d transitions; time in state: %s" % (r, len(self.transitions[r]), seen))
            if r in self.last_tick:
                lt = self.last_tick[r]
                gap = (t_end or lt["t"]) - lt["t"]
                p("         last tick %s: %s, goal %r%s" % (fmt_t(lt["t"]), lt.get("state"), lt.get("goal"),
                                                         "  (stopped ticking %.0f s before the end: eliminated?)" % gap if gap > 30 else ""))
        all_states = set(s for r in self.state_time for s in self.state_time[r])
        if self.states:
            never = sorted(self.states - all_states)
            p("states seen: %s%s" % (", ".join(sorted(all_states)), ("; never entered: " + ", ".join(never)) if never else ""))
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--max-errors", type=int, default=30)
    a = ap.parse_args()

    c = Checker(a.max_errors)
    lines = 0
    partial = False
    with open(a.path, "rb") as f:
        for ln, raw in enumerate(f, 1):
            lines = ln
            if not raw.endswith(b"\n"):
                partial = True
                c.warn(ln, "trailing line without newline (ignored, as a live reader would)")
                break
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                c.err(ln, "not valid UTF-8")
                continue
            if not text.strip():
                c.warn(ln, "blank line")
                continue
            c.check_line(ln, text)
    if lines == 0:
        c.err(0, "file is empty (no meta line)")
    c.finish_match()

    print("file:      %s (%d lines%s)" % (a.path, lines, ", last line partial" if partial else ""))
    print("lines:     " + ", ".join("%s %d" % kv for kv in sorted(c.types.items(), key=lambda kv: -kv[1])))
    if c.kinds:
        print("decisions: " + ", ".join("%s %d" % kv for kv in sorted(c.kinds.items(), key=lambda kv: -kv[1])))
    for i, m in enumerate(c.matches):
        if len(c.matches) > 1:
            print("--- match %d of %d" % (i + 1, len(c.matches)))
        for line in m:
            print(line)
    if c.warnings:
        print("warnings:")
        for k, n in c.warnings.most_common():
            print("  %5d x %s (first: %s)" % (n, k, c.warn_examples[k]))
    if c.n_errors:
        print("SCHEMA VIOLATIONS: %d" % c.n_errors)
        for e in c.errors:
            print("  " + e)
        if c.n_errors > len(c.errors):
            print("  ... %d more" % (c.n_errors - len(c.errors)))
        sys.exit(1)
    print("OK: no schema violations")


if __name__ == "__main__":
    main()
