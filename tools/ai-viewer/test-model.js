#!/usr/bin/env node
// Unit tests for the DOM-free LogModel embedded in index.html.
//
//   node test-model.js [LOG.jsonl] [--big BIG.jsonl]
//
// The generic tests run on LOG (a real engine log, or by default a sample-log.py log made in a
// temp dir); tests that need known content always use generated sample logs too.
// If LOG sits in a match folder of an eval run (../summary.json next to it), the match-summary
// numbers are also checked against that summary.json.
// --big times indexing and random-time lookups of a large log (e.g. 60 MB) the way the page does it.
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const vm = require('vm');
const assert = require('assert');
const { execFileSync } = require('child_process');

const HERE = __dirname;

function loadModel() {
  const html = fs.readFileSync(path.join(HERE, 'index.html'), 'utf8');
  const m = /<script id="logmodel">([\s\S]*?)<\/script>/.exec(html);
  if (!m) throw new Error('no <script id="logmodel"> block in index.html');
  // Same realm as the tests (so deepStrictEqual sees ordinary Arrays/Objects).
  const mod = { exports: {} };
  vm.runInThisContext('(function (module) {' + m[1] + '\n})', { filename: 'index.html#logmodel' })(mod);
  return mod.exports;
}
const LogModel = loadModel();

// ------------------------------------------------------------------ inputs
const args = process.argv.slice(2);
let bigPath = null;
const bi = args.indexOf('--big');
if (bi >= 0) { bigPath = args[bi + 1]; args.splice(bi, 2); }
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-viewer-test-'));
function gen(name, extra) {
  const out = path.join(tmp, name);
  execFileSync('python3', [path.join(HERE, 'sample-log.py'), '--out', out].concat(extra || []), { stdio: 'ignore' });
  return out;
}
const samplePath = gen('sample.jsonl');
const logPath = args[0] || samplePath;
const text = fs.readFileSync(logPath, 'utf8');
const sampleText = fs.readFileSync(samplePath, 'utf8');
function modelOf(t) { const m = new LogModel(); m.append(t); m.finish(); return m; }
const sampleModel = modelOf(sampleText);
const rawLines = text.split('\n').filter((l) => l.length);
const objs = rawLines.map((l) => JSON.parse(l));

let passed = 0;
function test(name, fn) {
  try { fn(); passed++; console.log('ok   ' + name); }
  catch (e) { console.log('FAIL ' + name + '\n     ' + (e && e.message)); process.exitCode = 1; }
}

// Naive reference implementations (linear scans over the raw lines).
function naiveState(race, t) {
  // the newest tick or transition in file order at or before t (equal t: file order decides)
  let tick = null, tr = null, ti = -1, ri = -1;
  objs.forEach((o, i) => {
    if (o.t > t || o.race !== race) return;
    if (o.type === 'tick') { tick = o; ti = i; }
    if (o.type === 'transition') { tr = o; ri = i; }
  });
  if (tr && (!tick || ri > ti)) return { state: tr.to, since: tr.t };
  return tick ? { state: tick.state, since: tick.since } : null;
}
function naiveSnapshot(t) {
  let s = null;
  for (const o of objs) { if (o.t > t) break; if (o.type === 'snapshot') s = o; }
  return s;
}
function signature(m) {
  return JSON.stringify({
    lines: m.lines, malformed: m.malformed, unknown: m.unknown,
    ticks: m.ticks, transitions: m.transitions, decisions: m.decisions, segments: m.segments,
    snaps: m.snapshots.map((s) => [s.t, s.raw]), tickTimes: m.tickTimes, end: m.end,
    keys: m.sensorKeys, races: m.races, range: m.timeRange(), fsm: m.fsm().sig, world: m.world(),
  });
}

const whole = new LogModel();
whole.append(text);
whole.finish();
const meta = objs[0];
const aiRaces = meta.races.filter((r) => r.controller === 'AI').map((r) => r.race);

// ------------------------------------------------------------------ tests
test('indexes every line by type', () => {
  const count = (type) => objs.filter((o) => o.type === type).length;
  assert.strictEqual(whole.lines, objs.length);
  assert.strictEqual(whole.malformed, 0);
  assert.strictEqual(whole.snapshots.length, count('snapshot'));
  const sum = (o) => Object.values(o).reduce((a, x) => a + x.length, 0);
  assert.strictEqual(sum(whole.ticks), count('tick'));
  assert.strictEqual(sum(whole.transitions), count('transition'));
  assert.strictEqual(sum(whole.decisions), count('decision'));
  if (count('end')) assert.ok(whole.end && typeof whole.end.reason === 'string');
});

