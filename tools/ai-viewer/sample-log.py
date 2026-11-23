#!/usr/bin/env python3
"""Write a realistic synthetic AI telemetry log in the format of SCHEMA.md.

A small, deterministic (per --seed) simulation: four races on a 2400 x 1800 map,
RED is the human player, BLUE/GREEN/YELLOW are AIs (HARD/MEDIUM/EASY) running a
5-state machine. Units move plausibly: constructors work near base, carriers
shuttle between mines and the pod, geo locators survey sites, attack groups march
to an enemy base during ASSAULT and fight there.

  python3 sample-log.py --out /tmp/ai-sample.jsonl
  python3 sample-log.py --out /tmp/live.jsonl --live --speed 20
  python3 sample-log.py --out /tmp/noisy.jsonl --noise   # malformed/unknown lines too
  python3 sample-log.py --tiers ORIGINAL,HARD,EASY      # BLUE runs the original scripted AI
  python3 sample-log.py --v1                            # first-version format: no pods, ids or wave sensors

By default the optional fields of SCHEMA.md are written too: meta.races[].pod, snapshot ids,
the wave sensors (armyHome, armyOut, ready, readySquads, waveTarget) and HOME_RADIUS in params.

Standard library only.
"""
import argparse
import json
import math
import random
import sys
import time

RACE_NAMES = ["RED", "BLUE", "GREEN", "YELLOW"]
WORLD = {"minX": 0, "minY": 0, "maxX": 2400, "maxY": 1800}
STEP = 5.0  # simulation step and snapshot interval, game seconds

FSM = {
    "states": [
        {"id": "BOOTSTRAP", "label": "Bootstrap", "goal": "Get income running"},
        {"id": "BUILD_UP", "label": "Build up", "goal": "Build the base and an army"},
        {"id": "ASSAULT", "label": "Assault", "goal": "Destroy the chosen enemy base"},
        {"id": "DEFEND", "label": "Defend", "goal": "Clear enemies from the base"},
        {"id": "RECOVER", "label": "Recover", "goal": "Rebuild the economy after heavy losses"},
    ],
    "transitions": [
        {"from": "BOOTSTRAP", "to": "BUILD_UP", "label": "income up",
         "when": "mines >= BOOTSTRAP_MINES and carriers >= BOOTSTRAP_CARRIERS, or BOOTSTRAP_TIMEOUT elapsed"},
        {"from": "BUILD_UP", "to": "ASSAULT", "label": "army ready",
         "when": "army >= ASSAULT_ARMY, a target is known and REGROUP_TIME spent in build up (attack gate opens)"},
        {"from": "BUILD_UP", "to": "DEFEND", "label": "attacked",
         "when": "threat >= DEFEND_THREAT (enemy military units within 600 of the pod)"},
        {"from": "ASSAULT", "to": "BUILD_UP", "label": "wave spent",
         "when": "assault group <= RETREAT_ARMY, target destroyed, or ASSAULT_TIMEOUT elapsed"},
        {"from": "ASSAULT", "to": "DEFEND", "label": "base threatened",
         "when": "threat >= DEFEND_THREAT while the army is away"},
        {"from": "ASSAULT", "to": "RECOVER", "label": "army lost",
         "when": "assault group <= RETREAT_ARMY and bmu < RECOVER_BMU"},
        {"from": "DEFEND", "to": "BUILD_UP", "label": "all clear",
         "when": "threat == 0 for CLEAR_TIME seconds"},
        {"from": "DEFEND", "to": "RECOVER", "label": "base crippled",
         "when": "constructions <= CRIPPLED_CONSTRUCTIONS or mines == 0"},
        {"from": "RECOVER", "to": "BUILD_UP", "label": "economy back",
         "when": "bmu >= RECOVER_BMU and mines >= RECOVER_MINES"},
    ],
}

ORIGINAL_STATE = {"id": "ORIGINAL", "label": "Original AI", "goal": "The original game's AI: no state machine"}

PARAMS = {
    "HARD": {"BOOTSTRAP_MINES": 3, "BOOTSTRAP_CARRIERS": 3, "BOOTSTRAP_TIMEOUT": 240,
             "ASSAULT_ARMY": 12, "RETREAT_ARMY": 3, "DEFEND_THREAT": 4, "CLEAR_TIME": 15,
             "ASSAULT_TIMEOUT": 360, "REGROUP_TIME": 45, "RECOVER_BMU": 400, "RECOVER_MINES": 2,
             "CRIPPLED_CONSTRUCTIONS": 3, "MAX_MINES": 5, "MAX_FACTORIES": 3,
             "MAX_CONSTRUCTORS": 4, "PROD_INTERVAL": 11, "TARGETING": "weakest",
             "HOME_RADIUS": 520, "SQUAD_SIZE": 4},
    "MEDIUM": {"BOOTSTRAP_MINES": 3, "BOOTSTRAP_CARRIERS": 2, "BOOTSTRAP_TIMEOUT": 300,
               "ASSAULT_ARMY": 8, "RETREAT_ARMY": 2, "DEFEND_THREAT": 4, "CLEAR_TIME": 20,
               "ASSAULT_TIMEOUT": 300, "REGROUP_TIME": 60, "RECOVER_BMU": 300, "RECOVER_MINES": 2,
               "CRIPPLED_CONSTRUCTIONS": 3, "MAX_MINES": 4, "MAX_FACTORIES": 2,
               "MAX_CONSTRUCTORS": 3, "PROD_INTERVAL": 16, "TARGETING": "nearest",
               "HOME_RADIUS": 480, "SQUAD_SIZE": 4},
    "EASY": {"BOOTSTRAP_MINES": 2, "BOOTSTRAP_CARRIERS": 2, "BOOTSTRAP_TIMEOUT": 360,
             "ASSAULT_ARMY": 6, "RETREAT_ARMY": 1, "DEFEND_THREAT": 3, "CLEAR_TIME": 25,
             "ASSAULT_TIMEOUT": 240, "REGROUP_TIME": 90, "RECOVER_BMU": 250, "RECOVER_MINES": 1,
             "CRIPPLED_CONSTRUCTIONS": 2, "MAX_MINES": 3, "MAX_FACTORIES": 1,
             "MAX_CONSTRUCTORS": 2, "PROD_INTERVAL": 24, "TARGETING": "nearest",
             "HOME_RADIUS": 450, "SQUAD_SIZE": 3},
}
PARAMS["ORIGINAL"] = dict(PARAMS["MEDIUM"], PROD_INTERVAL=20)
V1_ONLY_PARAMS = ("HOME_RADIUS", "SQUAD_SIZE")

