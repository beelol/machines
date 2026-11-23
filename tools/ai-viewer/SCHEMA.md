# AI telemetry log format (version 1)

The game writes this log when dev mode is on. The viewer in this folder reads it, either
after the match (replay) or while the match is running (live, by polling the file).

- One JSON object per line (JSON Lines), UTF-8, `\n` terminated. The writer flushes after
  every line, so a reader may see the file grow but never sees half a line it should parse:
  ignore a trailing line with no `\n` until it completes.
- `t` is game time in seconds (float) since the match started. Lines are in non-decreasing `t`.
  For lines with equal `t`, file order is authoritative (e.g. a `transition` written after a
  `tick` with the same `t` is the newer state).
- `race` is one of `RED`, `BLUE`, `GREEN`, `YELLOW`.
- Unknown line types and unknown fields must be ignored by readers (the format will grow).
- Fields marked *optional* below may be absent; readers must work without them.
- An AI that stops writing `tick` lines while the log goes on is treated as eliminated from its
  last tick. (Viewer rule of thumb: no tick for more than max(30 s, 4 tick intervals) before the
  log's last line.)

## Line types

### `meta` — the first line (of each match)
A further `meta` line later in the same file means a new match started in that file (its `t`
starts again from 0). Everything after it belongs to the new match; readers show the newest.

```json
{"type":"meta","version":1,"scenario":"m_desert","planet":"desert",
 "world":{"minX":0,"minY":0,"maxX":2000,"maxY":2000},
 "races":[
   {"race":"RED","controller":"PLAYER"},
   {"race":"BLUE","controller":"AI","tier":"HARD","script":"data/mdesertB.spl","pod":[1335,288]}
 ],
 "fsm":{
   "states":[
     {"id":"BOOTSTRAP","label":"Bootstrap","goal":"Get income running"},
     {"id":"BUILD_UP","label":"Build up","goal":"Build the base and an army"},
     {"id":"ORIGINAL","label":"Original AI","goal":"The original game's AI: no state machine"}
   ],
   "transitions":[
     {"from":"BOOTSTRAP","to":"BUILD_UP","label":"income up",
      "when":"mines >= BOOTSTRAP_MINES and carriers >= BOOTSTRAP_CARRIERS, or BOOTSTRAP_TIMEOUT elapsed"}
   ]
 },
 "params":{"HARD":{"ASSAULT_ARMY":12,"HOME_RADIUS":400},"MEDIUM":{"ASSAULT_ARMY":8,"HOME_RADIUS":400}}
}
```
- `races[]` lists every race in the game, in a fixed order. Other lines refer to a race by
  name, except `snapshot`, which uses the index into this array.
- `controller` is `PLAYER` or `AI`. `tier` (`EASY`, `MEDIUM`, `HARD`, `ORIGINAL`) and `script`
  are present for AI races.
- `pod` (*optional*, any race): `[x, y]` world position of that race's base (pod) at match start.
  Without it readers may use the race's `P` construction in the first snapshot.
- `fsm` is the complete state machine every tiered AI runs: the viewer draws the diagram from
  it, so it must not hard-code states or transitions. Several transitions may share the same
  `from` and `to` (different rules); readers keep the table order.
- *Optional* state `{"id":"ORIGINAL",...}` with no transitions: AIs with tier `ORIGINAL` run the
  original scripted AI, not the state machine. Their ticks have `"state":"ORIGINAL"`, and they
  write no `transition` or `decision` lines.
- `params` holds each tier's tunable values as loaded from the chart (any keys, numbers or strings).
  `HOME_RADIUS` (*optional*, number): radius around the pod that counts as "home" for that tier
  (the `armyHome` / `armyOut` sensors below); the viewer draws it on the map.

### `tick` — one per AI per brain update
```json
{"type":"tick","t":123.5,"race":"BLUE","state":"BUILD_UP","since":80.0,
 "goal":"army 6/8 before assault",
 "s":{"bmu":320,"income":12.5,"mines":3,"carriers":4,"surveyed":5,"known":57,
      "army":6,"armyTarget":8,"enemyArmy":4,"threat":0,
      "constructors":3,"factories":2,"constructions":9,
      "score":210,"milBuilt":5,"kills":0,"losses":0},
 "f":{"militaryHold":false,"attackGate":"closed","defcon":"LOW"}}
```
- `state` is the current state id; `since` is the game time at which it was entered.
- `goal` is one short human sentence: what the AI is trying to achieve right now.
- `s` (sensors) is a flat object of numbers the AI's decisions are based on. Keys may be added.
  *Optional* wave sensors (a wave is a group of squads released together to attack):
  `armyHome` / `armyOut` military machines within / outside `HOME_RADIUS` of the pod;
  `ready` machines ready to join the next wave and `readySquads` the squads they form;
  `waveTarget` machines needed before the next wave is released.
- `f` (flags) is a flat object of booleans/strings describing what the state currently allows.

### `transition` — a state change, with the reason
```json
{"type":"transition","t":95.0,"race":"BLUE","from":"BOOTSTRAP","to":"BUILD_UP",
 "why":"3 mines >= 3 and 4 carriers >= 2"}
```

### `decision` — something the AI chose to do, with the reason
```json
{"type":"decision","t":101.0,"race":"BLUE","kind":"mine",
 "text":"queued priority mine 2/3 at nearest surveyed site","x":1210,"y":530}
```
- `kind` is a short category: `mine`, `construction`, `hold`, `gate`, `assault`, `defend`,
  `defcon`, `scout`, `production`, `recover`. Readers must accept kinds they do not know.
- `x`,`y` (world coordinates) are optional and mark where on the map the decision applies.

### `snapshot` — where everything is, for the map replay
```json
{"type":"snapshot","t":120.0,
 "u":[[1,"A",1287,251,41],[1,"C",1296,296,12]],
 "b":[[1,"P",1335,288,1,3],[1,"F",1296,214,1,9],[1,"M",1210,530,0,57]]}
```
- `u` (machines): `[raceIndex, kind, x, y, id]`. Kinds: `A` aggressor, `D` administrator,
  `C` constructor, `R` resource carrier, `L` geo locator, `S` spy locator, `T` technician, `P` APC.
- `b` (constructions): `[raceIndex, kind, x, y, complete, id]`. Kinds: `P` pod, `F` factory, `M` mine,
  `S` smelter, `H` hardware lab, `E` missile emplacement, `G` garrison, `B` beacon.
  `complete` is 1 when built, 0 while under construction.
- `id` (*optional*, the 5th element of `u`, 6th of `b`): a stable integer for that machine or
  construction across snapshots, unique within one snapshot's `u` (and within its `b`). With ids,
  readers can interpolate movement between snapshots and draw trails.
- Coordinates are world units rounded to integers; `meta.world` gives the bounds. Which way
  world +y is drawn on screen is the reader's choice (the viewer has a flip button).
- Written every few game seconds (default 5).

### `end` — last line of a finished match
```json
{"type":"end","t":1500.0,"reason":"run_time"}
```
A live log has no `end` line yet.