test('races, AI races and fsm come from meta', () => {
  assert.deepStrictEqual(whole.races.map((r) => r.race), meta.races.map((r) => r.race));
  assert.deepStrictEqual(whole.aiRaces(), aiRaces);
  const f = whole.fsm();
  assert.deepStrictEqual(f.states.map((s) => s.id), meta.fsm.states.map((s) => s.id));
  assert.strictEqual(f.transitions.length, meta.fsm.transitions.length);
  assert.ok(f.states.every((s) => !s.extra));
  assert.deepStrictEqual(whole.world(), Object.assign({}, meta.world, { fromMeta: true }));
});

test('state at time matches the log, per AI, at many times', () => {
  const r = whole.timeRange();
  let checked = 0;
  for (const race of aiRaces) {
    for (let t = r.t0 - 1; t <= r.t1 + 1; t += 7.3) {
      const got = whole.stateAt(race, t), want = naiveState(race, t);
      if (!want) { assert.strictEqual(got, null, race + ' @' + t); continue; }
      assert.strictEqual(got.state, want.state, race + ' @' + t);
      assert.strictEqual(got.since, want.since, race + ' since @' + t);
      checked++;
    }
  }
  assert.ok(checked > 300, 'checked ' + checked);
});

test('state just before / at each transition is from / to', () => {
  const trs = objs.filter((o) => o.type === 'transition');
  if (logPath === samplePath) assert.ok(trs.length >= 5, 'sample has transitions');
  for (const tr of trs) {
    assert.strictEqual(whole.stateAt(tr.race, tr.t - 1e-3).state, tr.from, tr.race + ' before ' + tr.t);
    assert.strictEqual(whole.stateAt(tr.race, tr.t).state, tr.to, tr.race + ' at ' + tr.t);
    assert.strictEqual(whole.stateAt(tr.race, tr.t).since, tr.t);
    assert.deepStrictEqual(whole.transitionAt(tr.race, tr.t + 0.01), tr);
  }
});

test('state bands cover each transition', () => {
  for (const race of aiRaces) {
    const segs = whole.segments[race];
    const trs = whole.transitions[race] || [];
    assert.strictEqual(segs.length, trs.length + 1, race + ' segments');
    trs.forEach((tr, i) => { assert.strictEqual(segs[i + 1].t0, tr.t); assert.strictEqual(segs[i + 1].state, tr.to); });
    for (let i = 1; i < segs.length; i++) assert.strictEqual(segs[i - 1].t1, segs[i].t0);
  }
});

test('snapshot lookup returns the latest at-or-before', () => {
  const snaps = objs.filter((o) => o.type === 'snapshot');
  const first = snaps[0].t;
  assert.strictEqual(whole.snapshotAt(first - 0.001), null);
  // (a fixed-step run, MACH_SIM_STEP, can open its log a few game seconds in: skip times before the first)
  for (const t of [first, first + 0.001, 4.99, 5, 5.01, 123.4, 600, 899.999, snaps[snaps.length - 1].t, 1e9].filter((x) => x >= first)) {
    const want = naiveSnapshot(t), got = whole.snapshotAt(t);
    assert.strictEqual(got.t, want.t, 'at ' + t);
    assert.deepStrictEqual(got.u, want.u);
    assert.deepStrictEqual(got.b, want.b);
  }
  // exercise the lazy-parse path beyond the cache
  for (let i = 0; i < snaps.length; i += 3) assert.strictEqual(whole.snapshotAt(snaps[i].t + 0.5).t, snaps[i].t);
  assert.ok(whole._cache.size <= 64, "snapshot cache bounded");
});

test('decision counts and located decisions', () => {
  for (const race of aiRaces) {
    const ds = objs.filter((o) => o.type === 'decision' && o.race === race);
    for (const t of [0, 100, 600.5, 1200, 1e9]) assert.strictEqual(whole.decisionCountAt(race, t), ds.filter((d) => d.t <= t).length);
  }
  for (const [a, b] of [[300, 340], [0, 1e9]]) {
    const xy = whole.decisionsXYIn(a, b);
    assert.deepStrictEqual(xy, objs.filter((o) => o.type === 'decision' && 'x' in o && o.t >= a && o.t <= b));
  }
});

test('tick stepping walks distinct tick times', () => {
  const times = [...new Set(objs.filter((o) => o.type === 'tick').map((o) => o.t))].sort((a, b) => a - b);
  assert.deepStrictEqual(whole.tickTimes, times);
  assert.strictEqual(whole.nextTickTime(times[3]), times[4]);
  assert.strictEqual(whole.prevTickTime(times[3]), times[2]);
  assert.strictEqual(whole.prevTickTime(times[0]), null);
  assert.strictEqual(whole.nextTickTime(times[times.length - 1]), null);
});

test('random-sized string chunks give the same model as the whole file', () => {
  for (let seed = 1; seed <= 5; seed++) {
    let s = seed * 7919;
    const rnd = () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
    const m = new LogModel();
    for (let i = 0; i < text.length;) {
      const n = 1 + Math.floor(rnd() * (rnd() < 0.2 ? 20 : 6000));
      m.append(text.slice(i, i + n)); i += n;
    }
    m.finish();
    assert.strictEqual(signature(m), signature(whole), 'seed ' + seed);
  }
});