COST = {"M": 50, "F": 150, "S": 120, "G": 100, "E": 80, "H": 140, "B": 60,
        "A": 60, "D": 90, "C": 50, "R": 40, "L": 45, "T": 70}
BUILD_WORK = {"M": 30, "F": 50, "S": 45, "G": 40, "E": 30, "H": 45, "B": 20, "P": 60}
SPEED = {"A": 45, "D": 40, "C": 35, "R": 60, "L": 55, "S": 55, "T": 35, "P": 50}  # per step
MILITARY = ("A", "D")


def dist(ax, ay, bx, by):
    return math.hypot(ax - bx, ay - by)


def clamp_world(x, y, margin=40):
    return (min(max(x, WORLD["minX"] + margin), WORLD["maxX"] - margin),
            min(max(y, WORLD["minY"] + margin), WORLD["maxY"] - margin))


class Building:
    __slots__ = ("kind", "x", "y", "complete", "work", "need", "id")

    def __init__(self, kind, x, y, complete=False, uid=0):
        self.kind, self.x, self.y = kind, x, y
        self.id = uid
        self.complete = complete
        self.work = 0.0
        self.need = BUILD_WORK.get(kind, 40)


class Unit:
    __slots__ = ("kind", "x", "y", "task", "data", "ox", "oy", "id")

    def __init__(self, kind, x, y, rng, uid=0):
        self.kind, self.x, self.y = kind, x, y
        self.id = uid
        self.task = None
        self.data = None
        a = rng.uniform(0, 2 * math.pi)
        r = rng.uniform(10, 55)
        self.ox, self.oy = math.cos(a) * r, math.sin(a) * r

    def move_to(self, tx, ty, d=None):
        d = SPEED.get(self.kind, 40) if d is None else d
        dx, dy = tx - self.x, ty - self.y
        L = math.hypot(dx, dy)
        if L <= d:
            self.x, self.y = tx, ty
            return True
        self.x += dx / L * d
        self.y += dy / L * d
        return False


