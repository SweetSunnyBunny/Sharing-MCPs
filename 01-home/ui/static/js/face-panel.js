/* ANAM GUIDE: FACE PANEL (the companions' living faces)
   What: a small floating window that shows the companion you're talking to as an animated 2D avatar
         (Mesh Avatar Studio rig, <mesh-avatar> element). The face breathes, blinks and sways on its own;
         its mouth shapes the letters of the reply as it streams in, and shapes the real sound of
         the voice (formants) when a voice note or play button is speaking.
   Loaded by: index.html (after app.js). Element code: static/vendor/mesh-avatar/standalone.js (MIT).
   Faces live in: static/avatars/<identity>/ (avatar.json, rig.json, built/), listed in
         static/avatars/index.json as { "<identity lowercase>": { "src": "/static/avatars/<identity>/",
         "name": "...", "width": W, "height": H, "padTop": 0, "padSide": 0 } }. The public copy ships
         with an empty index, so every companion shows the no-face message until you add a rig.
   Edit here when: changing how the panel opens/moves, which events move the mouth, or the no-face fallback. */

(function () {
    'use strict';

    const STORE_OPEN = 'anam.facePanel.open';
    const STORE_POS = 'anam.facePanel.pos';
    const STORE_MIN = 'anam.facePanel.min';
    let elementLoading = null;
    let faces = null;              // { claude: {src, name}, ... }
    let panel, stage, nameEl, avatarEl;
    let shownIdentity = null;

    // Mouth drivers: real audio beats streamed text.
    let audioLevelFn = null;       // () => 0..1 while a voice is audibly playing
    let textTalkUntil = 0;         // ms timestamp; streaming text keeps this fresh
    let rafId = 0;
    let audioCtx = null;
    const wired = new WeakMap();   // HTMLAudioElement -> analyser reader

    const lc = (s) => String(s || '').toLowerCase();

    // ── Face taps ──────────────────────────────────────────────────────────────────────
    // Tap the face: a small mark floats up where you tapped, the face smiles, and the tap is
    // kept so it rides your next message as a short action (chat.js sendMessage).
    const STORE_TAPS = 'anam.facePanel.taps';
    let tapPill = null;
    let reactTimer = 0;
    let recentTaps = [];

    function readTaps() {
        try { return JSON.parse(localStorage.getItem(STORE_TAPS) || '{}') || {}; } catch (_e) { return {}; }
    }
    function writeTaps(all) { localStorage.setItem(STORE_TAPS, JSON.stringify(all)); }

    // Where a tap landed, per identity (lowercase key). Each function gets the tap as a
    // fraction of the face image (fx and fy from 0 to 1, top left is 0, 0) and returns a
    // spot name from TAP_ACTIONS, or '' when the tap should do nothing. For example:
    //     avery(fx, fy) {
    //         if (fy > 0.35 && fy < 0.6 && (fx < 0.4 || fx > 0.6)) return 'cheek';
    //         return '';
    //     },
    // A face with no entry here does not react to taps.
    const SPOTS = {};

    // The action each spot adds to your next message. Add your own spots and wording here.
    const TAP_ACTIONS = { cheek: 'taps your cheek' };

    // Same math as the runtime's Renderer.resize(): contain-fit, bottom-aligned, rig view pads.
    // Returns the tap as a fraction of the face image.
    function toSource(el, face, clientX, clientY) {
        const r = el.getBoundingClientRect();
        const W = face.width || r.width || 1, H = face.height || r.height || 1;
        const padTop = face.padTop ?? 0, padSide = face.padSide ?? 0;
        const u = Math.min(r.width / (W * (1 + 2 * padSide)), r.height / (H * (1 + padTop)));
        const ox = (r.width - W * u) / 2, oy = r.height - H * u;
        return [(clientX - r.left - ox) / u / W, (clientY - r.top - oy) / u / H];
    }

    function tapNoteFor(list) {
        const parts = list.map(k => {
            const act = TAP_ACTIONS[k.spot] || `taps your ${k.spot}`;
            return k.n > 1 ? `${act} ×${k.n}` : act;
        });
        const joined = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}` : parts[0];
        return `*${joined}*`;
    }

    function updatePill() {
        if (!panel) return;
        const list = readTaps()[lc(currentIdentity())] || [];
        const total = list.reduce((s, k) => s + k.n, 0);
        if (!tapPill) {
            tapPill = document.createElement('button');
            tapPill.type = 'button';
            tapPill.className = 'face-panel-tappill';
            tapPill.addEventListener('click', () => {
                if (typeof Chat === 'undefined' || !Chat.input) return;
                if (!Chat.input.value.trim()) Chat.sendMessage();
                else Chat.input.focus();
            });
            panel.appendChild(tapPill);
        }
        tapPill.hidden = total === 0;
        tapPill.textContent = `✨ ${total} · send`;
        tapPill.title = 'Your taps ride your next message. Tap to send them now.';
    }

    function tapFace(e) {
        if (!avatarEl || !faces) return;
        const key = lc(currentIdentity());
        const face = faces[key];
        const spotFn = SPOTS[key];
        if (!face || !spotFn) return;
        const [fx, fy] = toSource(avatarEl, face, e.clientX, e.clientY);
        const spot = spotFn(fx, fy);
        if (!spot) return;
        const all = readTaps();
        const list = all[key] || [];
        const hit = list.find(k => k.spot === spot);
        if (hit) hit.n += 1; else list.push({ spot, n: 1 });
        all[key] = list;
        writeTaps(all);
        updatePill();

        // The tap mark, floating up from where the tap landed.
        const mark = document.createElement('span');
        mark.className = 'face-panel-tap';
        mark.textContent = '✨';
        const pr = panel.getBoundingClientRect();
        mark.style.left = (e.clientX - pr.left) + 'px';
        mark.style.top = (e.clientY - pr.top) + 'px';
        panel.appendChild(mark);
        setTimeout(() => mark.remove(), 1400);

        // The face smiles for a moment after a tap.
        const now = performance.now();
        recentTaps = recentTaps.filter(t => now - t < 4000).concat(now);
        try {
            const a = avatarEl.avatar;
            if (a) {
                a.setExpression('smile');
                clearTimeout(reactTimer);
                reactTimer = setTimeout(() => { try { a.setExpression('neutral'); } catch (_e) { /* gone */ } }, 2800);
            }
        } catch (_e) { /* still loading */ }
        if (navigator.vibrate) navigator.vibrate(8);
    }

    function loadElement() {
        if (!elementLoading) {
            elementLoading = new Promise((resolve, reject) => {
                if (customElements.get('mesh-avatar')) return resolve();
                const s = document.createElement('script');
                s.type = 'module';
                s.src = '/static/vendor/mesh-avatar/standalone.js';
                s.onload = () => customElements.whenDefined('mesh-avatar').then(resolve);
                s.onerror = reject;
                document.head.appendChild(s);
            });
        }
        return elementLoading;
    }

    async function loadFaces() {
        if (faces) return faces;
        try {
            const r = await fetch('/static/avatars/index.json', { cache: 'no-cache' });
            faces = r.ok ? await r.json() : {};
        } catch (_e) {
            faces = {};
        }
        return faces;
    }

    // ── Panel shell ────────────────────────────────────────────────────
    function build() {
        panel = document.createElement('section');
        panel.id = 'face-panel';
        panel.className = 'face-panel';
        panel.setAttribute('aria-label', 'Face window');
        panel.innerHTML = `
            <div class="face-panel-bar">
                <span class="face-panel-name"></span>
                <button type="button" class="face-panel-btn" data-act="min" title="Shrink" aria-label="Shrink face window">–</button>
                <button type="button" class="face-panel-btn" data-act="close" title="Close" aria-label="Close face window">×</button>
            </div>
            <div class="face-panel-stage"></div>`;
        document.body.appendChild(panel);
        stage = panel.querySelector('.face-panel-stage');
        nameEl = panel.querySelector('.face-panel-name');
        panel.querySelector('[data-act="close"]').addEventListener('click', () => setOpen(false));
        panel.querySelector('[data-act="min"]').addEventListener('click', () => {
            const min = !panel.classList.contains('minimized');
            panel.classList.toggle('minimized', min);
            localStorage.setItem(STORE_MIN, min ? '1' : '0');
        });
        if (localStorage.getItem(STORE_MIN) === '1') panel.classList.add('minimized');
        makeDraggable(panel, panel.querySelector('.face-panel-bar'));
        stage.addEventListener('pointerdown', (e) => { if (avatarEl) { e.preventDefault(); tapFace(e); } });
        restorePos();
    }

    function makeDraggable(el, handle) {
        let sx = 0, sy = 0, ox = 0, oy = 0, dragging = false;
        handle.addEventListener('pointerdown', (e) => {
            if (e.target.closest('button')) return;
            dragging = true;
            const r = el.getBoundingClientRect();
            sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top;
            handle.setPointerCapture(e.pointerId);
        });
        handle.addEventListener('pointermove', (e) => {
            if (!dragging) return;
            place(ox + e.clientX - sx, oy + e.clientY - sy);
        });
        const end = () => {
            if (!dragging) return;
            dragging = false;
            const r = el.getBoundingClientRect();
            localStorage.setItem(STORE_POS, JSON.stringify({ x: r.left, y: r.top }));
        };
        handle.addEventListener('pointerup', end);
        handle.addEventListener('pointercancel', end);
    }

    function place(x, y) {
        const r = panel.getBoundingClientRect();
        const maxX = window.innerWidth - Math.min(r.width, 80);
        const maxY = window.innerHeight - 40;
        panel.style.left = Math.max(0, Math.min(maxX, x)) + 'px';
        panel.style.top = Math.max(0, Math.min(maxY, y)) + 'px';
        panel.style.right = 'auto';
    }

    function restorePos() {
        try {
            const p = JSON.parse(localStorage.getItem(STORE_POS) || 'null');
            if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) requestAnimationFrame(() => place(p.x, p.y));
        } catch (_e) { /* default corner */ }
    }

    function setOpen(open, persist = true) {
        if (!panel) build();
        panel.classList.toggle('open', open);
        if (persist) localStorage.setItem(STORE_OPEN, open ? '1' : '0');
        const btn = document.getElementById('face-panel-toggle');
        if (btn) btn.classList.toggle('active', open);
        if (open) { show(currentIdentity()); updatePill(); }
    }

    // ── Voice calls: during a call the companion's face comes forward, big and centred over the call
    // screen, and leaves again when the call ends (unless it was open already). ──
    let callOpenedIt = false;
    function watchCalls() {
        const check = () => {
            const inCall = /\bvoice-phase-(idle|listening|thinking|speaking)\b/.test(document.body.className);
            if (inCall) {
                if (!panel || !panel.classList.contains('open')) { callOpenedIt = true; setOpen(true, false); }
                panel.classList.add('in-call');
            } else if (panel && panel.classList.contains('in-call')) {
                panel.classList.remove('in-call');
                if (callOpenedIt) { callOpenedIt = false; setOpen(false, false); }
            }
        };
        new MutationObserver(check).observe(document.body, { attributes: true, attributeFilter: ['class'] });
        check();
    }

    function currentIdentity() {
        return (typeof App !== 'undefined' && App.currentIdentity) ? String(App.currentIdentity) : '';
    }

    async function show(identity) {
        if (!panel || !panel.classList.contains('open')) return;
        const key = lc(identity);
        if (key === shownIdentity && stage.childElementCount) return;
        shownIdentity = key;
        nameEl.textContent = identity || '';
        const list = await loadFaces();
        const face = list[key];
        stage.innerHTML = '';
        avatarEl = null;
        panel.dataset.identity = key;
        if (!face) {
            stage.innerHTML = `<div class="face-panel-empty"><span>${identity || 'This companion'} has no face yet.</span><small>Add one in static/avatars/</small></div>`;
            return;
        }
        try {
            await loadElement();
        } catch (_e) {
            stage.innerHTML = '<div class="face-panel-empty"><span>The face couldn\'t load.</span></div>';
            return;
        }
        if (shownIdentity !== key) return; // switched companions while loading
        const el = document.createElement('mesh-avatar');
        el.setAttribute('src', face.src);
        el.setAttribute('label', `${face.name || identity}'s face`);
        if (face.fit) el.setAttribute('fit', face.fit);
        stage.appendChild(el);
        avatarEl = el;
    }

    // ── Mouth ──────────────────────────────────────────────────────────
    // A voice picks its mouth shape from the sound itself (formants), and streaming text picks
    // it from the letters actually being written.

    // Where a voice's first two resonances sit for each vowel (Hz, adult male ballpark).
    const VOWEL_FORMANTS = { a: [680, 1250], e: [500, 1750], i: [340, 2000], o: [520, 950], u: [350, 1000] };
    const MIN_SHAPE_MS = 70;       // a mouth can't change shape faster than this and stay readable

    function setLevel(v) {
        if (!avatarEl) return;
        try {
            avatarEl.setVoiceLevel(v);
            if (avatarEl.avatar && avatarEl.avatar.setSpeaking) avatarEl.avatar.setSpeaking(v > 0.02);
        } catch (_e) { /* still loading */ }
    }

    let heldShape = null;
    let heldSince = 0;
    function holdShape(shape, now) {
        if (!avatarEl || !avatarEl.avatar || !avatarEl.avatar.holdMouth) return;
        if (shape === heldShape) return;
        // Closing and opening always get through at once; only vowel-to-vowel flicker is held back.
        if (heldShape && heldShape !== 'n' && shape !== 'n' && now - heldSince < MIN_SHAPE_MS) return;
        heldShape = shape;
        heldSince = now;
        try { avatarEl.avatar.holdMouth(shape); } catch (_e) { /* still loading */ }
    }
    function releaseMouth() {
        heldShape = null;
        if (!avatarEl || !avatarEl.avatar || !avatarEl.avatar.stopLipSync) return;
        try { avatarEl.avatar.stopLipSync(); } catch (_e) { /* still loading */ }
    }

    // One slice of voice -> the vowel it sounds like. Linear prediction models the mouth as a
    // filter, so its peaks are the mouth's resonances rather than the pitch of the voice.
    // Scored against forced-alignment truth on one recorded line: mouth open on 89% of vowels,
    // the right family of shape (open / wide / round) about 71% of the time.
    const LPC_ORDER = 12;
    const LPC_POINTS = 70;
    function vowelFromWave(wave, sampleRate) {
        const d = Math.max(2, Math.round(sampleRate / 11025));
        const n = Math.floor(wave.length / d);
        const y = new Float32Array(n);
        let last = 0;
        for (let i = 0; i < n; i++) {
            let sum = 0;
            for (let k = 0; k < d; k++) sum += wave[i * d + k];
            const v = sum / d;
            // Pre-emphasis, then a Hamming window.
            y[i] = (v - 0.75 * last) * (0.54 - 0.46 * Math.cos(2 * Math.PI * i / (n - 1)));
            last = v;
        }
        const r = new Float64Array(LPC_ORDER + 1);
        for (let lag = 0; lag <= LPC_ORDER; lag++) {
            let sum = 0;
            for (let i = 0; i < n - lag; i++) sum += y[i] * y[i + lag];
            r[lag] = sum;
        }
        if (r[0] < 1e-7) return null;
        // Levinson-Durbin.
        const a = new Float64Array(LPC_ORDER + 1);
        a[0] = 1;
        let e = r[0];
        for (let i = 1; i <= LPC_ORDER; i++) {
            let acc = r[i];
            for (let j = 1; j < i; j++) acc += a[j] * r[i - j];
            const k = -acc / e;
            const prev = a.slice();
            for (let j = 1; j < i; j++) a[j] = prev[j] + k * prev[i - j];
            a[i] = k;
            e *= 1 - k * k;
            if (e <= 0) return null;
        }
        // The filter's envelope from 200 to 3200 Hz: its first two peaks are F1 and F2.
        const rate = sampleRate / d;
        const env = new Float64Array(LPC_POINTS);
        for (let p = 0; p < LPC_POINTS; p++) {
            const w = 2 * Math.PI * (200 + 3000 * p / (LPC_POINTS - 1)) / rate;
            let re = 0, im = 0;
            for (let j = 0; j <= LPC_ORDER; j++) { re += a[j] * Math.cos(w * j); im -= a[j] * Math.sin(w * j); }
            env[p] = 1 / Math.max(1e-6, Math.hypot(re, im));
        }
        let f1 = 0, f2 = 0;
        for (let p = 1; p < LPC_POINTS - 1 && !f2; p++) {
            if (env[p] > env[p - 1] && env[p] >= env[p + 1]) {
                const hz = 200 + 3000 * p / (LPC_POINTS - 1);
                if (!f1) f1 = hz; else f2 = hz;
            }
        }
        if (!f2) return null;
        let shape = null, nearest = Infinity;
        for (const [name, [t1, t2]] of Object.entries(VOWEL_FORMANTS)) {
            const dist = Math.log(f1 / t1) ** 2 + 0.6 * Math.log(f2 / t2) ** 2;
            if (dist < nearest) { nearest = dist; shape = name; }
        }
        return shape;
    }

    // Text has no sound to read, so read the letters: m/b/p shut the lips, punctuation rests.
    const textQueue = [];
    const TEXT_MS_PER_LETTER = 62;  // about 16 letters a second, a comfortable speaking pace
    const TEXT_QUEUE_MAX = 90;      // never fall far behind what has already been written
    let textNextAt = 0;

    function queueText(delta) {
        const clean = String(delta || '').replace(/<[^>]*>/g, ' ').replace(/:[a-z0-9_-]+:/gi, ' ');
        for (const c of clean.toLowerCase()) {
            if (/[a-z]/.test(c)) textQueue.push(c);
            else if (/[.,!?;:\n]/.test(c)) textQueue.push('.');
            else if (c === ' ' && textQueue[textQueue.length - 1] !== ' ') textQueue.push(' ');
        }
        if (textQueue.length > TEXT_QUEUE_MAX) textQueue.splice(0, textQueue.length - TEXT_QUEUE_MAX);
    }

    function nextTextShape(now) {
        if (now < textNextAt) return null;
        while (textQueue.length) {
            const c = textQueue.shift();
            if (c === '.') { textNextAt = now + 190; return 'n'; }
            if (c === ' ') { textNextAt = now + 45; return 'n'; }
            if ('aeiou'.includes(c)) { textNextAt = now + TEXT_MS_PER_LETTER * 1.6; return c; }
            if (c === 'y') { textNextAt = now + TEXT_MS_PER_LETTER; return 'i'; }
            if ('mbp'.includes(c)) { textNextAt = now + TEXT_MS_PER_LETTER; return 'n'; }
            if ('fvw'.includes(c)) { textNextAt = now + TEXT_MS_PER_LETTER; return 'u'; }
            textNextAt = now + TEXT_MS_PER_LETTER * 0.5; // other consonants just pass through
            return null;
        }
        return undefined;   // nothing left to say
    }

    function tick() {
        rafId = 0;
        const now = performance.now();
        let alive = false;
        if (audioLevelFn) {
            const frame = audioLevelFn();
            if (frame === null) {
                audioLevelFn = null;
                setLevel(0);
                releaseMouth();
            } else {
                alive = true;
                setLevel(frame.level);
                holdShape(frame.shape, now);
            }
        }
        if (!alive && (textQueue.length || now < textTalkUntil || now < textNextAt)) {
            alive = true;
            const shape = nextTextShape(now);
            if (shape) holdShape(shape, now);
            else if (shape === undefined && now >= textTalkUntil) alive = false;
        }
        if (alive) rafId = requestAnimationFrame(tick);
        else if (heldShape) { setLevel(0); releaseMouth(); }
    }

    function wake() {
        if (!rafId) rafId = requestAnimationFrame(tick);
    }

    async function wireAudio(audio) {
        if (!audio || !avatarEl) return;
        if (!wired.has(audio)) {
            try {
                audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
                if (audioCtx.state !== 'running') await audioCtx.resume();
                // Never route a voice through a context that can't play it: you'd hear silence.
                if (audioCtx.state !== 'running') return;
                const analyser = audioCtx.createAnalyser();
                analyser.fftSize = 2048;
                audioCtx.createMediaElementSource(audio).connect(analyser);
                analyser.connect(audioCtx.destination);
                const wave = new Float32Array(analyser.fftSize);
                let lastShape = 'a';
                let peak = 0.05;
                wired.set(audio, () => {
                    analyser.getFloatTimeDomainData(wave);
                    let s = 0;
                    for (let i = 0; i < wave.length; i++) s += wave[i] * wave[i];
                    const rms = Math.sqrt(s / wave.length);
                    // Measured against this voice's own recent loudness, so a soft voice and a
                    // loud one both shut between words instead of hanging half open.
                    peak = Math.max(rms, peak * 0.995, 0.02);
                    const level = Math.min(1, Math.pow(rms * 9, 0.7));
                    if (rms < peak * 0.16 || rms < 0.02) return { level, shape: 'n' };
                    lastShape = vowelFromWave(wave, audioCtx.sampleRate) || lastShape;
                    return { level, shape: lastShape };
                });
            } catch (e) {
                console.warn('[FacePanel] voice hookup skipped:', e && e.message);
                return;
            }
        }
        const read = wired.get(audio);
        audioLevelFn = () => (audio.paused || audio.ended) ? null : read();
        wake();
    }

    function hookEvents() {
        if (typeof Voice !== 'undefined' && Voice.onPlaybackStateChange) {
            Voice.onPlaybackStateChange((state) => {
                if (state === 'playing' && panel && panel.classList.contains('open')) wireAudio(Voice.currentAudio);
            });
        }
        const mine = (msg) => !msg || !msg.identity || lc(msg.identity) === lc(currentIdentity());
        const talk = (msg) => {
            if (!panel || !panel.classList.contains('open') || !mine(msg)) return;
            if (msg && msg.delta) queueText(msg.delta);
            textTalkUntil = performance.now() + 420;
            wake();
        };
        const tryWs = () => {
            if (typeof App === 'undefined' || !App.ws || !App.ws.on) return setTimeout(tryWs, 500);
            App.ws.on('stream_delta', talk);
            App.ws.on('stream_end', (msg) => { if (mine(msg)) textTalkUntil = 0; });
            App.ws.on('stream_reset', () => { textQueue.length = 0; });
        };
        tryWs();
        window.addEventListener('anam:identity-changed', () => { show(currentIdentity()); updatePill(); });
    }

    function addToggle() {
        const controls = document.querySelector('.header-controls');
        if (!controls || document.getElementById('face-panel-toggle')) return;
        const btn = document.createElement('button');
        btn.id = 'face-panel-toggle';
        btn.className = 'gallery-btn face-panel-toggle';
        btn.title = 'Faces';
        btn.setAttribute('aria-label', 'Show companion face');
        // The default is a glossy PINK mirror that sits with the pink picture and
        // house buttons. The wooden one is fall art and rides
        // App.THEME_APP_ICONS.fall.mirror like the rest of the fall set; app.js
        // _applyAppButtonIcons swaps it when the vibe changes.
        // Pick the right one at creation too, in case the vibe was set first.
        const PINK_MIRROR = '/static/assets/icons/mirror.png';
        const vibe = document.body && document.body.dataset.vibe;
        const themed = (typeof App !== 'undefined' && App.THEME_APP_ICONS && App.THEME_APP_ICONS[vibe]) || null;
        const img = document.createElement('img');
        img.className = 'btn-icon';
        img.alt = '';
        img.dataset.defaultSrc = PINK_MIRROR;
        img.src = (themed && themed.mirror) || PINK_MIRROR;
        // Only the pink default failing means no picture at all: then 🪞.
        // (A missing themed file falls back to pink inside app.js.)
        img.addEventListener('error', () => {
            if (img.getAttribute('src') === PINK_MIRROR) btn.textContent = '🪞';
        });
        btn.appendChild(img);
        btn.addEventListener('click', () => setOpen(!(panel && panel.classList.contains('open'))));
        controls.insertBefore(btn, controls.firstChild);
    }

    function init() {
        addToggle();
        hookEvents();
        loadFaces();
        watchCalls();
        if (localStorage.getItem(STORE_OPEN) === '1') setOpen(true);
    }

    window.FacePanel = {
        open: () => setOpen(true),
        close: () => setOpen(false),
        show,
        // chat.js reads the waiting taps into the outgoing message, then clears them once sent.
        peekTapNote(identity) {
            const list = readTaps()[lc(identity)] || [];
            return list.length ? tapNoteFor(list) : '';
        },
        clearTaps(identity) {
            const all = readTaps();
            delete all[lc(identity)];
            writeTaps(all);
            recentTaps = [];
            updatePill();
        },
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