test('random-sized byte chunks, cut on line ends like the page does', () => {
  const bytes = Buffer.from(text, 'utf8');
  const m = new LogModel();
  let pending = Buffer.alloc(0), consumed = 0, s = 42;
  const rnd = () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
  for (let i = 0; i < bytes.length;) {
    const n = 1 + Math.floor(rnd() * 9000);
    pending = Buffer.concat([pending, bytes.subarray(i, i + n)]); i += n;
    const k = pending.lastIndexOf(10);
    if (k >= 0) { m.append(pending.subarray(0, k + 1).toString('utf8')); consumed += k + 1; pending = pending.subarray(k + 1); }
  }
  assert.strictEqual(consumed, bytes.length);
  assert.strictEqual(signature(m), signature(whole));
});

test('partial last line waits for its newline; finish() takes it', () => {
  const m = new LogModel();
  const tail = '{"type":"end","t":99999,"reason":"x"}';
  m.append(rawLines.slice(0, 50).join('\n') + '\n' + tail.slice(0, 10));
  assert.strictEqual(m.lines, 50);
  assert.strictEqual(m.end, null);
  m.append(tail.slice(10));
  assert.strictEqual(m.end, null, 'still no newline');
  m.append('\n');
  assert.strictEqual(m.end.t, 99999);
  const m2 = new LogModel();
  m2.append(rawLines[0] + '\n' + tail);
  m2.finish();
  assert.strictEqual(m2.end.reason, 'x');
});

test('noisy log: malformed lines and unknown types are counted, the rest still works', () => {
  const p = gen('noisy.jsonl', ['--noise']);
  const lines = fs.readFileSync(p, 'utf8').split('\n').filter(Boolean);
  let bad = 0, unk = 0;
  for (const l of lines) { try { const o = JSON.parse(l); if (o.type === 'debug') unk++; } catch (e) { bad++; } }
  const m = new LogModel(); m.append(fs.readFileSync(p, 'utf8')); m.finish();
  assert.ok(bad > 0 && unk > 0);
  assert.strictEqual(m.malformed, bad);
  assert.strictEqual(m.unknown, unk);
  assert.deepStrictEqual(Object.keys(m.unknownTypes), ['debug']);
  assert.strictEqual(m.stateAt('BLUE', 700).state, sampleModel.stateAt('BLUE', 700).state);
});

test('edge cases: meta only, no snapshots, no meta, garbage, CRLF', () => {
  const m1 = new LogModel(); m1.append(rawLines[0] + '\n');
  assert.deepStrictEqual(m1.aiRaces(), aiRaces);
  assert.strictEqual(m1.snapshotAt(100), null);
  assert.strictEqual(m1.stateAt('BLUE', 100), null);
  assert.deepStrictEqual(m1.timeRange(), { t0: 0, t1: 0 });
  assert.strictEqual(m1.fsm().states.length, meta.fsm.states.length);

  const m2 = new LogModel();
  m2.append(rawLines.filter((l) => !l.startsWith('{"type":"snapshot"')).join('\r\n') + '\r\n');
  assert.strictEqual(m2.snapshots.length, 0);
  assert.strictEqual(m2.malformed, 0);
  assert.strictEqual(m2.snapshotAt(1e9), null);
  const g = aiRaces[1] || aiRaces[0];
  assert.strictEqual(m2.stateAt(g, 900) && m2.stateAt(g, 900).state, whole.stateAt(g, 900) && whole.stateAt(g, 900).state);

  const m3 = new LogModel();   // no meta: races from default order, fsm derived from what is seen
  m3.append(rawLines.slice(1).join('\n'));
  m3.finish();
  assert.deepStrictEqual(m3.aiRaces(), aiRaces);
  assert.ok(m3.fsm().states.length >= 1 && m3.fsm().states.every((s) => s.extra));
  assert.ok(m3.world().maxX > m3.world().minX);

  const m4 = new LogModel();
  m4.append('\n\n[1,2]\nnot json\n{"type":"tick"}\n{"type":"tick","t":"x","race":"BLUE"}\n{"type":"decision","t":1}\n{"no":"type"}\n   \n');
  assert.strictEqual(m4.malformed, 6);
  assert.strictEqual(m4.lines, 6);
  assert.deepStrictEqual(m4.timeRange(), { t0: 0, t1: 0 });

  const m5 = new LogModel();   // missing optional fields and unknown fields
  m5.append(sampleText.split('\n')[0] + '\n{"type":"tick","t":3,"race":"BLUE","state":"BUILD_UP","new":1}\n{"type":"decision","t":4,"race":"BLUE","kind":"teleport"}\n');
  assert.strictEqual(m5.stateAt('BLUE', 3).state, 'BUILD_UP');
  assert.strictEqual(m5.stateAt('BLUE', 3).since, null);
  assert.deepStrictEqual(m5.tickAt('BLUE', 3).s, {});
  assert.strictEqual(m5.decisionCountAt('BLUE', 10), 1);
  assert.strictEqual(m5.decisionsXYIn(0, 10).length, 0);
});

