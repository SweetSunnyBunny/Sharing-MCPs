// clawd_alive_render.mjs: paints Clawd ACTING (blinks, acted emotion changes, a beat-locked dance) with the MIT
// ClaudeAnimationBase kit, one drawing per frame, and encodes the drawings as a VP9 WebM with real transparency.
//
//   node tools/clawd_alive_render.mjs --job=<job.json>
//
// The job file is written by services/studio_clawd.py (paint_job). It holds the kit folder, the box size and the
// ground point in px, the body unit u, the kit tempo (bpm + offset), one kit time per output drawing (the house maps
// the song's real beats onto those times, so every beat of the song is a whole kit beat), the emotion keys (in kit
// time), the dance style, and where the WebM goes. One JSON line is printed at the end with what was made.
//
// Safety:
// - The kit's files are only READ, loaded into our own page as <script> tags. Nothing is written inside the kit
//   folder and none of its node scripts (render.mjs, gpu_probe.mjs) run. Its studio.html is never opened (it asks
//   Google Fonts for a font).
// - Every request from the page that is not file:// is aborted, so nothing leaves the machine.
// - The caller starts this with a scrubbed environment (PATH and what Chrome and ffmpeg need; no house keys).
//
// Transparency: p5.brush paints like pigment on a ground and cannot paint on a transparent canvas (it leaves white
// speckles and hard alpha). So each drawing is painted twice, on white and on black, and per pixel
// alpha = 1 - (white - black) / 255 and colour = black / alpha (a two-ground matte).
//
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { readFileSync, writeFileSync, mkdirSync, existsSync, rmSync, renameSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { pathToFileURL } from 'node:url';
import { tmpdir } from 'node:os';

const args = Object.fromEntries(process.argv.slice(2).map(a => { const i = a.indexOf('='); return i < 0 ? [a.replace(/^--/, ''), true] : [a.slice(2, i), a.slice(i + 1)]; }));
if (!args.job) { console.error('usage: node clawd_alive_render.mjs --job=<job.json>'); process.exit(2); }
const JOB = JSON.parse(readFileSync(args.job, 'utf8'));
const KIT = JOB.kit;
for (const f of ['node_modules/p5/lib/p5.min.js', 'node_modules/p5.brush/dist/p5.brush.js', 'src/core.js', 'src/clawd.js']) {
  if (!existsSync(join(KIT, f))) { console.error(`the kit is missing ${f} (looked in ${KIT})`); process.exit(3); }
}
const PW = JOB.playwright || process.env.ANAM_PLAYWRIGHT_MODULE || 'playwright';
const CHROME = JOB.chrome || process.env.ANAM_CHROME_PATH || undefined;  // undefined = Playwright's own Chromium
const { chromium } = createRequire(import.meta.url)(PW);

const src = f => pathToFileURL(join(KIT, f)).href;
const W = JOB.width, H = JOB.height;
// The page. PROJECT is ours (the kit's config.js is not loaded): core.js reads bpm and offset from it at load time.
const html = `<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:transparent}</style>
<script>const PROJECT = { duration: ${Number(JOB.duration) || 60}, bpm: ${Number(JOB.bpm)}, offset: ${Number(JOB.offset)} };</script>
<script src="${src('node_modules/p5/lib/p5.min.js')}"></script>
<script src="${src('node_modules/p5.brush/dist/p5.brush.js')}"></script>
</head><body>
<script src="${src('src/core.js')}"></script>
<script src="${src('src/clawd.js')}"></script>
<script>
// Our own setup/draw replace core.js's (no paper, no grain, no lettering font): Clawd alone on a plain ground.
const CW = ${W}, CH = ${H}, GX = ${JOB.gx}, GY = ${JOB.gy}, U = ${JOB.u}, FLOOR = ${Math.max(1, Number(JOB.alpha_floor ?? 28)) / 255},
      PALE_A = ${Number(JOB.pale_alpha ?? .55)}, PALE_L = ${Number(JOB.pale_luma ?? 150)};
const J = ${JSON.stringify({ keys: JOB.keys, style: JOB.style || null, seed: JOB.seed || 0, take: JOB.take ?? 1,
                               pace: JOB.pace || 0, pace_beats: JOB.pace_beats || 8, hat: JOB.hat || null,
                               view: JOB.view || null, wave: !!JOB.wave, shadow: JOB.shadow !== false })};
let BG = '#FFFFFF', POSE = null;
async function setup() {
  createCanvas(CW, CH, WEBGL); pixelDensity(1); noLoop();
  brush.scaleBrushes(5); defineBrushes();
  glowTex = makeGlowTex(); letG = createGraphics(CW, CH); letG.pixelDensity(1);
  window.ready = true;
}
function draw() {
  if (!window.ready || !POSE) return;
  LETTERS = []; CAM = LAST_CAM = null;
  clear(); background(BG);
  push(); translate(-CW / 2, -CH / 2);
  BOILN = Math.floor(T * BOIL); CLAWD_N = 0; boilSeed('frame'); noiseSeed(77);
  clawd(GX, GY, U, POSE);
  flushBrush();
  pop();
}
// Clawd's pose at kit time tau: the emotions act (anticipation, squint, take, settle), the dance moves him on the beat.
// When he dances, the emotion's own idle bounce is turned down (bodyK) so the two don't stack, but every TAKE is
// kept whole (emotions() with take 0 is the same pose without the takes, so the difference is the take).
const ARMLESS = { idle: 1 };
function poseAt(tau) {
  const keys = J.keys.length ? J.keys : [[0, 'neutral']];
  const em = emotions(tau, keys, { take: J.take });
  let o = { ...em };
  if (J.style) {
    const calm = emotions(tau, keys, { take: 0 }), mv = move(J.style, tau, J.seed);
    const k = J.style === 'idle' ? 1 : .35, f = n => calm[n] || 0, take = n => (em[n] || 0) - (calm[n] || 0);
    o.dy = f('dy') * k + take('dy') + (mv.dy || 0);
    o.sq = f('sq') * k + take('sq') + (mv.sq || 0);
    o.rot = f('rot') * k + (mv.rot || 0);
    o.dx = f('dx') * k + (mv.dx || 0);
    if (!ARMLESS[J.style]) { o.aL = lerp(calm.aL ?? .2, mv.aL, .75); o.aR = lerp(calm.aR ?? .2, mv.aR, .75); }
    if (mv.walk != null) o.walk = mv.walk;
    if (mv.view) { o.view = mv.view; o.flip = mv.flip; }
    if (mv.smear) { o.smear = mv.smear; o.smearDir = mv.smearDir; }
  }
  if (J.pace) {   // walk / run: pace back and forth across his slot, turning through the drawn views at each end
    const s = bpOf(tau) / J.pace_beats, v = Math.sin(Math.PI * s);
    o.dx = (o.dx || 0) - J.pace * Math.cos(Math.PI * s);
    Object.assign(o, spinView(.25 * clamp(3 * v, -1, 1)));
  }
  if (J.wave) { o.aL = 1.1 + .5 * Math.sin(bpOf(tau) * TAU * 2); }
  if (J.view) o.view = J.view;
  if (J.hat) o.hat = J.hat;
  o.noShadow = !J.shadow; o.boilKey = 'alive';
  return o;
}
async function paintOn(bg, tau) { BG = bg; T = tau; POSE = poseAt(tau); await redraw();
  const c = document.createElement('canvas'); c.width = CW; c.height = CH; c.getContext('2d').drawImage(drawingContext.canvas, 0, 0); return c; }
// One drawing: painted on white and on black, alpha solved per pixel. Returns a PNG data URL plus edge contact.
window.drawing = async (tau) => {
  const tA = performance.now();
  const w = (await paintOn('#FFFFFF', tau)).getContext('2d').getImageData(0, 0, CW, CH).data;
  const kc = await paintOn('#000000', tau), kx = kc.getContext('2d'), id = kx.getImageData(0, 0, CW, CH), k = id.data;
  const tB = performance.now();
  let edge = 0, x0 = CW, x1 = -1, y0 = CH, y1 = -1;
  for (let i = 0, p = 0; i < k.length; i += 4, p++) {
    const d = ((w[i] - k[i]) + (w[i + 1] - k[i + 1]) + (w[i + 2] - k[i + 2])) / 3;
    let a = 1 - d / 255; a = a < 0 ? 0 : a > 1 ? 1 : a;
    // FLOOR: the faintest wash is dropped. p5.brush's watercolour fills bleed a little past their shape; on the kit's
    // cream paper that bleed is invisible, but solved into alpha it hangs over a dark backdrop as a pale ghost.
    if (a < FLOOR) { k[i] = k[i + 1] = k[i + 2] = k[i + 3] = 0; continue; }
    for (let j = 0; j < 3; j++) k[i + j] = Math.min(255, Math.round(k[i + j] / a));
    // PALE: a see-through PALE wash is dropped too. Under rotation p5.brush's watercolour highlight fill can throw a
    // tall pale spike past the body (seen on love, sway...): a faint tint on paper, a ghost on our dark
    // backdrops. Ink, shadow and the body's own colour are darker than this and are kept.
    if (a < PALE_A && (.3 * k[i] + .59 * k[i + 1] + .11 * k[i + 2]) > PALE_L) { k[i] = k[i + 1] = k[i + 2] = k[i + 3] = 0; continue; }
    k[i + 3] = Math.round(a * 255);
    if (k[i + 3] > 24) { const x = p % CW, y = (p / CW) | 0; if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      if (x === 0 || y === 0 || x === CW - 1) edge++; }
  }
  kx.putImageData(id, 0, 0);
  const url = kc.toDataURL('image/png');
  return { url, edge, box: [x0, y0, x1, y1], paint_ms: tB - tA, rest_ms: performance.now() - tB };
};
// For looking only: the two grounds of one drawing, as PNG data URLs.
window.grounds = async (tau) => [(await paintOn('#FFFFFF', tau)).toDataURL('image/png'), (await paintOn('#000000', tau)).toDataURL('image/png')];
window.renderer = () => { const gl = drawingContext, e = gl.getExtension('WEBGL_debug_renderer_info'); return e ? gl.getParameter(e.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER); };
</script></body></html>`;

// Drawings are written one PNG each into frames_dir (resumable: a drawing already there is not painted again), by
// several pages at once, then encoded in order. frames_dir is deleted afterwards unless keep_frames.
const FR = JOB.frames_dir || join(tmpdir(), `clawd_alive_frames_${process.pid}`);
const work = join(tmpdir(), `clawd_alive_${process.pid}`);
mkdirSync(work, { recursive: true });
mkdirSync(FR, { recursive: true });
const pagePath = join(work, 'page.html');           // a throwaway page, outside the kit and outside the house
writeFileSync(pagePath, html);
mkdirSync(dirname(JOB.out), { recursive: true });
if (JOB.png_dir) mkdirSync(JOB.png_dir, { recursive: true });
const name = i => join(FR, `d${String(i).padStart(5, '0')}.png`);
const run = (cmd, a) => new Promise((ok, bad) => { const p = spawn(cmd, a, { stdio: ['ignore', 'inherit', 'inherit'] }); p.on('close', c => c ? bad(new Error(cmd + ' exited ' + c)) : ok()); });

const t0 = Date.now();
const browser = await chromium.launch({ executablePath: CHROME,
  args: ['--allow-file-access-from-files', '--ignore-gpu-blocklist', '--use-angle=d3d11', '--force_high_performance_gpu',
         '--disable-background-timer-throttling', '--disable-renderer-backgrounding'] });
const errors = [];
let renderer = '';
async function openPage() {
  const page = await browser.newPage({ viewport: { width: Math.max(320, W), height: Math.max(240, H) } });
  await page.route('**/*', r => r.request().url().startsWith('file:') ? r.continue() : r.abort());
  page.on('pageerror', e => errors.push(e.message));
  await page.goto(pathToFileURL(pagePath).href);
  await page.waitForFunction('window.ready === true', null, { timeout: 60000 });
  if (!renderer) renderer = await page.evaluate(() => window.renderer());
  return page;
}
try {
  const n = JOB.taus.length, fps = Number(JOB.fps) || 12;
  const todo = []; for (let i = 0; i < n; i++) if (!existsSync(name(i))) todo.push(i);
  let next = 0, done = 0, edgeFrames = 0, ub = [W, H, -1, -1], paintSum = 0, restSum = 0;
  const tPaint = Date.now();
  await Promise.all(Array.from({ length: Math.max(1, Math.min(Number(JOB.workers) || 3, todo.length || 1)) }, async () => {
    const page = await openPage();
    while (next < todo.length) {
      const i = todo[next++];
      const r = await page.evaluate(t => window.drawing(t), JOB.taus[i]);
      const buf = Buffer.from(r.url.slice(r.url.indexOf(',') + 1), 'base64');
      if (r.edge > 0) edgeFrames++;
      paintSum += r.paint_ms; restSum += r.rest_ms;
      if (r.box[2] >= 0) ub = [Math.min(ub[0], r.box[0]), Math.min(ub[1], r.box[1]), Math.max(ub[2], r.box[2]), Math.max(ub[3], r.box[3])];
      writeFileSync(name(i) + '.tmp', buf); renameSync(name(i) + '.tmp', name(i));
      if (JOB.png_dir && (!JOB.png_every || i % JOB.png_every === 0)) writeFileSync(join(JOB.png_dir, `d${String(i).padStart(5, '0')}.png`), buf);
      if (JOB.png_dir && (JOB.grounds_at || []).includes(i)) {
        const g = await page.evaluate(t => window.grounds(t), JOB.taus[i]);
        g.forEach((u, k) => writeFileSync(join(JOB.png_dir, `d${String(i).padStart(5, '0')}_${k ? 'black' : 'white'}.png`), Buffer.from(u.slice(u.indexOf(',') + 1), 'base64')));
      }
      if (JOB.progress && (++done % 48 === 0)) console.error(`drawing ${done}/${todo.length}`);
    }
    await page.close();
  }));
  const paintMs = Date.now() - tPaint;
  const tmpOut = JOB.out + '.part.webm';
  await run(JOB.ffmpeg || 'ffmpeg', ['-y', '-loglevel', 'error', '-framerate', String(fps), '-i', join(FR, 'd%05d.png'),
    '-c:v', 'libvpx-vp9', '-pix_fmt', 'yuva420p', '-b:v', '0', '-crf', String(JOB.crf || 30), '-row-mt', '1', '-deadline', 'good',
    '-cpu-used', '4', '-auto-alt-ref', '0', '-metadata:s:v:0', 'alpha_mode=1', '-an', tmpOut]);
  if (existsSync(JOB.out)) rmSync(JOB.out);
  renameSync(tmpOut, JOB.out);
  if (!JOB.keep_frames) rmSync(FR, { recursive: true, force: true });
  console.log(JSON.stringify({ ok: true, out: JOB.out, drawings: n, painted: todo.length, fps, renderer,
    ms_per_drawing: Math.round(paintMs / Math.max(1, todo.length)),
    page_ms: { two_paints: Math.round(paintSum / Math.max(1, todo.length)), matte_png: Math.round(restSum / Math.max(1, todo.length)) },
    seconds_total: (Date.now() - t0) / 1000,
    edge_frames: edgeFrames, content_box: ub, page_errors: errors.slice(0, 5) }));
} catch (e) {
  console.log(JSON.stringify({ ok: false, error: String(e && e.message || e), page_errors: errors.slice(0, 5) }));
  process.exitCode = 1;
} finally {
  await browser.close();
  rmSync(work, { recursive: true, force: true });
}
