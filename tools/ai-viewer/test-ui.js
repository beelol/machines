#!/usr/bin/env node
// Smoke test of the page's UI script (<script id="app"> in index.html) against a stub DOM.
// It cannot see pixels: it drives the page the way a user would (drop a file, play, hover,
// click, open the drawers, follow a live log) and fails on any exception, plus a few checks
// of what the page put in the DOM.
//
//   node test-ui.js [LOG.jsonl ...]          replay each log (default: a generated sample)
//   node test-ui.js --live [--port 8851]     also follow sample-log.py --live through serve.py
//
// Needs python3 for the sample and live runs. Starts serve.py only with --live, on --port
// (default 8851), and stops every process it starts.
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const vm = require('vm');
const assert = require('assert');
const { execFileSync, spawn } = require('child_process');

const HERE = __dirname;
const html = fs.readFileSync(path.join(HERE, 'index.html'), 'utf8');
const script = (id) => new RegExp('<script id="' + id + '">([\\s\\S]*?)</script>').exec(html)[1];
const MODEL_JS = script('logmodel'), APP_JS = script('app');

// ------------------------------------------------------------------ stub DOM
class ClassList {
  constructor(n) { this.n = n; }
  _get() { return this.n.className ? this.n.className.split(/\s+/).filter(Boolean) : []; }
  add(...c) { const s = this._get(); c.forEach((x) => { if (!s.includes(x)) s.push(x); }); this.n.className = s.join(' '); }
  remove(...c) { this.n.className = this._get().filter((x) => !c.includes(x)).join(' '); }
  toggle(c, on) { const has = this.contains(c); if (on === undefined) on = !has; if (on) this.add(c); else this.remove(c); return on; }
  contains(c) { return this._get().includes(c); }
}
const ctxProxy = () => new Proxy({ measureText: (s) => ({ width: String(s).length * 6 }) }, {
  get(t, k) { if (k in t) return t[k]; return () => {}; },
  set(t, k, v) { t[k] = v; return true; },
});
class El {
  constructor(tag, doc) {
    this.tagName = String(tag).toUpperCase(); this.ownerDocument = doc;
    this.children = []; this.parentNode = null; this.attrs = {}; this.style = {}; this.dataset = {};
    this.className = ''; this.classList = new ClassList(this); this.listeners = {};
    this._text = ''; this.hidden = false; this.value = ''; this.checked = false; this.title = ''; this.disabled = false;
    this.width = 300; this.height = 150; this.colSpan = 1; this._ctx = null; this.rect = { width: 1200, height: 600 };
  }
  appendChild(c) {
    if (c.tagName === '#FRAGMENT') { c.children.slice().forEach((k) => this.appendChild(k)); return c; }
    if (c.parentNode) c.parentNode.removeChild(c);
    this.children.push(c); c.parentNode = this; return c;
  }
  insertBefore(c, ref) {
    if (c.parentNode) c.parentNode.removeChild(c);
    const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); c.parentNode = this; return c;
  }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); c.parentNode = null; return c; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  set textContent(v) { this.children.forEach((c) => { c.parentNode = null; }); this.children = []; this._text = String(v); }
  set innerHTML(v) { this.textContent = String(v).replace(/<[^>]*>/g, ''); this._html = String(v); }
  get innerHTML() { return this._html !== undefined ? this._html : this.textContent; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') this.className = String(v); }
  getAttribute(k) { return k === 'class' ? this.className : this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  removeEventListener() {}
  dispatch(type, ev) {
    ev = Object.assign({ type, target: this, preventDefault() {}, stopPropagation() {}, button: 0, pointerId: 1, clientX: 0, clientY: 0 }, ev || {});
    for (let n = this; n; n = n.parentNode) (n.listeners[type] || []).forEach((f) => f.call(n, ev));   // bubbles
    if (this.ownerDocument && this !== this.ownerDocument.root) (this.ownerDocument.listeners[type] || []).forEach((f) => f(ev));
  }
  click() { this.dispatch('click'); }
  matches(sel) {
    const m = /^([a-z0-9]*)((?:\.[\w-]+)*)(?:\[([\w-]+)\])?$/i.exec(sel);
    if (!m) return false;
    if (m[1] && this.tagName !== m[1].toUpperCase()) return false;
    if (m[2] && !m[2].split('.').filter(Boolean).every((c) => this.classList.contains(c))) return false;
    if (m[3] && !(m[3].replace(/^data-/, '') in this.dataset)) return false;
    return true;
  }
  closest(sel) { for (let n = this; n; n = n.parentNode) if (n.matches && n.matches(sel)) return n; return null; }
  all(pred, out = []) { this.children.forEach((c) => { if (pred(c)) out.push(c); c.all(pred, out); }); return out; }
  querySelector(sel) { return this.all((c) => c.matches(sel))[0] || null; }
  querySelectorAll(sel) { return this.all((c) => c.matches(sel)); }
  getBoundingClientRect() { return { left: 0, top: 0, width: this.rect.width, height: this.rect.height }; }
  getContext() { return this._ctx || (this._ctx = ctxProxy()); }
  setPointerCapture() {}
  releasePointerCapture() {}
}

function makeDom() {
  const doc = { listeners: {}, ids: {} };
  doc.root = new El('html', doc);
  const tags = { map: 'canvas', tl: 'canvas', logSel: 'select', fileInput: 'input', tuneFilter: 'input', tuneDiff: 'input', aiPanels: 'section' };
  doc.getElementById = (id) => {
    if (!doc.ids[id]) {
      const e = new El(tags[id] || 'div', doc); e.id = id; doc.ids[id] = e; doc.root.appendChild(e);
      if (id === 'tl') e.rect = { width: 1200, height: 196 };
      if (id === 'map' || id === 'mapWrap') e.rect = { width: 800, height: 600 };
    }
    return doc.ids[id];
  };
  doc.closeBtns = ['summary', 'tuning'].map((n) => { const b = new El('button', doc); b.dataset.close = n; b.className = 'close'; return b; });
  doc.querySelectorAll = (sel) => (sel === '#drawers .close' ? doc.closeBtns : doc.root.querySelectorAll(sel));
  doc.createElement = (t) => new El(t, doc);
  doc.createElementNS = (ns, t) => new El(t, doc);
  doc.createTextNode = (s) => { const e = new El('#text', doc); e._text = String(s); return e; };
  doc.createDocumentFragment = () => new El('#fragment', doc);
  doc.addEventListener = (t, f) => { (doc.listeners[t] = doc.listeners[t] || []).push(f); };
  doc.documentElement = doc.root;
  doc.fire = (type, ev) => (doc.listeners[type] || []).forEach((f) => f(Object.assign({ type, preventDefault() {}, target: doc.root }, ev)));
  return doc;
}

// ------------------------------------------------------------------ page harness
const errors = [];
process.on('unhandledRejection', (e) => { errors.push('unhandled rejection: ' + (e && e.stack || e)); });
process.on('uncaughtException', (e) => { errors.push('uncaught: ' + (e && e.stack || e)); });

function openPage(opts) {
  const doc = makeDom();
  let raf = null, fakeNow = 1000;
  const store = new Map();
  const win = {
    document: doc, console, Math, JSON, Date, Promise, Map, Set, Uint8Array, TextDecoder, URLSearchParams, Object, Array, String, Number, Error, isFinite, parseInt, parseFloat, encodeURIComponent,
    setTimeout, clearTimeout, setInterval: (f, ms) => { const h = setInterval(f, ms); h.unref(); win._intervals.push(h); return h; }, clearInterval, _intervals: [],
    devicePixelRatio: 1,
    performance: { now: () => fakeNow },
    location: opts.http ? { protocol: 'http:', search: '' } : { protocol: 'file:', search: '' },
    localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) },
    getComputedStyle: () => ({ getPropertyValue: () => '#888888' }),
    requestAnimationFrame: (f) => { raf = f; return 1; },
    addEventListener: () => {},
    fetch: opts.http ? (url, o) => fetch('http://127.0.0.1:' + opts.port + url, o) : () => Promise.reject(new Error('no server in file mode')),
  };
  win.window = win;
  const ctx = vm.createContext(win);
  vm.runInContext(MODEL_JS, ctx, { filename: 'index.html#logmodel' });
  vm.runInContext(APP_JS, ctx, { filename: 'index.html#app' });
  const page = {
    doc, win, $: (id) => doc.getElementById(id), get model() { return win.__aiViewer.model; }, get app() { return win.__aiViewer.app; },
    frame(dt) {
      fakeNow += dt === undefined ? 16 : dt;
      const f = raf; raf = null;
      if (!f) throw new Error('page stopped requesting frames (a frame threw?)');
      f(fakeNow);
    },
    frames(n, dt) { for (let i = 0; i < n; i++) page.frame(dt); },
    async settle(ms) { await new Promise((r) => setTimeout(r, ms || 0)); },
    key(k) { doc.fire('keydown', { key: k, code: k === ' ' ? 'Space' : k, target: doc.root }); },
    close() { win._intervals.forEach(clearInterval); },
  };
  page.frame();
  return page;
}