test('reset clears everything (log truncated and restarted)', () => {
  const m = new LogModel(); m.append(text);
  const v = m.version;
  m.reset();
  assert.ok(m.version > v);
  assert.strictEqual(m.lines, 0);
  assert.strictEqual(m.snapshots.length, 0);
  m.append(text); m.finish();
  assert.strictEqual(signature(m), signature(whole));
});


// ------------------------------------------------------------------ format additions and new model features
const META = JSON.stringify({ type: 'meta', version: 1, world: { minX: 0, minY: 0, maxX: 1000, maxY: 1000 },
  races: [{ race: 'RED', controller: 'PLAYER' }, { race: 'BLUE', controller: 'AI', tier: 'HARD', script: 'b', pod: [100, 200] },
          { race: 'GREEN', controller: 'AI', tier: 'ORIGINAL', script: 'g' }],
  fsm: { states: [{ id: 'BOOTSTRAP', label: 'Bootstrap', goal: '' }, { id: 'ASSAULT', label: 'Assault', goal: '' },
                  { id: 'ORIGINAL', label: 'Original AI', goal: '' }],
         transitions: [{ from: 'BOOTSTRAP', to: 'ASSAULT', label: 'go', when: 'army >= 5' },
                       { from: 'ASSAULT', to: 'BOOTSTRAP', label: 'back', when: 'army == 0' },
                       { from: 'BOOTSTRAP', to: 'ASSAULT', label: 'timeout', when: 'BOOT_TIMEOUT' }] },
  params: { HARD: { HOME_RADIUS: 400, A: 1, S: 'x' }, EASY: { A: 2, S: 'x' }, ORIGINAL: { A: 1, S: 'x', ONLY_O: 3 } } });
function lines(arr) { return arr.map((o) => (typeof o === 'string' ? o : JSON.stringify(o))).join('\n') + '\n'; }

test('interpolation by id: moves, disappears, appears; no ids = plain snapshot', () => {
  const m = modelOf(lines([META,
    { type: 'snapshot', t: 10, u: [[1, 'A', 0, 0, 1], [1, 'C', 50, 50, 2], [2, 'A', 9, 9, 7]], b: [[1, 'P', 100, 200, 1, 100]] },
    { type: 'snapshot', t: 20, u: [[1, 'A', 100, -40, 1], [1, 'R', 70, 70, 3], [1, 'A', 300, 300, 7]], b: [[1, 'P', 100, 200, 1, 100]] }]));
  assert.strictEqual(m.hasIds, true);
  assert.strictEqual(m.interpAt(5), null);
  const at = (t, id) => { const s = m.interpAt(t); const u = s.u.find((x) => x[4] === id); return u ? u.slice(2, 4) : null; };
  assert.deepStrictEqual(at(10, 1), [0, 0]);
  assert.deepStrictEqual(at(15, 1), [50, -20]);
  assert.deepStrictEqual(at(17.5, 1), [75, -30]);
  assert.deepStrictEqual(at(15, 2), [50, 50], 'disappearing machine stays at its last position');
  assert.strictEqual(at(15, 3), null, 'appearing machine is not shown before its first snapshot');
  assert.deepStrictEqual(at(20, 3), [70, 70]);
  assert.strictEqual(at(20, 2), null);
  assert.deepStrictEqual(at(15, 7), [9, 9], 'same id, other race: not interpolated');
  assert.ok(m.interpAt(15).interp && m.interpAt(15).base === 10 && m.interpAt(15).next === 20);
  assert.strictEqual(m.interpAt(25).t, 20, 'after the last snapshot: the last snapshot');
  assert.strictEqual(m.interpAt(25).interp, undefined);
  // trails: kinds filter, only machines present now, ends at the interpolated position
  const tr = m.trailsAt(15, 60, { A: true, D: true });
  assert.deepStrictEqual(tr.map((x) => [x.id, x.pts]), [[1, [0, 0, 50, -20]], [7, [9, 9, 9, 9]]]);
  assert.deepStrictEqual(m.trailsAt(20, 60, { A: true }).map((x) => x.id), [1]);
  assert.deepStrictEqual(m.trailsAt(20, 60, { A: true })[0].pts, [0, 0, 100, -40]);
  assert.deepStrictEqual(m.trailsAt(20, 5, { A: true }), [], 'window shorter than one snapshot step: no trail');
  // a big gap between snapshots is not interpolated
  const g = modelOf(lines([META, { type: 'snapshot', t: 0, u: [[1, 'A', 0, 0, 1]], b: [] }, { type: 'snapshot', t: 100, u: [[1, 'A', 100, 0, 1]], b: [] }]));
  assert.deepStrictEqual(g.interpAt(50).u[0].slice(2, 4), [0, 0]);
  // without ids: identical to snapshotAt
  const v1 = modelOf(lines([META, { type: 'snapshot', t: 10, u: [[1, 'A', 0, 0]], b: [] }, { type: 'snapshot', t: 20, u: [[1, 'A', 100, 0]], b: [] }]));
  assert.strictEqual(v1.hasIds, false);
  assert.strictEqual(v1.interpAt(15), v1.snapshotAt(15));
  assert.deepStrictEqual(v1.trailsAt(15, 60, { A: true }), []);
});

