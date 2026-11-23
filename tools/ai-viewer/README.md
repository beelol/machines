# AI telemetry viewer

A browser viewer for the skirmish AI's dev-mode telemetry log (JSON Lines, format in
[SCHEMA.md](SCHEMA.md)). It shows each AI's state-machine state and why it changed, its
goal, sensors, flags and decisions, a 2D map of every unit and construction, and a
timeline of states and sensor charts. No dependencies: Python 3 and any modern browser,
works offline.

## Replay a finished log
```sh
python3 serve.py --log path/to/match.jsonl      # then open http://127.0.0.1:8765/
```
Or open `index.html` straight from disk and drop a `.jsonl` file on it (or use **Open file**).
Live following is not available from `file://`; the page says so.

## Follow a live match
```sh
python3 serve.py                 # serves the newest *.jsonl under ../../.run/ai-logs
python3 serve.py --log X.jsonl   # or one fixed file, which may not exist yet
```
The page polls `/log` about once a second with an HTTP `Range` request, so it only fetches
what was appended. **Follow live** keeps the clock at the newest data; scrubbing or pressing
play turns it off. Status shows *waiting* (no file yet), *live*, *ended* (an `end` line
arrived) or *offline* (server gone, retrying). If the file is truncated and rewritten (a new
match) or a newer log appears in the default mode, the page reloads from the start. The
top-right menu lists the logs in `--dir` (`--dir DIR` to change it).

## Controls
- Space play/pause, Left/Right step one AI tick, Home/End; speeds 1x to 16x.
- Timeline: click or drag to set the time. Bands are each AI's state over time (white ticks
  are transitions, small white triangles are `assault` decisions: hover one for its text, a red
  line means the AI stopped ticking and is treated as eliminated); the three charts plot a
  selectable sensor, one line per AI.
- Map: wheel to zoom, drag to pan, double-click or **Reset view**. World **+y points up** by
  default (the **+y up** button flips it); +x is right. Squares are constructions (hollow =
  under construction), triangles military machines, dots other machines; letters show when
  zoomed in. Rings mark decisions that carry `x`,`y`, for 8 game seconds. A big ring with the
  race name marks each start pod (`meta.races[].pod`, else the first snapshot's pod); a faint
  dashed circle is the tier's `HOME_RADIUS`. When snapshots carry ids, machines move smoothly
  between snapshots and **Trails** shows the last 60 game seconds of every A/D machine.
- State diagram (from `meta.fsm`, fixed layout for the standard five states): arrows carry no
  labels except the last transition (highlighted, its `why` underneath) and the arrow under the
  pointer or pinned by a click. Rules with the same from/to share one arrow. Hover a state for
  its goal. An `ORIGINAL`-tier AI shows a "scripted AI" note instead.
- Under the diagram, **Leaves <state> when** lists the transitions out of the current state with
  their `label` and `when`, in table order: why the AI is staying where it is. Hover a row to
  light its arrow.
- Wave strip (when the wave sensors exist): `ready` against `waveTarget` as a bar, and machines
  at home / out. Sensors are ordered most-useful first.
- **Summary** (top bar): one row per AI at the current time: tier, state, score, milBuilt,
  kills, losses, army, mines, first military unit, first assault, assaults so far.
- **Tuning** (top bar): `meta.params` as a table, one row per key and one column per tier
  (tiers in this match in bold, with their races). Cells that stand out from the other tiers are
  highlighted; filter by key, or show only the keys that differ. Esc closes the drawers.
- Clicking a decision with a position centres the map on it.
- A log file that gains a second `meta` line (new match) switches to that match.

## Tools
| File | Purpose |
| --- | --- |
| `sample-log.py` | Synthetic 25-minute, 4-race match with all optional fields (pods, ids, wave sensors, `HOME_RADIUS`). `--out F`, `--seed N`, `--minutes M`, `--live --speed N` (append in real time, N game s per real s), `--noise` (adds malformed and unknown lines), `--tiers ORIGINAL,HARD,EASY` (tiers of BLUE, GREEN, YELLOW), `--v1` (first-version format without the optional fields). |
| `check-log.py F` | Validates a log against SCHEMA.md and prints a summary per match; exit 1 on violations. Use it on real engine logs. |
| `test-model.js` | `node test-model.js [F] [--big BIG.jsonl]`: unit tests for the page's `LogModel` (on F, plus generated samples). If F is in an eval match folder, the summary stats are also checked against `../summary.json`. |
| `test-ui.js` | `node test-ui.js [F ...] [--live [--port 8851]]`: runs the page's UI script against a stub DOM (no browser): replays each log, scrubs, hovers, opens the drawers, plays with trails; `--live` follows `sample-log.py --live` through `serve.py`. Fails on any exception. |

Try it end to end:
```sh
python3 serve.py --log /tmp/live.jsonl &
python3 sample-log.py --live --speed 20 --out /tmp/live.jsonl
```

## Notes
- The parsing and indexing code is the `<script id="logmodel">` block of `index.html`
  (no DOM); the rest of the page only queries it. Lines are parsed once; snapshots are kept
  as raw text and re-parsed on demand (64 most recent kept), so a 61 MB log indexes in about 0.25 s in Node (browser: expect around a second).
- Malformed lines are skipped and counted (top bar); unknown line types and fields are ignored.