async function dropFile(page, file) {
  const buf = fs.readFileSync(file);
  const f = { name: path.basename(file), size: buf.length, slice: (a, b) => ({ arrayBuffer: async () => buf.buffer.slice(buf.byteOffset + a, buf.byteOffset + Math.min(b, buf.length)) }) };
  page.doc.fire('drop', { dataTransfer: { files: [f], types: ['Files'] } });
  for (let i = 0; i < 400 && page.app.status !== 'replay'; i++) { await page.settle(1); page.frame(); }
  assert.strictEqual(page.app.status, 'replay', 'file loaded');
}

// ------------------------------------------------------------------ checks shared by scenarios
function panels(page) { return page.$('aiPanels').children.filter((c) => c.classList.contains('ai')); }
function exercise(page, label) {
  const m = page.model, races = m.aiRaces(), P = panels(page);
  assert.strictEqual(P.length, races.length, label + ': one panel per AI');
  const r = m.timeRange();
  // scrub through the match, checking each panel's diagram and "leaves ... when" list
  for (let k = 0; k <= 20; k++) {
    page.app.cur = r.t0 + (r.t1 - r.t0) * k / 20; page.frame();
    P.forEach((p, i) => {
      const race = races[i], scripted = m.isScripted(race);
      const svg = p.querySelector('svg'), note = p.querySelector('div.scripted'), next = p.querySelector('div.next');
      assert.strictEqual(!!note, scripted, label + ' ' + race + ' scripted note');
      assert.strictEqual(!!svg, !scripted, label + ' ' + race + ' diagram');
      if (scripted) return;
      const edges = svg.querySelectorAll('g.edge');
      const pairs = new Set(m.diagramFsm().transitions.map((t) => t.from + '>' + t.to));
      assert.strictEqual(edges.length, pairs.size, label + ' one arrow per from/to pair');
      assert.ok(svg.querySelectorAll('g.last').length <= 1, 'at most one highlighted transition');
      const st = m.stateAt(race, page.app.cur);
      if (st) assert.strictEqual(next.querySelectorAll('li').length, m.outgoing(st.state).length, label + ' ' + race + ' outgoing list');
      const wave = p.querySelector('div.wave'), tick = m.tickAt(race, page.app.cur);
      const hasWave = !!tick && ['armyHome', 'armyOut', 'ready', 'waveTarget'].some((x) => typeof tick.s[x] === 'number');
      assert.strictEqual(!wave.hidden, hasWave, label + ' wave strip shown iff wave sensors');
      if (tick) {
        const keys = p.querySelector('div.sensors').querySelectorAll('span.k').map((e) => e.textContent);
        assert.strictEqual(JSON.stringify(keys), JSON.stringify(page.win.LogModel.orderSensors(Object.keys(tick.s))), 'sensor order');   // other realm: compare as JSON
      }
    });
  }
  // hover, pin and peek arrows; hover states
  P.forEach((p) => {
    const svg = p.querySelector('svg');
    if (!svg) return;
    const e = svg.querySelector('g.edge');
    e.dispatch('mouseenter'); page.frame();
    assert.ok(/when/.test(p.querySelector('div.fsm-info').innerHTML), 'hovering an arrow shows its when');
    e.dispatch('mouseleave'); e.click(); page.frame();
    assert.ok(e.classList.contains('pinned'));
    e.click(); page.frame();
    assert.ok(!e.classList.contains('pinned'));
    const li = p.querySelector('div.next').querySelector('li');
    if (li) { li.dispatch('mouseover'); assert.ok(svg.querySelectorAll('g.peek').length === (li.dataset.edge !== undefined ? 1 : 0)); p.querySelector('div.next').dispatch('mouseleave'); }
    const n = svg.querySelector('g.node'); n.dispatch('mouseenter'); page.frame(); n.dispatch('mouseleave'); page.frame();
  });
  // decision feed click (centres the map)
  P.forEach((p) => { const li = p.querySelector('li.geo'); if (li) li.click(); });
  page.frame();
  // timeline: hover each assault marker
  const tl = page.$('tl');
  races.forEach((race, i) => {
    const ds = m.decisionsOfKind(race, 'assault');
    ds.slice(0, 3).forEach((d) => {
      const x = 104 + (d.t - r.t0) / (r.t1 - r.t0) * (1200 - 12 - 104), y = 18 + i * 16 + 2;
      tl.dispatch('pointermove', { clientX: x, clientY: y });
      assert.ok(/assault/.test(page.$('tlHover').textContent), label + ' assault marker tooltip');
      assert.ok(tl.title.indexOf(typeof d.text === 'string' ? d.text.slice(0, 20) : '') >= 0, 'canvas title = decision text');
    });
  });
  tl.dispatch('pointerdown', { clientX: 400, clientY: 30 }); tl.dispatch('pointermove', { clientX: 600, clientY: 30 }); tl.dispatch('pointerup'); tl.dispatch('pointerleave');
  // map: hover, wheel, drag, flip, reset
  const wrap = page.$('mapWrap');
  wrap.dispatch('pointermove', { clientX: 400, clientY: 300 }); page.frame();
  wrap.dispatch('wheel', { deltaY: -400, clientX: 400, clientY: 300 }); page.frame();
  wrap.dispatch('pointerdown', { clientX: 400, clientY: 300 }); wrap.dispatch('pointermove', { clientX: 420, clientY: 310 }); wrap.dispatch('pointerup'); page.frame();
  page.$('flipBtn').click(); page.frame(); page.$('flipBtn').click(); page.$('resetBtn').click(); page.frame();
  // summary drawer
  page.$('summaryBtn').click(); page.frame();
  assert.strictEqual(page.$('summaryPanel').hidden, false);
  page.app.cur = r.t1; page.frame();
  const rows = page.$('summaryBody').querySelectorAll('tr');
  assert.strictEqual(rows.length, races.length + 1, label + ' summary rows');
  races.forEach((race, i) => {
    const s = m.summaryAt(race, r.t1), cells = rows[i + 1].children.map((c) => c.textContent);
    assert.strictEqual(cells[0], race);
    assert.strictEqual(cells[3], s.score === null ? '–' : String(s.score));
    assert.strictEqual(cells[11], s.scripted ? '–' : String(s.assaults));
  });
  // tuning drawer: all keys, filter, only-differing
  page.$('tuningBtn').click(); page.frame();
  const T = m.paramsTable();
  const trs = () => page.$('tuningBody').querySelectorAll('tbody').flatMap((b) => b.children);
  if (T.tiers.length) {
    assert.strictEqual(trs().length, T.rows.length, label + ' tuning rows');
    assert.strictEqual(page.$('tuningBody').querySelectorAll('th').length, T.tiers.length + 1);
    page.$('tuneFilter').value = 'assault'; page.$('tuneFilter').dispatch('input'); page.frame();
    const want = T.rows.filter((x) => x.key.toLowerCase().includes('assault')).length;
    assert.strictEqual(trs().length, Math.max(1, want), 'filtered rows');
    page.$('tuneDiff').checked = true; page.$('tuneDiff').dispatch('change'); page.frame();
    const wantD = T.rows.filter((x) => x.key.toLowerCase().includes('assault') && x.differs).length;
    assert.strictEqual(trs().length, Math.max(1, wantD), 'filtered differing rows');
    assert.strictEqual(page.$('tuningBody').querySelectorAll('td.odd').length, T.rows.filter((x) => x.key.toLowerCase().includes('assault') && x.differs).reduce((a, x) => a + x.odd.filter(Boolean).length, 0));
    page.$('tuneFilter').value = ''; page.$('tuneFilter').dispatch('input'); page.$('tuneDiff').checked = false; page.$('tuneDiff').dispatch('change'); page.frame();
  }
  // trails toggle and playback at 16x through a stretch of the match
  const tb = page.$('trailsBtn');
  assert.strictEqual(tb.disabled, !m.hasIds, label + ' trails button enabled iff ids');
  tb.click(); page.frame();
  assert.strictEqual(tb.getAttribute('aria-pressed'), String(m.hasIds));
  page.app.cur = r.t0 + (r.t1 - r.t0) * 0.4;
  page.$('speeds').children[4].click();
  page.key(' '); page.frames(300, 50);           // 300 frames * 0.05 s * 16 = 240 game s
  assert.ok(page.app.cur > r.t0 + (r.t1 - r.t0) * 0.4 + 100, 'playback advanced');
  page.key(' ');
  ['ArrowRight', 'ArrowRight', 'ArrowLeft', 'Home', 'End', 'Escape', 'Escape'].forEach((k) => { page.key(k); page.frame(); });
  assert.strictEqual(page.$('tuningPanel').hidden, true, 'Escape closes the drawers');
  assert.strictEqual(page.$('summaryPanel').hidden, true);
  tb.click(); page.frame();
  return { panels: P.length, scripted: races.filter((x) => m.isScripted(x)).length, ids: m.hasIds };
}