test('interpolation on the sample: exact at snapshot times, between neighbours in between', () => {
  const m = sampleModel;
  assert.ok(m.hasIds, 'sample writes ids');
  for (let i = 0; i + 1 < m.snapshots.length; i += 17) {
    const A = m.snapshotByIndex(i), B = m.snapshotByIndex(i + 1);
    assert.deepStrictEqual(m.interpAt(A.t).u, A.u);
    const mid = m.interpAt((A.t + B.t) / 2), next = new Map(B.u.map((u) => [u[4], u]));
    assert.strictEqual(mid.u.length, A.u.length);
    mid.u.forEach((u, k) => {
      const a = A.u[k], b = next.get(a[4]);
      const want = b && b[0] === a[0] ? [(a[2] + b[2]) / 2, (a[3] + b[3]) / 2] : [a[2], a[3]];
      assert.deepStrictEqual([u[2], u[3]], want);
    });
  }
  const tr = m.trailsAt(900, 60, { A: true, D: true });
  assert.ok(tr.length > 0 && tr.every((x) => x.kind === 'A' || x.kind === 'D'));
  assert.ok(tr.every((x) => x.pts.length >= 4 && x.pts.length <= 2 * 14));
});

test('ORIGINAL-only AI: scripted, no diagram state, no outgoing transitions', () => {
  const m = modelOf(lines([META,
    { type: 'tick', t: 1, race: 'GREEN', state: 'ORIGINAL', since: 0, goal: 'x', s: { milBuilt: 0 }, f: {} },
    { type: 'tick', t: 1, race: 'BLUE', state: 'BOOTSTRAP', since: 0, goal: 'y', s: {}, f: {} }]));
  assert.strictEqual(m.isScripted('GREEN'), true);
  assert.strictEqual(m.isScripted('BLUE'), false);
  assert.deepStrictEqual(m.diagramFsm().states.map((s) => s.id), ['BOOTSTRAP', 'ASSAULT']);
  assert.deepStrictEqual(m.fsm().states.map((s) => s.id), ['BOOTSTRAP', 'ASSAULT', 'ORIGINAL']);
  assert.deepStrictEqual(m.outgoing('ORIGINAL'), []);
  assert.deepStrictEqual(m.outgoing('BOOTSTRAP').map((t) => t.label), ['go', 'timeout'], 'table order, duplicates kept');
  assert.strictEqual(m.summaryAt('GREEN', 5).scripted, true);
  assert.strictEqual(m.summaryAt('GREEN', 5).assaults, 0);
  // before any tick, the tier decides
  assert.strictEqual(modelOf(META + '\n').isScripted('GREEN'), true);
  // the real orig1 kind of log, if given
  for (const race of aiRaces) {
    const info = whole.raceInfo(race), states = Object.keys(whole.raceStates[race] || {});
    if (info.tier === 'ORIGINAL') {
      assert.ok(whole.isScripted(race), race + ' is ORIGINAL');
      assert.deepStrictEqual(states, ['ORIGINAL']);
      assert.strictEqual((whole.transitions[race] || []).length, 0);
    } else assert.ok(!whole.isScripted(race), race);
  }
  assert.ok(!whole.diagramFsm().states.some((s) => s.id === 'ORIGINAL'));
});

