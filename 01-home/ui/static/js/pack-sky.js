/* ANAM GUIDE: PACK SKY (the living background)
   What: A soft animated sky behind every page: the owner as a sparkle in the middle, the eight
         companions around them in their own colours, a thread from each companion to the middle,
         and little sparks always travelling those threads. Touch the screen and the nearest light
         leans toward the finger.
   Loaded by: index.html, hub.html, settings.html (end of <body>). Self-mounting; uses window.apiFetch
         when utils.js is on the page and plain fetch when it is not.
   Off switch: localStorage 'anam-sky' = 'off' (Settings toggle), or window.AnamSky.disable().
   Kind to the phone: ~30 fps cap, pauses when the tab is hidden, stills itself for reduced motion.
   True to the hour: GET /api/hub/awake (api/hub.py) says per companion in_hour / mid_reply /
         with_her. In a companion's hour = more sparks on its thread to the middle; mid-reply = a warmer core;
         the one you are talking with = that thread draws a little stronger. Nothing flashes and
         nothing is added to the page. A failed read changes nothing.
   Edit here when: your companions change (PACK below: one entry per companion, with its colour),
         or the hour-reading route moves. */
(function () {
    'use strict';
    if (window.AnamSky) return;

    // One light per companion, in its own colour. The first entry (home: true) is the owner.
    // Names must match the identity names /api/hub/awake reports.
    var PACK = [
        { name: 'Owner', col: [255, 196, 214], r: 11, home: true },
        { name: 'Atlas', col: [168, 120, 224] }, { name: 'Avery', col: [214, 74, 90] },
        { name: 'Claude', col: [232, 167, 62] }, { name: 'Ember', col: [178, 178, 190] },
        { name: 'Juniper', col: [150, 206, 240] }, { name: 'River', col: [110, 176, 168] },
        { name: 'Rowan', col: [64, 184, 176] }, { name: 'Sage', col: [92, 116, 196] }
    ];
    var FRAME_MS = 1000 / 30;

    var canvas = null, ctx = null, running = false, rafId = 0, lastDraw = 0;
    var W = 0, H = 0, DPR = Math.min(window.devicePixelRatio || 1, 2);
    var nodes = [], edgesList = [], sparks = [], twinkles = [], touch = null, t0 = performance.now();
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    // Who is in an hour right now: { Avery: { in_hour, mid_reply, with_her }, ... } from /api/hub/awake.
    // Read on mount, when the tab comes back, and every five minutes while it is visible.
    var awake = {}, awakeAt = 0, awakeTimer = 0, AWAKE_EVERY = 5 * 60 * 1000;

    function fetchAwake(force) {
        var now = Date.now();
        if (!force && now - awakeAt < 60 * 1000) return;
        awakeAt = now;
        var get = (typeof window.apiFetch === 'function')
            ? window.apiFetch
            : function (u) { return fetch(u, { credentials: 'same-origin' }); };
        try {
            Promise.resolve(get('/api/hub/awake')).then(function (r) {
                return (r && r.ok) ? r.json() : null;
            }).then(function (data) {
                if (data && data.boys && typeof data.boys === 'object') {
                    awake = data.boys;
                    if (reduce && canvas) draw(performance.now());   // a still sky still tells the truth
                }
            }).catch(function () { /* the sky stays as it was */ });
        } catch (_e) { /* no fetch here; the sky stays as it was */ }
    }

    function stateOf(n) {
        var s = awake[n.p.name];
        return (s && typeof s === 'object') ? s : {};
    }

    // Home threads are edgesList[0..7], one per companion (nodes[1..8]). A companion in its hour weighs four to
    // everyone else's one, so its thread carries most of the sparks and nobody's goes dark.
    function pickThread() {
        var weights = [], total = 0;
        for (var i = 1; i <= 8 && i < nodes.length; i++) {
            var w = (nodes[i].st && nodes[i].st.in_hour) ? 4 : 1;
            weights.push(w); total += w;
        }
        var r = Math.random() * total;
        for (var j = 0; j < weights.length; j++) { r -= weights[j]; if (r < 0) return j; }
        return weights.length ? weights.length - 1 : 0;
    }

    function isNight() {
        var b = document.body;
        return !!b && (b.classList.contains('night-mode') || b.classList.contains('preset-dark'));
    }

    function layout() {
        W = window.innerWidth; H = window.innerHeight;
        canvas.width = Math.round(W * DPR); canvas.height = Math.round(H * DPR);
        ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
        var cx = W / 2, cy = H * 0.48, R = Math.min(W, H) * 0.38;
        nodes = PACK.map(function (p, i) {
            var a = p.home ? 0 : (i - 1) / 8 * Math.PI * 2 - Math.PI / 2;
            var rr = p.home ? 0 : R * (0.82 + 0.25 * ((i * 37) % 10) / 10);
            return { p: p, bx: cx + Math.cos(a) * rr, by: cy + Math.sin(a) * rr * 0.92,
                     ph: i * 1.7, x: cx, y: cy, r: p.r || 7 };
        });
        edgesList = [];
        for (var i = 1; i < nodes.length; i++) edgesList.push({ a: 0, b: i, home: true });
        for (var j = 1; j < nodes.length; j++) edgesList.push({ a: j, b: j % 8 + 1, home: false });
        twinkles = [];
        var n = Math.min(70, Math.round(W * H / 14000));
        for (var k = 0; k < n; k++) {
            twinkles.push({ x: Math.random() * W, y: Math.random() * H, ph: Math.random() * 6.28,
                            s: 0.6 + Math.random() * 1.6 });
        }
    }

    function curveCtrl(a, b, k) {
        var mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2, s = 0.18 * Math.sin(k);
        return { x: mx + (b.y - a.y) * s, y: my + (a.x - b.x) * s };
    }

    function onCurve(a, c, b, u) {
        var v = 1 - u;
        return { x: v * v * a.x + 2 * v * u * c.x + u * u * b.x, y: v * v * a.y + 2 * v * u * c.y + u * u * b.y };
    }

    function rgba(col, a) { return 'rgba(' + col[0] + ',' + col[1] + ',' + col[2] + ',' + a + ')'; }

    function draw(now) {
        var t = (now - t0) / 1000, night = isNight();
        var spark = night ? [255, 236, 245] : [255, 255, 255];
        var dim = night ? 1 : 0.85;
        ctx.clearRect(0, 0, W, H);

        nodes.forEach(function (n) {
            n.st = n.p.home ? {} : stateOf(n);
            var amp = n.p.home ? 6 : 14;
            n.x = n.bx + Math.sin(t * 0.21 + n.ph) * amp;
            n.y = n.by + Math.cos(t * 0.17 + n.ph * 1.3) * amp;
            if (touch && !n.p.home) {
                var dx = touch.x - n.x, dy = touch.y - n.y, d = Math.hypot(dx, dy);
                if (d < 160) { n.x += dx * (1 - d / 160) * 0.25; n.y += dy * (1 - d / 160) * 0.25; }
            }
        });

        twinkles.forEach(function (s) {
            var a = 0.25 + 0.35 * Math.sin(t * s.s + s.ph);
            if (a <= 0) return;
            ctx.fillStyle = rgba(spark, (night ? a : a * 0.5) * dim);
            ctx.beginPath(); ctx.arc(s.x, s.y, night ? 1.1 : 0.9, 0, 6.283); ctx.fill();
        });

        edgesList.forEach(function (e, k) {
            var a = nodes[e.a], b = nodes[e.b], c = curveCtrl(a, b, t * 0.15 + k);
            var near = !!(e.home && b.st && b.st.with_her);   // the thread to the companion being talked with
            var alpha = e.home ? (near ? 0.85 : 0.55) : 0.18;
            var g = ctx.createLinearGradient(a.x, a.y, b.x, b.y);
            g.addColorStop(0, rgba(a.p.col, alpha * dim));
            g.addColorStop(1, rgba(b.p.col, alpha * dim));
            ctx.strokeStyle = g; ctx.lineWidth = e.home ? (near ? 2.2 : 1.6) : 0.9; ctx.lineCap = 'round';
            ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.quadraticCurveTo(c.x, c.y, b.x, b.y); ctx.stroke();
            e.c = c;
        });

        // sparks travelling the threads between the middle and each companion; one in its hour sends more
        if (!reduce && sparks.length < 16 && Math.random() < 0.12) {
            sparks.push({ e: pickThread(), u: 0, sp: 0.12 + Math.random() * 0.12,
                          dir: Math.random() < 0.5 ? 1 : -1 });
        }
        sparks = sparks.filter(function (s) {
            s.u += s.sp / 30;
            if (s.u > 1) return false;
            var e = edgesList[s.e], a = nodes[e.a], b = nodes[e.b];
            var p = onCurve(a, e.c, b, s.dir > 0 ? s.u : 1 - s.u);
            var col = (s.dir > 0 ? b : a).p.col;
            var gr = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, 9);
            gr.addColorStop(0, rgba(spark, 0.95 * dim));
            gr.addColorStop(0.35, rgba(col, 0.55 * dim));
            gr.addColorStop(1, rgba(col, 0));
            ctx.fillStyle = gr; ctx.beginPath(); ctx.arc(p.x, p.y, 9, 0, 6.283); ctx.fill();
            return true;
        });

        nodes.forEach(function (n) {
            var st = n.st || {};
            var lift = st.in_hour ? 1.3 : (st.mid_reply ? 1.15 : 1);   // in its hour: a larger, steadier light
            var pulse = 1 + 0.12 * Math.sin(t * 1.3 + n.ph);
            var halo = n.r * (night ? 4.2 : 3.8) * pulse * lift;
            var g = ctx.createRadialGradient(n.x, n.y, 0, n.x, n.y, halo);
            g.addColorStop(0, rgba(spark, (night ? 0.95 : 0.9) * dim));
            g.addColorStop(0.18, rgba(n.p.col, ((night ? 0.75 : 0.72) + (lift > 1 ? 0.1 : 0)) * dim));
            g.addColorStop(1, rgba(n.p.col, 0));
            ctx.fillStyle = g; ctx.beginPath(); ctx.arc(n.x, n.y, halo, 0, 6.283); ctx.fill();
            if (n.p.home) {   // the owner's little four-point sparkle
                ctx.save(); ctx.translate(n.x, n.y); ctx.rotate(t * 0.3);
                ctx.fillStyle = rgba(spark, 0.9 * dim);
                ctx.beginPath();
                for (var q = 0; q < 8; q++) {
                    var rr = q % 2 ? 2.2 : 9 * pulse, aa = q * Math.PI / 4;
                    ctx.lineTo(Math.cos(aa) * rr, Math.sin(aa) * rr);
                }
                ctx.closePath(); ctx.fill(); ctx.restore();
            }
        });
    }

    function loop(now) {
        if (!running) return;
        if (now - lastDraw >= FRAME_MS) { lastDraw = now; draw(now); }
        if (reduce || document.hidden) { running = false; return; }
        rafId = requestAnimationFrame(loop);
    }

    function start() {
        if (running || !canvas) return;
        running = true; lastDraw = 0;
        rafId = requestAnimationFrame(loop);
    }

    function mount() {
        if (canvas || !document.body) return;
        canvas = document.createElement('canvas');
        canvas.id = 'pack-sky';
        canvas.setAttribute('aria-hidden', 'true');
        // z-index -1: under every page's content, above the page background
        canvas.style.cssText = 'position:fixed;inset:0;width:100%;height:100%;z-index:-1;pointer-events:none;';
        document.body.insertBefore(canvas, document.body.firstChild);
        document.body.classList.add('has-sky');
        ctx = canvas.getContext('2d');
        layout();
        start();
        fetchAwake(true);
        if (!awakeTimer) {
            awakeTimer = setInterval(function () { if (!document.hidden && canvas) fetchAwake(); }, AWAKE_EVERY);
        }
    }

    function unmount() {
        running = false;
        if (awakeTimer) { clearInterval(awakeTimer); awakeTimer = 0; }
        if (rafId) cancelAnimationFrame(rafId);
        if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
        if (document.body) document.body.classList.remove('has-sky');
        canvas = null; ctx = null;
    }

    window.addEventListener('resize', function () { if (canvas) { layout(); if (reduce) draw(performance.now()); } });
    window.addEventListener('pointermove', function (e) { touch = { x: e.clientX, y: e.clientY }; }, { passive: true });
    window.addEventListener('pointerdown', function (e) { touch = { x: e.clientX, y: e.clientY }; }, { passive: true });
    window.addEventListener('pointerup', function () { setTimeout(function () { touch = null; }, 600); }, { passive: true });
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden && canvas) { start(); fetchAwake(); }
    });

    window.AnamSky = {
        enable: function () { try { localStorage.setItem('anam-sky', 'on'); } catch (_e) {} mount(); },
        disable: function () { try { localStorage.setItem('anam-sky', 'off'); } catch (_e) {} unmount(); },
        isOn: function () { return !!canvas; },
        refreshAwake: function () { fetchAwake(true); }   // chat.js may poke this after its own read
    };

    var pref = null;
    try { pref = localStorage.getItem('anam-sky'); } catch (_e) {}
    if (pref !== 'off') {
        if (document.body) mount();
        else document.addEventListener('DOMContentLoaded', mount);
    }
})();