// ------------------------------------------------------------------ scenarios
async function replay(file) {
  const page = openPage({});
  try {
    await dropFile(page, file);
    page.frames(3);
    const info = exercise(page, path.basename(path.dirname(file)) + '/' + path.basename(file));
    console.log('ok   replay %s: %d AI panels (%d scripted), ids %s, %d lines', path.relative(process.cwd(), file), info.panels, info.scripted, info.ids, page.model.lines);
  } finally { page.close(); }
}

async function live(port) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-viewer-ui-'));
  const logFile = path.join(tmp, 'live.jsonl');
  const procs = [];
  const serve = spawn('python3', [path.join(HERE, 'serve.py'), '--log', logFile, '--dir', tmp, '--port', String(port), '--quiet'], { stdio: 'ignore' });
  procs.push(serve);
  try {
    await new Promise((r) => setTimeout(r, 600));
    const page = openPage({ http: true, port });
    try {
      for (let i = 0; i < 30; i++) { await page.settle(30); page.frame(); }
      assert.strictEqual(page.app.status, 'waiting', 'waiting for a log that does not exist yet');
      const gen = spawn('python3', [path.join(HERE, 'sample-log.py'), '--live', '--speed', '150', '--out', logFile], { stdio: 'ignore' });
      procs.push(gen);
      page.$('summaryBtn').click(); page.$('tuningBtn').click(); page.$('trailsBtn').click();
      let sawLive = false, followed = 0, frames = 0;
      const t0 = Date.now();
      while (!page.model.end && Date.now() - t0 < 30000) {
        await page.settle(20); page.frame(30); frames++;
        if (page.app.status === 'live') sawLive = true;
        if (page.model.lines > 10) { assert.strictEqual(page.app.cur, page.model.timeRange().t1, 'follow live keeps the clock at the newest data'); followed++; }
      }
      for (let i = 0; i < 20; i++) { await page.settle(30); page.frame(); }
      const fileLines = fs.readFileSync(logFile, 'utf8').split('\n').filter(Boolean).length;
      assert.ok(sawLive, 'status went live');
      assert.ok(page.model.end, 'end line arrived');
      assert.strictEqual(page.app.status, 'ended');
      assert.strictEqual(page.model.lines, fileLines, 'every line read once');
      assert.strictEqual(panels(page).length, 3);
      assert.strictEqual(page.$('summaryBody').querySelectorAll('tr').length, 4);
      console.log('ok   live follow: %d lines, %d frames (%d checked following), drawers and trails on', page.model.lines, frames, followed);
      // a second match appended to the same file: the page switches to it
      const second = execFileSync('python3', [path.join(HERE, 'sample-log.py'), '--out', '-', '--minutes', '2', '--tiers', 'ORIGINAL,EASY,HARD'], { stdio: ['ignore', 'pipe', 'ignore'] });
      fs.appendFileSync(logFile, second);
      for (let i = 0; i < 120 && page.model.matchNo < 2; i++) { await page.settle(50); page.frame(); }
      for (let i = 0; i < 20; i++) { await page.settle(30); page.frame(); }
      assert.strictEqual(page.model.matchNo, 2, 'second meta line seen');
      assert.ok(/New match/.test(page.$('statusText').textContent), 'status mentions the new match');
      assert.strictEqual(page.model.isScripted('BLUE'), true);
      assert.ok(panels(page)[0].querySelector('div.scripted'), 'BLUE panel rebuilt as scripted');
      console.log('ok   live: a second match appended to the file replaces the first (match %d)', page.model.matchNo);
      // truncate and rewrite: reload from the start
      fs.writeFileSync(logFile, execFileSync('python3', [path.join(HERE, 'sample-log.py'), '--out', '-', '--minutes', '1'], { stdio: ['ignore', 'pipe', 'ignore'] }));
      for (let i = 0; i < 120 && page.model.matchNo !== 1; i++) { await page.settle(50); page.frame(); }
      for (let i = 0; i < 40; i++) { await page.settle(30); page.frame(); }
      assert.strictEqual(page.model.matchNo, 1);
      assert.ok(page.model.end && page.model.lines === fs.readFileSync(logFile, 'utf8').split('\n').filter(Boolean).length);
      console.log('ok   live: truncated and rewritten log reloads from the start');
    } finally { page.close(); }
  } finally {
    procs.forEach((p) => { try { p.kill(); } catch (e) { /* gone */ } });
    await new Promise((r) => setTimeout(r, 200));
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

(async () => {
  const args = process.argv.slice(2);
  let port = 8851, doLive = false;
  const pi = args.indexOf('--port'); if (pi >= 0) { port = +args[pi + 1]; args.splice(pi, 2); }
  const li = args.indexOf('--live'); if (li >= 0) { doLive = true; args.splice(li, 1); }
  let files = args, tmp = null;
  if (!files.length) {
    tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-viewer-ui-'));
    files = [['sample.jsonl', []], ['original.jsonl', ['--tiers', 'ORIGINAL,HARD,EASY']], ['v1.jsonl', ['--v1']], ['noisy.jsonl', ['--noise']]].map(([n, extra]) => {
      const out = path.join(tmp, n);
      execFileSync('python3', [path.join(HERE, 'sample-log.py'), '--out', out].concat(extra), { stdio: 'ignore' });
      return out;
    });
  }
  let failed = 0;
  const run = async (name, fn) => {
    const before = errors.length;
    try { await fn(); } catch (e) { failed++; console.log('FAIL ' + name + '\n     ' + (e && e.stack || e).split('\n').slice(0, 4).join('\n     ')); }
    if (errors.length > before) { failed++; console.log('FAIL ' + name + ': ' + errors.slice(before).join('\n')); }
  };
  for (const f of files) await run('replay ' + f, () => replay(f));
  if (doLive) await run('live', () => live(port));
  if (tmp) fs.rmSync(tmp, { recursive: true, force: true });
  console.log(failed ? '\nUI SMOKE TEST FAILED (' + failed + ')' : '\nUI smoke test passed, no exceptions');
  process.exit(failed ? 1 : 0);
})();