test('pods: from meta.races[].pod, else the first snapshot P', () => {
  const m = modelOf(lines([META, { type: 'snapshot', t: 0, u: [], b: [[1, 'P', 5, 5, 1], [2, 'P', 700, 800, 1], [0, 'F', 1, 1, 1], [0, 'P', 30, 40, 1]] },
    { type: 'snapshot', t: 5, u: [], b: [[2, 'P', 1, 1, 1]] }]));
  assert.deepStrictEqual(m.pods(), [
    { race: 'RED', index: 0, x: 30, y: 40, from: 'snapshot' },
    { race: 'BLUE', index: 1, x: 100, y: 200, from: 'meta' },
    { race: 'GREEN', index: 2, x: 700, y: 800, from: 'snapshot' }]);
  assert.strictEqual(m.param('BLUE', 'HOME_RADIUS'), 400);
  assert.strictEqual(m.param('GREEN', 'HOME_RADIUS'), undefined);
  assert.deepStrictEqual(modelOf(META + '\n').pods().map((p) => p.race), ['BLUE']);
  // the subject log: every race with a pod in meta gets that position
  const pods = whole.pods();
  meta.races.forEach((r) => { if (r.pod) assert.deepStrictEqual(pods.find((p) => p.race === r.race), { race: r.race, index: meta.races.indexOf(r), x: r.pod[0], y: r.pod[1], from: 'meta' }); });
  assert.ok(pods.length >= aiRaces.length, 'every AI has a start position');
  // sample: meta pods agree with the first snapshot
  const first = sampleModel.snapshotByIndex(0);
  sampleModel.pods().forEach((p) => assert.ok(first.b.some((b) => b[0] === p.index && b[1] === 'P' && b[2] === p.x && b[3] === p.y)));
});

test('assault markers: decisions of kind assault per race', () => {
  for (const race of aiRaces) {
    const want = objs.filter((o) => o.type === 'decision' && o.race === race && o.kind === 'assault');
    assert.deepStrictEqual(whole.decisionsOfKind(race, 'assault'), want);
    assert.strictEqual(whole.decisionsOfKind(race, 'assault'), whole.decisionsOfKind(race, 'assault'), 'memoised');
  }
  const m = new LogModel();
  m.append(META + '\n{"type":"decision","t":1,"race":"BLUE","kind":"assault","text":"a"}\n');
  assert.strictEqual(m.decisionsOfKind('BLUE', 'assault').length, 1);
  m.append('{"type":"decision","t":2,"race":"BLUE","kind":"mine","text":"m"}\n{"type":"decision","t":3,"race":"BLUE","kind":"assault","text":"b"}\n');
  assert.deepStrictEqual(m.decisionsOfKind('BLUE', 'assault').map((d) => d.text), ['a', 'b'], 'memo refreshes when lines arrive');
  assert.deepStrictEqual(m.decisionsOfKind('GREEN', 'assault'), []);
});

function naiveSummary(race, t) {
  const ticks = objs.filter((o) => o.type === 'tick' && o.race === race && o.t <= t);
  const trs = objs.filter((o) => o.type === 'transition' && o.race === race && o.to === 'ASSAULT' && o.t <= t);
  const fm = ticks.find((o) => o.s && o.s.milBuilt > 0);
  const last = ticks[ticks.length - 1], s = last ? last.s : {};
  const v = (k) => (typeof s[k] === 'number' ? s[k] : null);
  return { score: v('score'), milBuilt: v('milBuilt'), kills: v('kills'), losses: v('losses'), army: v('army'), mines: v('mines'),
           firstMil: fm ? fm.t : null, firstAssault: trs.length ? trs[0].t : null, assaults: trs.length };
}
test('match summary stats match a naive scan', () => {
  const r = whole.timeRange();
  for (const race of aiRaces) {
    for (let t = r.t0; t <= r.t1 + 1; t += 61.7) {
      const got = whole.summaryAt(race, t), want = naiveSummary(race, t);
      for (const k of Object.keys(want)) assert.strictEqual(got[k], want[k], race + ' ' + k + ' @' + t);
      assert.strictEqual(got.tier, whole.raceInfo(race).tier);
      assert.strictEqual(got.state, whole.stateAt(race, t) ? whole.stateAt(race, t).state : null);
    }
  }
  // against the eval run's own summary.json, when there is one
  const sumPath = path.join(path.dirname(logPath), '..', 'summary.json');
  if (args[0] && fs.existsSync(sumPath)) {
    const match = path.basename(path.dirname(logPath));
    const rows = JSON.parse(fs.readFileSync(sumPath, 'utf8')).filter((x) => x.match === match);
    assert.ok(rows.length, 'summary.json has rows for ' + match);
    for (const row of rows) {
      const got = whole.summaryAt(row.race, r.t1);
      assert.strictEqual(got.tier, row.tier, row.race + ' tier');
      assert.strictEqual(got.firstMil, row.first_mil, row.race + ' first_mil');
      assert.strictEqual(got.firstAssault, row.first_assault, row.race + ' first_assault');
      assert.strictEqual(got.assaults, row.assaults, row.race + ' assaults');
      for (const k of ['score', 'milBuilt', 'kills', 'losses', 'army', 'mines']) assert.strictEqual(got[k], row[k], row.race + ' ' + k);
    }
    console.log('     (checked against ' + path.relative(process.cwd(), sumPath) + ', ' + rows.length + ' rows)');
  }
  // hand-made: first military, assaults, before / after
  const m = modelOf(lines([META,
    { type: 'tick', t: 1, race: 'BLUE', state: 'BOOTSTRAP', since: 0, goal: '', s: { milBuilt: 0, army: 0 }, f: {} },
    { type: 'tick', t: 2, race: 'BLUE', state: 'BOOTSTRAP', since: 0, goal: '', s: { milBuilt: 2, army: 2 }, f: {} },
    { type: 'transition', t: 3, race: 'BLUE', from: 'BOOTSTRAP', to: 'ASSAULT', why: 'w' },
    { type: 'transition', t: 4, race: 'BLUE', from: 'ASSAULT', to: 'BOOTSTRAP', why: 'w' },
    { type: 'transition', t: 5, race: 'BLUE', from: 'BOOTSTRAP', to: 'ASSAULT', why: 'w' }]));
  assert.deepStrictEqual([1.5, 2, 3, 4.5, 5].map((t) => { const s = m.summaryAt('BLUE', t); return [s.firstMil, s.firstAssault, s.assaults]; }),
    [[null, null, 0], [2, null, 0], [2, 3, 1], [2, 3, 1], [2, 3, 2]]);
  assert.strictEqual(m.summaryAt('BLUE', 5).score, null);
});