class Race:
    def __init__(self, sim, idx, name, controller, tier, base):
        self.sim, self.idx, self.name = sim, idx, name
        self.controller, self.tier = controller, tier
        self.p = PARAMS.get(tier or "MEDIUM")
        self.scripted = tier == "ORIGINAL"
        self.last_raid = -999.0
        self.rng = sim.rng
        self.bx, self.by = base
        cx, cy = (WORLD["maxX"] / 2, WORLD["maxY"] / 2)
        L = dist(self.bx, self.by, cx, cy)
        self.rx = self.bx + (cx - self.bx) / L * 150
        self.ry = self.by + (cy - self.by) / L * 150
        self.buildings = [Building("P", self.bx, self.by, True, sim.new_id())]
        self.units = []
        for k in ("C", "C", "R", "L"):
            self.spawn(k)
        if controller == "PLAYER":
            for _ in range(3):
                self.spawn("A")
            x, y = self.bx + 90, self.by + 60
            self.buildings.append(Building("F", x, y, True, self.sim.new_id()))
        self.bmu = 450.0
        self.earned = 0.0
        self.delivered = []  # (t, amount)
        self.sites = []
        for _ in range(6):
            a = self.rng.uniform(0, 2 * math.pi)
            r = self.rng.uniform(200, 480)
            self.sites.append(list(clamp_world(self.bx + math.cos(a) * r, self.by + math.sin(a) * r, 70)) + [False])
        self.sites.sort(key=lambda s: dist(s[0], s[1], self.bx, self.by))
        self.state, self.since = ("ORIGINAL" if self.scripted else "BOOTSTRAP"), 0.0
        self.mode = "home"
        self.target = None
        self.gx = self.gy = None
        self.last_prod = -999.0
        self.clear_since = None
        self.defcon = "LOW"
        self.gate = "closed"
        self.hold = None
        self.kills = self.losses = self.mil_built = 0
        self.known = set()
        self.assault_report = 0.0
        self.raids = []

    # ---- helpers
    def spawn(self, kind, at=None):
        x, y = at if at else (self.bx, self.by)
        u = Unit(kind, x + self.rng.uniform(-20, 20), y + self.rng.uniform(-20, 20), self.rng, self.sim.new_id())
        self.units.append(u)
        return u

    def count(self, kind, complete_only=True):
        return sum(1 for b in self.buildings if b.kind == kind and (b.complete or not complete_only))

    def army(self):
        return [u for u in self.units if u.kind in MILITARY]

    def alive(self):
        return bool(self.buildings)

    def free_spot(self, rmin=60, rmax=190):
        for _ in range(30):
            a = self.rng.uniform(0, 2 * math.pi)
            r = self.rng.uniform(rmin, rmax)
            x, y = clamp_world(self.bx + math.cos(a) * r, self.by + math.sin(a) * r, 50)
            if all(dist(x, y, b.x, b.y) > 45 for b in self.buildings):
                return x, y
        return clamp_world(self.bx + self.rng.uniform(-rmax, rmax), self.by + self.rng.uniform(-rmax, rmax))

    def enemies_near(self, x, y, r, military=True):
        out = []
        for o in self.sim.races:
            if o is self:
                continue
            for u in o.units:
                if (not military or u.kind in MILITARY) and dist(u.x, u.y, x, y) <= r:
                    out.append(u)
        return out

    def threat(self):
        return len(self.enemies_near(self.bx, self.by, 600))

    def enemy_army_seen(self):
        seen = set()
        mine = self.army()
        for o in self.sim.races:
            if o is self:
                continue
            for u in o.army():
                if dist(u.x, u.y, self.bx, self.by) < 800 or any(dist(u.x, u.y, m.x, m.y) < 300 for m in mine):
                    seen.add(id(u))
        return len(seen)

    def income(self, t):
        self.delivered = [d for d in self.delivered if d[0] > t - 60]
        return round(sum(d[1] for d in self.delivered) / 60.0 + 2.0, 1)

    def queue(self, kind, x, y):
        if self.bmu < COST[kind]:
            return None
        self.bmu -= COST[kind]
        b = Building(kind, round(x), round(y), uid=self.sim.new_id())
        self.buildings.append(b)
        return b

    def build_unit(self, kind):
        if self.bmu < COST[kind]:
            return None
        src = [b for b in self.buildings if b.complete and b.kind == ("F" if kind in MILITARY else "P")]
        if not src:
            src = [b for b in self.buildings if b.complete]
        if not src:
            return None
        self.bmu -= COST[kind]
        b = self.rng.choice(src)
        return self.spawn(kind, (b.x, b.y))

    # ---- movement, every step (all races)
    def move(self, t):
        if any(b.kind == "P" for b in self.buildings):
            self.bmu += 2.0 * STEP  # pod trickle
            self.earned += 2.0 * STEP
        mines = [b for b in self.buildings if b.kind == "M" and b.complete]
        pod = next((b for b in self.buildings if b.kind == "P"), None)
        jobs = [b for b in self.buildings if not b.complete]
        for u in self.units:
            if u.kind == "C":
                if u.task is not None and (u.task.complete or u.task not in self.buildings):
                    u.task = None
                if u.task is None and jobs:
                    u.task = min(jobs, key=lambda b: dist(b.x, b.y, u.x, u.y))
                if u.task is not None:
                    b = u.task
                    if u.move_to(b.x + u.ox * 0.4, b.y + u.oy * 0.4):
                        b.work += STEP
                        if b.work >= b.need:
                            b.complete = True
                else:
                    tx = self.bx + u.ox * 2.5 + self.rng.uniform(-30, 30)
                    ty = self.by + u.oy * 2.5 + self.rng.uniform(-30, 30)
                    u.move_to(*clamp_world(tx, ty), d=15)
            elif u.kind == "R":
                if not mines or pod is None:
                    if pod is not None:
                        u.move_to(pod.x + u.ox, pod.y + u.oy, d=20)
                    u.task = None
                    continue
                if u.task is None or (u.data is not None and u.data not in mines):
                    load = {id(m): 0 for m in mines}
                    for o in self.units:
                        if o.kind == "R" and o.data is not None and id(o.data) in load:
                            load[id(o.data)] += 1
                    u.data = min(mines, key=lambda m: (load[id(m)], dist(m.x, m.y, u.x, u.y)))
                    u.task = ("to_mine", 0)
                phase, until = u.task
                m = u.data
                if phase == "to_mine":
                    if u.move_to(m.x + 12, m.y + 12):
                        u.task = ("load", t + 10)
                elif phase == "load":
                    if t >= until:
                        u.task = ("to_pod", 0)
                elif phase == "to_pod":
                    if u.move_to(pod.x + 18, pod.y - 14):
                        u.task = ("unload", t + 5)
                        amt = 34.0 + self.count("S") * 10
                        self.bmu += amt
                        self.earned += amt
                        self.delivered.append((t, amt))
                elif phase == "unload":
                    if t >= until:
                        u.task = ("to_mine", 0)
            elif u.kind in ("L", "S"):
                if u.task is None:
                    todo = [s for s in self.sites if not s[2]]
                    if todo:
                        u.task = min(todo, key=lambda s: dist(s[0], s[1], u.x, u.y))
                    else:
                        others = [o for o in self.sim.races if o is not self and o.alive()]
                        if others:
                            o = self.rng.choice(others)
                            u.task = [o.bx + self.rng.uniform(-350, 350), o.by + self.rng.uniform(-350, 350), "enemy"]
                if u.task is not None and u.move_to(*clamp_world(u.task[0], u.task[1])):
                    if u.task[2] is False:
                        u.task[2] = True
                        self.sim.decide(self, "scout", "geo locator surveyed site: %d deposits" % self.rng.randint(1, 4),
                                        u.task[0], u.task[1], soon=True)
                    else:
                        for o in self.sim.races:
                            if o is not self:
                                for b in o.buildings:
                                    if dist(b.x, b.y, u.x, u.y) < 500:
                                        self.known.add(id(b))
                    u.task = None
            elif u.kind == "T":
                lab = next((b for b in self.buildings if b.kind == "H" and b.complete), pod)
                if lab is not None:
                    u.move_to(lab.x + u.ox * 0.6, lab.y + u.oy * 0.6, d=10)
        self.move_army(t)

    def move_army(self, t):
        army = self.army()
        if not army:
            return
        if self.mode == "assault" and self.target is not None:
            tgt = self.sim.races[self.target]
            aim = min(tgt.buildings, key=lambda b: dist(b.x, b.y, self.gx, self.gy)) if tgt.buildings else None
            if aim is not None:
                if dist(self.gx, self.gy, aim.x, aim.y) > 90:
                    d = 42
                    L = dist(self.gx, self.gy, aim.x, aim.y)
                    self.gx += (aim.x - self.gx) / L * min(d, L - 80)
                    self.gy += (aim.y - self.gy) / L * min(d, L - 80)
            for u in army:
                u.move_to(*clamp_world(self.gx + u.ox * 1.3, self.gy + u.oy * 1.3))
        elif self.mode == "defend":
            foes = self.enemies_near(self.bx, self.by, 650)
            if foes:
                cx = sum(f.x for f in foes) / len(foes)
                cy = sum(f.y for f in foes) / len(foes)
            else:
                cx, cy = self.bx, self.by
            for u in army:
                u.move_to(*clamp_world(cx + u.ox, cy + u.oy), d=SPEED[u.kind] * 1.2)
        else:
            for u in army:
                u.move_to(*clamp_world(self.rx + u.ox * 1.2 + self.rng.uniform(-6, 6),
                                       self.ry + u.oy * 1.2 + self.rng.uniform(-6, 6)))

    # ---- player (no telemetry, simple scripted behaviour)
    def player_update(self, t):
        self.economy(t, quiet=True)
        if t - self.last_prod >= 22 and self.count("F") and self.bmu >= 60 and len(self.army()) < 24:
            if self.build_unit("A"):
                self.last_prod = t
        if self.mode == "home" and self.raids and t >= self.raids[0][0]:
            when, name = self.raids.pop(0)
            idx = RACE_NAMES.index(name)
            if len(self.army()) >= 5 and self.sim.races[idx].alive():
                self.mode, self.target = "assault", idx
                self.gx, self.gy = self.rx, self.ry
                self.raid_start = t
        elif self.mode == "assault":
            if len(self.army()) <= 2 or t - self.raid_start > 200 or not self.sim.races[self.target].alive():
                self.mode, self.target = "home", None

    # ---- economy shared by AI and player
    def economy(self, t, quiet=False):
        p = self.p
        mines_all = self.count("M", complete_only=False)
        building_mine = any(b.kind == "M" and not b.complete for b in self.buildings)
        taken = [(b.x, b.y) for o in self.sim.races for b in o.buildings if b.kind == "M"]
        if mines_all < p["MAX_MINES"] and not building_mine and self.bmu >= COST["M"]:
            free = [s for s in self.sites if s[2] and all(dist(s[0], s[1], x, y) > 30 for x, y in taken)]
            if free:
                s = free[0]
                b = self.queue("M", s[0], s[1])
                if b and not quiet:
                    self.sim.decide(self, "mine", "queued mine %d/%d at nearest surveyed site" % (mines_all + 1, p["MAX_MINES"]), b.x, b.y)
        carriers = sum(1 for u in self.units if u.kind == "R")
        want = max(1, self.count("M")) + (1 if self.tier == "HARD" else 0)
        if carriers < want and self.bmu >= COST["R"] + 20:
            if self.build_unit("R") and not quiet:
                self.sim.decide(self, "production", "built resource carrier %d/%d" % (carriers + 1, want))
        cons = sum(1 for u in self.units if u.kind == "C")
        if cons < p["MAX_CONSTRUCTORS"] and self.bmu >= 120 and self.state != "BOOTSTRAP":
            if self.build_unit("C") and not quiet:
                self.sim.decide(self, "production", "built constructor %d/%d" % (cons + 1, p["MAX_CONSTRUCTORS"]))
        if not any(u.kind == "L" for u in self.units) and self.bmu >= 100:
            if self.build_unit("L") and not quiet:
                self.sim.decide(self, "scout", "replaced lost geo locator")

    def construct(self, t):
        p = self.p
        if any(not b.complete for b in self.buildings if b.kind != "M"):
            return
        plan = []
        if self.count("F", False) < 1:
            plan.append(("F", "first factory"))
        if self.state in ("BUILD_UP", "DEFEND", "ASSAULT", "ORIGINAL"):
            if self.count("F", False) < p["MAX_FACTORIES"] and self.count("M") >= 2:
                plan.append(("F", "factory %d/%d for army production" % (self.count("F", False) + 1, p["MAX_FACTORIES"])))
            if self.count("S", False) < 1 and self.count("M") >= 2:
                plan.append(("S", "smelter to raise carrier yield"))
            if self.count("G", False) < 1 and t > 300:
                plan.append(("G", "garrison"))
            if self.tier == "HARD" and self.count("H", False) < 1 and t > 420:
                plan.append(("H", "hardware lab for upgrades"))
            if self.count("E", False) < (3 if self.tier == "HARD" else 2) and (self.kills + self.losses > 0 or t > 600):
                plan.append(("E", "missile emplacement %d facing the most recent attack" % (self.count("E", False) + 1)))
            if self.count("B", False) < 1 and t > 700:
                plan.append(("B", "beacon"))
        if self.state == "RECOVER" and self.count("F", False) < 1:
            plan = [("F", "rebuild factory")]
        for kind, why in plan:
            if self.bmu >= COST[kind] + 30:
                if kind == "E":
                    x, y = self.free_spot(120, 230)
                else:
                    x, y = self.free_spot()
                b = self.queue(kind, x, y)
                if b:
                    self.sim.decide(self, "construction", "queued %s" % why, b.x, b.y)
                break

    # ---- the original scripted AI: no state machine, no decisions, just ticks
    def scripted_update(self, t):
        p = self.p
        self.economy(t, quiet=True)
        self.construct(t)
        if self.count("F") and t - self.last_prod >= p["PROD_INTERVAL"] and self.bmu >= COST["A"]:
            if self.build_unit("A"):
                self.last_prod = t
                self.mil_built += 1
        if self.mode == "home" and len(self.army()) >= 10 and t - self.last_raid > 240:
            tgt = self.pick_target()
            if tgt is not None:
                self.mode, self.target = "assault", tgt
                self.gx, self.gy = self.rx, self.ry
                self.raid_start = self.last_raid = t
        elif self.mode == "assault" and (len(self.army()) <= 3 or t - self.raid_start > 200
                                         or not self.sim.races[self.target].alive()):
            self.mode, self.target = "home", None
        self.emit_tick(t, self.threat())

    # ---- AI brain update
    def ai_update(self, t):
        p = self.p
        threat = self.threat()
        army = self.army()
        n = len(army)
        old = self.state

        # defcon
        dc = "LOW" if threat == 0 else ("MEDIUM" if threat < p["DEFEND_THREAT"] else "HIGH")
        if dc != self.defcon:
            self.sim.decide(self, "defcon", "defcon %s -> %s: %d enemy units within 600" % (self.defcon, dc, threat))
            self.defcon = dc

        hold = self.state in ("BOOTSTRAP", "RECOVER")
        if hold != self.hold:
            self.sim.decide(self, "hold", "military hold %s (%s)" % ("on" if hold else "off", self.state.lower()))
            self.hold = hold

        self.economy(t)
        self.construct(t)

        # production
        if not hold and self.count("F") and t - self.last_prod >= p["PROD_INTERVAL"] / max(1, self.count("F")):
            kind = "D" if (self.tier == "HARD" and self.mil_built % 5 == 4) else "A"
            if self.bmu >= COST[kind] + (10 if self.state == "BUILD_UP" else 0):
                u = self.build_unit(kind)
                if u:
                    self.last_prod = t
                    self.mil_built += 1
                    if self.mode == "assault":
                        u.x, u.y = self.rx, self.ry
                    self.sim.decide(self, "production", "factory built %s (army %d/%d)" % (
                        "administrator" if kind == "D" else "aggressor", n + 1, p["ASSAULT_ARMY"]))
        if self.tier == "HARD" and self.count("H") and not any(u.kind == "T" for u in self.units) and self.bmu > 150:
            if self.build_unit("T"):
                self.sim.decide(self, "production", "technician for hardware lab")
        if self.state == "BUILD_UP" and t > 500 and not any(u.kind == "S" for u in self.units) and self.bmu > 200 and self.tier != "EASY":
            if self.bmu >= 60:
                self.bmu -= 60
                self.spawn("S")
                self.sim.decide(self, "scout", "spy locator sent to watch enemy bases")

        army = self.army()
        n = len(army)
        mines = self.count("M")
        carriers = sum(1 for u in self.units if u.kind == "R")
        cons_left = len(self.buildings)
        why = None
        new = self.state

        if self.state == "BOOTSTRAP":
            if mines >= p["BOOTSTRAP_MINES"] and carriers >= p["BOOTSTRAP_CARRIERS"]:
                new, why = "BUILD_UP", "%d mines >= %d and %d carriers >= %d" % (mines, p["BOOTSTRAP_MINES"], carriers, p["BOOTSTRAP_CARRIERS"])
            elif t - self.since >= p["BOOTSTRAP_TIMEOUT"]:
                new, why = "BUILD_UP", "BOOTSTRAP_TIMEOUT %d s elapsed (mines %d/%d)" % (p["BOOTSTRAP_TIMEOUT"], mines, p["BOOTSTRAP_MINES"])
        elif self.state == "BUILD_UP":
            if threat >= p["DEFEND_THREAT"]:
                new, why = "DEFEND", "threat %d >= DEFEND_THREAT %d near the pod" % (threat, p["DEFEND_THREAT"])
            elif n >= p["ASSAULT_ARMY"] and t - self.since >= p["REGROUP_TIME"]:
                tgt = self.pick_target()
                if tgt is not None:
                    o = self.sim.races[tgt]
                    new, why = "ASSAULT", "army %d >= ASSAULT_ARMY %d, target %s (%s, ~%d units seen)" % (
                        n, p["ASSAULT_ARMY"], o.name, p["TARGETING"], len(o.army()))
                    self.target = tgt
        elif self.state == "ASSAULT":
            tgt = self.sim.races[self.target]
            if threat >= p["DEFEND_THREAT"]:
                new, why = "DEFEND", "threat %d >= %d at home while assaulting %s" % (threat, p["DEFEND_THREAT"], tgt.name)
            elif n <= p["RETREAT_ARMY"]:
                if self.bmu < p["RECOVER_BMU"]:
                    new, why = "RECOVER", "assault group down to %d <= %d and bmu %d < %d" % (n, p["RETREAT_ARMY"], self.bmu, p["RECOVER_BMU"])
                else:
                    new, why = "BUILD_UP", "wave spent: %d units <= RETREAT_ARMY %d" % (n, p["RETREAT_ARMY"])
            elif not tgt.alive():
                new, why = "BUILD_UP", "target %s destroyed" % tgt.name
            elif t - self.since >= p["ASSAULT_TIMEOUT"]:
                new, why = "BUILD_UP", "ASSAULT_TIMEOUT %d s elapsed, %d units left" % (p["ASSAULT_TIMEOUT"], n)
        elif self.state == "DEFEND":
            if threat == 0:
                if self.clear_since is None:
                    self.clear_since = t
            else:
                self.clear_since = None
            if cons_left <= p["CRIPPLED_CONSTRUCTIONS"] or mines == 0:
                new, why = "RECOVER", "base crippled: %d constructions, %d mines left" % (cons_left, mines)
            elif self.clear_since is not None and t - self.clear_since >= p["CLEAR_TIME"]:
                new, why = "BUILD_UP", "threat 0 for %d s >= CLEAR_TIME %d" % (t - self.clear_since, p["CLEAR_TIME"])
        elif self.state == "RECOVER":
            if self.bmu >= p["RECOVER_BMU"] and mines >= p["RECOVER_MINES"]:
                new, why = "BUILD_UP", "bmu %d >= %d and %d mines >= %d" % (self.bmu, p["RECOVER_BMU"], mines, p["RECOVER_MINES"])

        if new != old:
            self.sim.emit({"type": "transition", "t": t, "race": self.name, "from": old, "to": new, "why": why})
            self.state, self.since = new, t
            self.enter(t, old)
        elif self.state == "ASSAULT" and t - self.assault_report >= 30:
            tgt = self.sim.races[self.target]
            d = dist(self.gx, self.gy, tgt.bx, tgt.by)
            self.assault_report = t
            if d > 250:
                self.sim.decide(self, "assault", "group of %d marching on %s, %d away" % (n, tgt.name, d), self.gx, self.gy)
            else:
                self.sim.decide(self, "assault", "engaging %s base with %d units" % (tgt.name, n), self.gx, self.gy)
        elif self.state == "DEFEND" and threat and self.rng.random() < 0.3:
            foes = self.enemies_near(self.bx, self.by, 650)
            cx = sum(f.x for f in foes) / len(foes)
            cy = sum(f.y for f in foes) / len(foes)
            self.sim.decide(self, "defend", "intercepting %d enemies with %d units" % (len(foes), n), cx, cy)

        self.emit_tick(t, threat)

    def pick_target(self):
        cands = [o for o in self.sim.races if o is not self and o.alive()]
        if not cands:
            return None
        if self.p["TARGETING"] == "weakest":
            o = min(cands, key=lambda o: (len(o.army()), dist(o.bx, o.by, self.bx, self.by)))
        else:
            o = min(cands, key=lambda o: dist(o.bx, o.by, self.bx, self.by) + 60 * len(o.army()))
        return o.idx

    def enter(self, t, old):
        p = self.p
        if self.state == "ASSAULT":
            tgt = self.sim.races[self.target]
            self.gate = "committed"
            self.sim.decide(self, "gate", "attack gate open: army %d >= %d" % (len(self.army()), p["ASSAULT_ARMY"]))
            self.mode = "assault"
            self.gx, self.gy = self.rx, self.ry
            self.assault_report = t
            self.sim.decide(self, "assault", "assault %s base with %d units" % (tgt.name, len(self.army())), tgt.bx, tgt.by)
        else:
            if old == "ASSAULT":
                self.sim.decide(self, "gate", "attack gate closed")
            self.gate = "closed"
            self.target = None if self.state != "ASSAULT" else self.target
        if self.state == "DEFEND":
            self.mode = "defend"
            self.clear_since = None
            self.sim.decide(self, "defend", "recalling %d units to defend the pod" % len(self.army()), self.bx, self.by)
        elif self.state in ("BUILD_UP", "BOOTSTRAP"):
            self.mode = "home"
        elif self.state == "RECOVER":
            self.mode = "home"
            self.sim.decide(self, "recover", "economy first: hold military, rebuild mines and carriers", self.bx, self.by)

    def emit_tick(self, t, threat):
        p = self.p
        army = len(self.army())
        mines = self.count("M")
        carriers = sum(1 for u in self.units if u.kind == "R")
        tgt = self.sim.races[self.target].name if self.target is not None else "none"
        st = self.state
        if st == "BOOTSTRAP":
            goal = "mines %d/%d, carriers %d/%d before building up" % (mines, p["BOOTSTRAP_MINES"], carriers, p["BOOTSTRAP_CARRIERS"])
        elif st == "BUILD_UP":
            goal = "army %d/%d before assault" % (army, p["ASSAULT_ARMY"])
        elif st == "ASSAULT":
            o = self.sim.races[self.target]
            d = dist(self.gx, self.gy, o.bx, o.by)
            goal = ("march %d units on %s base (%d away)" % (army, o.name, d)) if d > 250 else (
                "destroy %s base, %d units left" % (o.name, army))
        elif st == "DEFEND":
            goal = "clear %d enemy units from the base" % threat if threat else "hold position until all clear"
        elif st == "ORIGINAL":
            goal = "The original game's AI"
        else:
            goal = "bmu %d/%d and mines %d/%d to rebuild" % (self.bmu, p["RECOVER_BMU"], mines, p["RECOVER_MINES"])
        s = {
            "bmu": int(self.bmu), "income": self.income(t), "mines": mines, "carriers": carriers,
            "surveyed": sum(1 for x in self.sites if x[2]), "known": len(self.known),
            "army": army, "armyTarget": p["ASSAULT_ARMY"], "enemyArmy": self.enemy_army_seen(),
            "threat": threat, "constructors": sum(1 for u in self.units if u.kind == "C"),
            "factories": self.count("F"), "constructions": len(self.buildings),
            "score": int(self.earned / 4 + self.kills * 15 + self.mil_built * 5 + len(self.buildings) * 10),
            "milBuilt": self.mil_built, "kills": self.kills, "losses": self.losses,
        }
        if not self.sim.v1:
            home = sum(1 for u in self.army() if dist(u.x, u.y, self.bx, self.by) <= p["HOME_RADIUS"])
            ready = home if st in ("BUILD_UP", "BOOTSTRAP", "RECOVER", "ORIGINAL") else 0
            s.update({"armyHome": home, "armyOut": army - home, "ready": ready,
                      "readySquads": ready // p["SQUAD_SIZE"], "waveTarget": p["ASSAULT_ARMY"]})
        f = {"militaryHold": bool(self.hold), "attackGate": self.gate, "defcon": self.defcon, "target": tgt}
        self.sim.emit({"type": "tick", "t": t, "race": self.name, "state": st, "since": self.since,
                       "goal": goal, "s": s, "f": f})


class Sim:
    def __init__(self, seed, minutes, noise, tiers=("HARD", "MEDIUM", "EASY"), v1=False):
        self.rng = random.Random(seed)
        self.minutes = minutes
        self.noise = noise
        self.v1 = v1
        self.next_id = 0
        self.lines = []
        self.pending = []
        self.now = 0.0
        bases = [(320, 300), (2080, 320), (2060, 1480), (340, 1500)]
        controllers = [("PLAYER", None)] + [("AI", t) for t in tiers]
        self.races = [Race(self, i, RACE_NAMES[i], c, tier, bases[i]) for i, (c, tier) in enumerate(controllers)]
        self.races[0].raids = [(430, "GREEN"), (930, "YELLOW"), (1240, "BLUE")]

    def emit(self, obj):
        self.lines.append(obj)

    def new_id(self):
        self.next_id += 1
        return self.next_id

    def decide(self, race, kind, text, x=None, y=None, soon=False):
        if race.controller != "AI" or race.scripted:
            return
        d = {"type": "decision", "t": self.now, "race": race.name, "kind": kind, "text": text}
        if x is not None:
            d["x"], d["y"] = int(round(x)), int(round(y))
        if soon:  # event noticed during movement; reported at the race's next brain update
            race_pending = self.pending
            race_pending.append((race.name, d))
        else:
            self.emit(d)

    def combat(self):
        rng = self.rng
        dead = set()
        mil = [(r, u) for r in self.races for u in r.units if u.kind in MILITARY]
        rng.shuffle(mil)
        for r, u in mil:
            if id(u) in dead:
                continue
            foes = [(o, v) for o in self.races if o is not r for v in o.units
                    if id(v) not in dead and dist(u.x, u.y, v.x, v.y) < 170]
            foes_mil = [fv for fv in foes if fv[1].kind in MILITARY]
            pool = foes_mil or foes
            if pool:
                if rng.random() < (0.13 if u.kind == "A" else 0.09):
                    o, v = rng.choice(pool)
                    dead.add(id(v))
                    r.kills += 1
                    o.losses += 1
            elif r.mode == "assault":
                bl = [(o, b) for o in self.races if o is not r for b in o.buildings if dist(u.x, u.y, b.x, b.y) < 130]
                if bl and rng.random() < 0.07:
                    o, b = rng.choice(bl)
                    if b.kind != "P" or rng.random() < 0.03:
                        o.buildings.remove(b)
                        r.kills += 1
        for r in self.races:
            for b in r.buildings:
                if b.kind == "E" and b.complete:
                    foes = [(o, v) for o in self.races if o is not r for v in o.units
                            if v.kind in MILITARY and id(v) not in dead and dist(b.x, b.y, v.x, v.y) < 260]
                    if foes and rng.random() < 0.3:
                        o, v = rng.choice(foes)
                        dead.add(id(v))
                        r.kills += 1
                        o.losses += 1
        for r in self.races:
            r.units = [u for u in r.units if id(u) not in dead]

    def snapshot(self, t):
        u, b = [], []
        for r in self.races:
            for x in r.units:
                u.append([r.idx, x.kind, int(round(x.x)), int(round(x.y))] + ([] if self.v1 else [x.id]))
            for x in r.buildings:
                b.append([r.idx, x.kind, int(round(x.x)), int(round(x.y)), 1 if x.complete else 0] + ([] if self.v1 else [x.id]))
        self.emit({"type": "snapshot", "t": t, "u": u, "b": b})

    def run(self):
        races = [{"race": r.name, "controller": r.controller} if r.controller == "PLAYER" else
                 {"race": r.name, "controller": "AI", "tier": r.tier,
                  "script": "data/mdesert%s.spl" % r.name[0]} for r in self.races]
        tiers = [r.tier for r in self.races if r.tier]
        params = {t: dict(v) for t, v in PARAMS.items() if t != "ORIGINAL" or "ORIGINAL" in tiers}
        fsm = FSM
        if "ORIGINAL" in tiers:
            fsm = {"states": FSM["states"] + [ORIGINAL_STATE], "transitions": FSM["transitions"]}
        if self.v1:
            for v in params.values():
                for k in V1_ONLY_PARAMS:
                    v.pop(k, None)
        else:
            for r, d in zip(self.races, races):
                d["pod"] = [int(r.bx), int(r.by)]
        meta = {"type": "meta", "version": 1, "scenario": "m_desert_4p", "planet": "desert",
                "world": WORLD, "races": races, "fsm": fsm, "params": params}
        self.emit(meta)
        end = self.minutes * 60.0
        offsets = {1: 0.5, 2: 1.75, 3: 3.0}
        T = 0.0
        while T < end:
            self.now = T
            for r in self.races:
                r.move(T)
            self.combat()
            self.snapshot(T)
            self.races[0].player_update(T)
            for i in (1, 2, 3):
                r = self.races[i]
                self.now = T + offsets[i]
                mine = [d for (n, d) in self.pending if n == r.name]
                self.pending = [(n, d) for (n, d) in self.pending if n != r.name]
                for d in mine:
                    d["t"] = self.now
                    self.emit(d)
                if r.alive():
                    if r.scripted:
                        r.scripted_update(self.now)
                    else:
                        r.ai_update(self.now)
            T += STEP
        self.emit({"type": "end", "t": end, "reason": "run_time"})
        return self.lines


def serialise(lines, noise, rng):
    out = []
    for i, obj in enumerate(lines):
        if noise and obj["type"] == "tick" and i % 7 == 0:
            obj = dict(obj, extra={"future": "field"})
        out.append(json.dumps(obj, separators=(",", ":")) + "\n")
        if noise and i % 97 == 50:
            out.append(json.dumps({"type": "debug", "t": obj.get("t", 0), "msg": "unknown line type"}) + "\n")
        if noise and i % 487 == 300:
            out.append('{"type":"tick","t":%s, this is not json\n' % obj.get("t", 0))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="ai-sample.jsonl", help="output file (default ./ai-sample.jsonl), '-' for stdout")
    ap.add_argument("--live", action="store_true", help="append lines in real time, flushing each line")
    ap.add_argument("--speed", type=float, default=10.0, help="with --live: game seconds per real second (default 10)")
    ap.add_argument("--seed", type=int, default=1998)
    ap.add_argument("--minutes", type=float, default=25.0, help="match length in game minutes (default 25)")
    ap.add_argument("--noise", action="store_true", help="also write unknown line types/fields and malformed lines")
    ap.add_argument("--tiers", default="HARD,MEDIUM,EASY",
                    help="tiers of BLUE,GREEN,YELLOW (EASY, MEDIUM, HARD, ORIGINAL); default HARD,MEDIUM,EASY")
    ap.add_argument("--v1", action="store_true", help="first-version format: no pods, snapshot ids, wave sensors or HOME_RADIUS")
    a = ap.parse_args()
    tiers = [t.strip().upper() for t in a.tiers.split(",")]
    if len(tiers) != 3 or any(t not in PARAMS for t in tiers):
        ap.error("--tiers needs three of EASY, MEDIUM, HARD, ORIGINAL")

    sim = Sim(a.seed, a.minutes, a.noise, tiers, a.v1)
    lines = serialise(sim.run(), a.noise, sim.rng)
    f = sys.stdout if a.out == "-" else open(a.out, "w", encoding="utf-8")
    try:
        if not a.live:
            f.writelines(lines)
        else:
            start = time.monotonic()
            for ln in lines:
                try:
                    gt = json.loads(ln).get("t", 0.0)
                except ValueError:
                    gt = None
                if gt is not None:
                    delay = start + gt / a.speed - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                f.write(ln)
                f.flush()
    except KeyboardInterrupt:
        pass
    finally:
        if f is not sys.stdout:
            f.close()
    if a.out != "-":
        print("wrote %d lines to %s" % (len(lines), a.out), file=sys.stderr)


if __name__ == "__main__":
    main()
