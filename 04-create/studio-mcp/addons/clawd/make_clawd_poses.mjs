// make_clawd_poses.mjs: paints Clawd (from the MIT ClaudeAnimationBase kit by John Heibel,
// https://github.com/JohnHeibel/ClaudeAnimationBase) once per pose and saves trimmed, same-scale PNGs with real
// transparency, ready for the studio's figure closet, plus labelled contact sheets on a dark and a light ground.
//
// Read this file before you run it. Then, with the kit cloned and its packages installed (see README.md here):
//
//   node make_clawd_poses.mjs --kit=<the kit folder> --out=<an empty folder, e.g. your closet's clawd folder>
//        --playwright=<Playwright package folder> --chrome=<Chromium or Chrome executable>
//   ... --test              a transparency check only (paints a few poses on clear / white / black and compares)
//   ... --only=happy,sad    make just these (it still never overwrites an existing PNG)
//   ... --skip=             also make 'suspicious' (left out by default: frozen, it reads as 'bored')
//
// What it does, so you can check it:
// - It writes one small page of its own into your system temp folder. That page loads the kit's p5.min.js,
//   p5.brush.js, src/config.js, src/core.js and src/clawd.js as <script> tags (READ only: nothing is written inside
//   the kit, and none of the kit's own node scripts run), and replaces the kit's setup()/draw() with its own.
// - It opens that page in headless Chromium through Playwright. Every request that is not a local file is aborted,
//   so nothing leaves the computer. Nothing is downloaded.
// - Each pose is the kit's feel(emotion, t) frozen mid-beat (eyes open), standing on one ground point, no shadow.
// - Transparency, a two-ground matte: the brush library paints like pigment on a ground and cannot paint on a
//   transparent canvas. So each pose is painted on white and on black; per pixel alpha = 1 - (white - black) / 255
//   and colour = black / alpha.
// - Every PNG has the same scale (body unit 60 px): his ground point is at the horizontal centre, 40 px above the
//   bottom edge. Existing files are never overwritten.
//
// The pictures it makes are renders of the kit's code: keep the kit's MIT licence beside them if they travel.
import { createRequire } from 'node:module';
import { writeFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { tmpdir } from 'node:os';

const args = Object.fromEntries(process.argv.slice(2).map(a => { const [k, v] = a.replace(/^--/, '').split('='); return [k, v ?? true]; }));
for (const need of ['kit', 'out', 'playwright', 'chrome']) {
  if (!args[need] || args[need] === true) {
    console.error(`--${need}=<path> is needed. Usage: node make_clawd_poses.mjs --kit=... --out=... --playwright=... --chrome=...`);
    process.exit(2);
  }
}
const KIT = resolve(args.kit);
const OUT = resolve(args.out);
for (const f of ['node_modules/p5/lib/p5.min.js', 'node_modules/p5.brush/dist/p5.brush.js', 'src/config.js', 'src/core.js', 'src/clawd.js']) {
  if (!existsSync(join(KIT, f))) { console.error(`The kit is missing ${f} (looked in ${KIT}). Did you run npm ci --ignore-scripts in it?`); process.exit(3); }
}
const { chromium } = createRequire(import.meta.url)(resolve(args.playwright));

// ---------- the poses ----------
// Every emotion in the kit's EMO table (read from src/clawd.js as text), then extras. t = the moment of the emotion's
// own motion that is frozen (bpm 120, so one beat = .5 s), chosen so the pose reads and no eye is mid-blink.
const clawdSrc = readFileSync(join(KIT, 'src/clawd.js'), 'utf8');
const emoBlock = (clawdSrc.match(/^const EMO = \{([\s\S]*?)^\};/m) || [])[1] || '';
const EMOS = [...emoBlock.matchAll(/^\s{2}([a-z]+):\s*\{/gm)].map(m => m[1]);
if (!EMOS.length) { console.error('Could not read the emotion names from the kit\'s src/clawd.js.'); process.exit(3); }
const T_DEFAULT = 1.25;
const POSES = [
  ...EMOS.map(e => ({ name: e, emo: e, t: T_DEFAULT, over: {} })),
  { name: 'idle', emo: 'neutral', move: 'idle', t: 1.25 },
  { name: 'wave', emo: 'happy', move: 'wave', t: 1.25, over: { aL: 1.0, aR: -.2 } },
  { name: 'view-q', emo: 'neutral', t: 1.25, over: { view: 'q' } },
  { name: 'view-side', emo: 'neutral', t: 1.25, over: { view: 'side' } },
  { name: 'view-qback', emo: 'neutral', t: 1.25, over: { view: 'qback' } },
  { name: 'view-back', emo: 'neutral', t: 1.25, over: { view: 'back' } },
  { name: 'hat-party', emo: 'neutral', t: 1.25, over: { hat: 'party' } },
  { name: 'hat-crown', emo: 'neutral', t: 1.25, over: { hat: 'crown' } },
  { name: 'hat-beanie', emo: 'neutral', t: 1.25, over: { hat: 'beanie' } },
];
// 'suspicious' is shifty eyes sliding side to side; frozen, it reads as 'bored'. Pass --skip= (empty) to make it.
const SKIP = new Set(String(args.skip ?? 'suspicious').split(',').filter(Boolean));

// ---------- geometry (the same for every pose, so every file has the same scale) ----------
const CW = 1800, CH = 1700, GX = 900, GY = 1350, U = 60;   // canvas, ground point between the feet, body unit (px)
const FOOT_MARGIN = 40;      // px of transparent space under the feet, identical in every file
const MARGIN = 28;           // px of transparent space around the rest

const src = f => pathToFileURL(join(KIT, f)).href;
const html = `<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:transparent}</style>
<script src="${src('node_modules/p5/lib/p5.min.js')}"></script>
<script src="${src('node_modules/p5.brush/dist/p5.brush.js')}"></script>
</head><body>
<script src="${src('src/config.js')}"></script>
<script src="${src('src/core.js')}"></script>
<script src="${src('src/clawd.js')}"></script>
<script>
const CW = ${CW}, CH = ${CH}, GX = ${GX}, GY = ${GY}, U = ${U};
let BG = null, POSE = null;
async function setup() {
  createCanvas(CW, CH, WEBGL); pixelDensity(1); noLoop();
  brush.scaleBrushes(5); defineBrushes();
  glowTex = makeGlowTex(); letG = createGraphics(CW, CH); letG.pixelDensity(1);
  window.ready = true;
}
function draw() {
  if (!window.ready || !POSE) return;
  LETTERS = []; CAM = LAST_CAM = null;
  clear(); if (BG) background(BG);
  push(); translate(-CW / 2, -CH / 2);
  BOILN = Math.floor(T * BOIL); CLAWD_N = 0; boilSeed('frame'); noiseSeed(77);
  clawd(GX, GY, U, POSE);
  flushBrush();
  pop();
}
function poseFor(p) {
  const o = feel(p.emo, p.t, { seed: 0 });
  if (p.move) Object.assign(o, move(p.move, p.t));
  Object.assign(o, p.over || {});
  o.dy = 0; o.dx = 0; o.walk = null; o.noShadow = true; o.boilKey = 'still';
  return o;
}
window.paintPose = async (p, bg = null) => {
  BG = bg; POSE = poseFor(p); T = p.t;
  await redraw();
  const c = document.createElement('canvas'); c.width = CW; c.height = CH;
  c.getContext('2d').drawImage(drawingContext.canvas, 0, 0);
  return c;
};
const bbox = (c) => {
  const d = c.getContext('2d').getImageData(0, 0, CW, CH).data; let x0 = CW, x1 = -1, y0 = CH, y1 = -1;
  for (let y = 0; y < CH; y++) for (let x = 0; x < CW; x++) if (d[(y * CW + x) * 4 + 3] > 2) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
  return { x0, x1, y0, y1 };
};
// The check that shows why the matte exists: a clear canvas vs painting on white / black, once composited.
window.alphaTest = async (p) => {
  const get = async bg => (await paintPose(p, bg)).getContext('2d').getImageData(0, 0, CW, CH).data;
  const a = await get(null), w = await get('#FFFFFF'), k = await get('#000000');
  let dw = 0, dk = 0, n = 0;
  for (let i = 0; i < a.length; i += 4) {
    const al = a[i + 3] / 255;
    for (let j = 0; j < 3; j++) { dw += Math.abs(a[i + j] * al + 255 * (1 - al) - w[i + j]); dk += Math.abs(a[i + j] * al - k[i + j]); n++; }
  }
  return { meanErrOnWhite: dw / n, meanErrOnBlack: dk / n };
};
window.matte = async (p) => {
  const w = (await paintPose(p, '#FFFFFF')).getContext('2d').getImageData(0, 0, CW, CH).data;
  const kc = await paintPose(p, '#000000'), kx = kc.getContext('2d'), id = kx.getImageData(0, 0, CW, CH), k = id.data;
  for (let i = 0; i < k.length; i += 4) {
    const d = ((w[i] - k[i]) + (w[i + 1] - k[i + 1]) + (w[i + 2] - k[i + 2])) / 3;
    let a = 1 - d / 255; a = a < 0 ? 0 : a > 1 ? 1 : a;
    if (a < 1 / 255) { k[i] = k[i + 1] = k[i + 2] = k[i + 3] = 0; continue; }
    for (let j = 0; j < 3; j++) k[i + j] = Math.min(255, Math.round(k[i + j] / a));
    k[i + 3] = Math.round(a * 255);
  }
  kx.putImageData(id, 0, 0);
  return kc;
};
// The matte checked against grounds it never saw.
window.matteTest = async (p) => {
  const m = (await matte(p)).getContext('2d').getImageData(0, 0, CW, CH).data, res = {};
  for (const bg of ['#808080', '#3060A0', '#F3EBDC']) {
    const g = (await paintPose(p, bg)).getContext('2d').getImageData(0, 0, CW, CH).data;
    const B = [1, 3, 5].map(o => parseInt(bg.slice(o, o + 2), 16));
    let s = 0, mx = 0, n = 0;
    for (let i = 0; i < m.length; i += 4) { const a = m[i + 3] / 255; for (let j = 0; j < 3; j++) { const e = Math.abs(m[i + j] * a + B[j] * (1 - a) - g[i + j]); s += e; if (e > mx) mx = e; n++; } }
    res[bg] = { mean: +(s / n).toFixed(3), max: mx };
  }
  return res;
};
window.cropPose = async (p, footMargin, margin) => {
  const c = await matte(p), b = bbox(c);
  const half = Math.max(GX - b.x0, b.x1 + 1 - GX) + margin, top = Math.max(0, b.y0 - margin), bottom = GY + footMargin;
  const w = Math.ceil(half * 2), h = bottom - top, o = document.createElement('canvas'); o.width = w; o.height = h;
  o.getContext('2d').drawImage(c, GX - half, top, w, h, 0, 0, w, h);
  const clipped = b.y1 > bottom || b.x0 < 2 || b.x1 > CW - 3 || b.y0 < 2;
  (window._crops ||= []).push({ name: p.name, c: o });
  return { url: o.toDataURL('image/png'), w, h, clipped };
};
window.sheet = (bg, fg, cols = 8, cell = 230) => {
  const list = window._crops || [], rows = Math.ceil(list.length / cols), lab = 30;
  const big = Math.max(...list.map(q => Math.max(q.c.width, q.c.height))), s = (cell - 12) / big;
  const c = document.createElement('canvas'); c.width = cols * cell; c.height = rows * (cell + lab);
  const x = c.getContext('2d'); x.fillStyle = bg; x.fillRect(0, 0, c.width, c.height);
  list.forEach((q, i) => {
    const cx = (i % cols) * cell, cy = Math.floor(i / cols) * (cell + lab), w = q.c.width * s, h = q.c.height * s;
    x.drawImage(q.c, cx + (cell - w) / 2, cy + cell - h, w, h);
    x.fillStyle = fg; x.font = '17px sans-serif'; x.textAlign = 'center'; x.fillText(q.name, cx + cell / 2, cy + cell + 20);
  });
  return c.toDataURL('image/jpeg', .9);
};
</script></body></html>`;

mkdirSync(OUT, { recursive: true });
const pagePath = join(tmpdir(), `clawd_pose_page_${process.pid}.html`);   // outside the kit and the closet
writeFileSync(pagePath, html);

const flags = ['--allow-file-access-from-files', '--ignore-gpu-blocklist', '--force_high_performance_gpu'];
if (process.platform === 'win32') flags.push('--use-angle=d3d11');
const browser = await chromium.launch({ executablePath: resolve(args.chrome), args: flags });
const page = await browser.newPage({ viewport: { width: 1200, height: 900 } });
await page.route('**/*', r => r.request().url().startsWith('file:') ? r.continue() : r.abort());
page.on('pageerror', e => console.log('[page error]', e.message));
await page.goto(pathToFileURL(pagePath).href);
await page.waitForFunction('window.ready === true', null, { timeout: 60000 });
console.log('WebGL:', await page.evaluate(() => { const gl = drawingContext, e = gl.getExtension('WEBGL_debug_renderer_info'); return e ? gl.getParameter(e.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER); }));

if (args.test) {
  for (const name of String(args.test === true ? 'happy,love,idea' : args.test).split(',')) {
    const p = POSES.find(q => q.name === name);
    if (!p) { console.log(`no pose called ${name}`); continue; }
    console.log(name, 'clear canvas vs grounds:', await page.evaluate(p => alphaTest(p), p));
    console.log(name, 'white/black matte vs unseen grounds:', await page.evaluate(p => matteTest(p), p));
  }
  await browser.close(); process.exit(0);
}

const only = args.only ? new Set(String(args.only).split(',')) : null;
const made = [], skipped = [];
for (const p of POSES) {
  if (SKIP.has(p.name) || (only && !only.has(p.name))) continue;
  const f = join(OUT, `${p.name}.png`);
  if (existsSync(f)) { skipped.push(p.name); continue; }      // never overwrites
  const r = await page.evaluate(([p, fm, m]) => cropPose(p, fm, m), [p, FOOT_MARGIN, MARGIN]);
  writeFileSync(f, Buffer.from(r.url.split(',')[1], 'base64'));
  made.push(p.name);
  console.log(`${p.name.padEnd(12)} ${r.w}x${r.h}${r.clipped ? '  CLIPPED at the canvas edge!' : ''}`);
}
if (skipped.length) console.log('already there, NOT overwritten:', skipped.join(', '));
if (made.length && !only) for (const [tag, bg, fg] of [['dark', '#1B1820', '#EEEEEE'], ['light', '#F3EBDC', '#2B2233']]) {
  const sheetPath = join(OUT, `_sheet_${tag}.jpg`);
  if (existsSync(sheetPath)) continue;
  const url = await page.evaluate(([bg, fg]) => window.sheet(bg, fg), [bg, fg]);
  writeFileSync(sheetPath, Buffer.from(url.split(',')[1], 'base64'));
}
await browser.close();