test('equal t: file order decides (transition after tick wins, tick after transition wins)', () => {
  const a = modelOf(lines([META,
    { type: 'tick', t: 5, race: 'BLUE', state: 'BOOTSTRAP', since: 0, goal: '', s: {}, f: {} },
    { type: 'transition', t: 5, race: 'BLUE', from: 'BOOTSTRAP', to: 'ASSAULT', why: '' }]));
  assert.strictEqual(a.stateAt('BLUE', 5).state, 'ASSAULT');
  const b = modelOf(lines([META,
    { type: 'transition', t: 5, race: 'BLUE', from: 'BOOTSTRAP', to: 'ASSAULT', why: '' },
    { type: 'tick', t: 5, race: 'BLUE', state: 'ASSAULT', since: 5, goal: '', s: {}, f: {} },
    { type: 'transition', t: 6, race: 'BLUE', from: 'ASSAULT', to: 'BOOTSTRAP', why: '' },
    { type: 'tick', t: 6, race: 'BLUE', state: 'ASSAULT', since: 5, goal: '', s: {}, f: {} }]));
  assert.strictEqual(b.stateAt('BLUE', 5).state, 'ASSAULT');
  assert.strictEqual(b.stateAt('BLUE', 6).state, 'ASSAULT', 'the tick came last');
});

test('an AI that stops ticking is eliminated from its last tick', () => {
  const ticks = [];
  for (let t = 0; t <= 300; t += 5) { ticks.push({ type: 'tick', t: t, race: 'BLUE', state: 'BOOTSTRAP', since: 0, goal: '', s: {}, f: {} }); if (t <= 100) ticks.push({ type: 'tick', t: t, race: 'GREEN', state: 'ORIGINAL', since: 0, goal: '', s: {}, f: {} }); }
  const m = modelOf(lines([META].concat(ticks, [{ type: 'end', t: 310, reason: 'x' }])));
  assert.strictEqual(m.eliminatedAt('GREEN'), 100);
  assert.strictEqual(m.eliminatedAt('BLUE'), null, 'last tick 10 s before the end is normal');
  assert.strictEqual(m.isEliminated('GREEN', 100), false);
  assert.strictEqual(m.isEliminated('GREEN', 100.1), true);
  assert.strictEqual(m.summaryAt('GREEN', 200).eliminated, true);
  // the real log: AIs that tick to the end are not eliminated
  for (const race of aiRaces) {
    const a = whole.ticks[race], end = whole.timeRange().t1;
    if (a && end - a[a.length - 1].t < 20) assert.strictEqual(whole.eliminatedAt(race), null, race);
  }
});

test('a second meta line starts a new match: only the newest match is kept', () => {
  const two = sampleText + lines([META, { type: 'tick', t: 1, race: 'BLUE', state: 'BOOTSTRAP', since: 0, goal: '', s: {}, f: {} }]);
  const m = modelOf(two);
  assert.strictEqual(m.matchNo, 2);
  assert.strictEqual(m.ticks.BLUE.length, 1);
  assert.strictEqual(m.snapshots.length, 0);
  assert.deepStrictEqual(m.aiRaces(), ['BLUE', 'GREEN']);
  assert.deepStrictEqual(m.timeRange(), { t0: 0, t1: 1 });
  // the same when fed in small chunks
  const c = new LogModel();
  for (let i = 0; i < two.length; i += 777) c.append(two.slice(i, i + 777));
  c.finish();
  assert.strictEqual(c.matchNo, 2); assert.strictEqual(c.lines, m.lines); assert.strictEqual(c.ticks.BLUE.length, 1);
  assert.strictEqual(sampleModel.matchNo, 1);
});

test('sensor order: useful first, then the rest alphabetically', () => {
  const keys = ['losses', 'zeta', 'armyTarget', 'bmu', 'readySquads', 'waveTarget', 'ready', 'armyOut', 'armyHome', 'army', 'income', 'alpha'];
  assert.deepStrictEqual(LogModel.orderSensors(keys),
    ['bmu', 'income', 'army', 'armyHome', 'armyOut', 'ready', 'waveTarget', 'losses', 'alpha', 'armyTarget', 'readySquads', 'zeta']);
  const real = LogModel.orderSensors(Object.keys(whole.ticks[aiRaces[0]][0].s));
  assert.strictEqual(real[0], 'bmu');
  assert.deepStrictEqual(real.slice().sort(), Object.keys(whole.ticks[aiRaces[0]][0].s).sort());
});

test('tuning table: keys x tiers, sorted, differences marked', () => {
  const T = modelOf(META + '\n').paramsTable();
  assert.deepStrictEqual(T.tiers, ['EASY', 'HARD', 'ORIGINAL']);
  assert.deepStrictEqual(T.used, { HARD: true, ORIGINAL: true });
  assert.deepStrictEqual(T.rows.map((r) => r.key), ['A', 'HOME_RADIUS', 'ONLY_O', 'S']);
  const row = (k) => T.rows.find((r) => r.key === k);
  assert.deepStrictEqual(row('A'), { key: 'A', values: [2, 1, 1], differs: true, odd: [true, false, false] });
  assert.deepStrictEqual(row('S'), { key: 'S', values: ['x', 'x', 'x'], differs: false, odd: [false, false, false] });
  assert.deepStrictEqual(row('HOME_RADIUS').values, [undefined, 400, undefined]);
  assert.deepStrictEqual(row('HOME_RADIUS').odd, [false, true, false]);
  assert.deepStrictEqual(modelOf('{"type":"meta","version":1}\n').paramsTable(), { tiers: [], used: {}, rows: [] });
  // subject log
  const R = whole.paramsTable(), P = meta.params || {};
  assert.deepStrictEqual(R.tiers.slice().sort(), Object.keys(P).sort());
  assert.deepStrictEqual(R.rows.map((r) => r.key), [...new Set(Object.values(P).flatMap(Object.keys))].sort());
  R.rows.forEach((r) => assert.strictEqual(r.differs, new Set(R.tiers.map((t) => JSON.stringify(P[t][r.key]))).size > 1, r.key));
});

if (bigPath) {
  test('big log indexes quickly (' + bigPath + ')', () => {
    const size = fs.statSync(bigPath).size;
    const fd = fs.openSync(bigPath, 'r');
    const buf = Buffer.alloc(4 << 20);
    const dec = new TextDecoder();
    const m = new LogModel();
    const t0 = Date.now();
    let pending = '';
    for (;;) {
      const n = fs.readSync(fd, buf, 0, buf.length, null);
      if (!n) break;
      m.append(dec.decode(buf.subarray(0, n), { stream: true }));
    }
    m.finish();
    fs.closeSync(fd);
    const ms = Date.now() - t0;
    const t1 = Date.now();
    const r = m.timeRange();
    for (let i = 0; i < 2000; i++) {
      const t = r.t0 + Math.random() * (r.t1 - r.t0);
      m.snapshotAt(t); m.aiRaces().forEach((race) => { m.stateAt(race, t); m.decisionCountAt(race, t); m.summaryAt(race, t); });
    }
    const q = Date.now() - t1;
    // what a playback frame adds with ids: interpolated positions and 60 s trails, at random times
    const t2 = Date.now();
    for (let i = 0; i < 2000; i++) {
      const t = r.t0 + Math.random() * (r.t1 - r.t0);
      m.interpAt(t); m.trailsAt(t, 60, { A: true, D: true });
    }
    const q2 = Date.now() - t2;
    // and sequential playback (cache-friendly), 2000 frames over 10 minutes of game time
    const t3 = Date.now(), start = r.t0 + (r.t1 - r.t0) / 3;
    for (let i = 0; i < 2000; i++) { const t = start + i * 0.3; m.interpAt(t); m.trailsAt(t, 60, { A: true, D: true }); }
    const q3 = Date.now() - t3;
    console.log('     ids: %s; 2000 random-time interp+trails in %d ms; 2000 sequential playback frames in %d ms', m.hasIds, q2, q3);
    const mem = process.memoryUsage().heapUsed / 1048576;
    console.log('     %s MB, %d lines indexed in %d ms; 2000 random-time lookups in %d ms; heap %d MB',
      (size / 1048576).toFixed(1), m.lines, ms, q, Math.round(mem));
    assert.ok(ms < 15000, 'indexing too slow: ' + ms + ' ms');
    assert.ok(q < 3000, 'lookups too slow: ' + q + ' ms');
  });
}

console.log('\n%d tests passed%s', passed, process.exitCode ? ', SOME FAILED' : '');
fs.rmSync(tmp, { recursive: true, force: true });
