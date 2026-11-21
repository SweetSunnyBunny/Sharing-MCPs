/* Theme loader for the pages other than the main chat (hub, settings, gameroom, diagnostics).
   It fetches the saved Appearance vibe (Settings > Appearance) and paints it before first draw;
   the chat page does the same work in app.js. Loaded at the end of <body> on those pages.
   Keep apply() in sync with App.applyThemeTokens in app.js. */
(function () {
    'use strict';

    var DEFAULT_PRESET = 'sunrise-pink';

    // Light vibes carry their own night map. Remember both halves; the observer at the bottom swaps
    // them whenever a page flips body.night-mode (hub.js, settings.js,
    // gameroom.js and diagnostics.js all toggle the class directly).
    var remembered = { day: null, night: null, preset: null };

    function isNight() {
        return !!(document.body && document.body.classList.contains('night-mode'));
    }

    // Keep in sync with App._isDarkTokens in app.js.
    function isDarkTokens(tokens) {
        var hex = String((tokens && tokens['--bg-page']) || '').trim();
        var m = /^#([0-9a-f]{6})$/i.exec(hex);
        if (!m) return false;
        var n = parseInt(m[1], 16);
        var lum = 0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255);
        return lum < 110;
    }

    function apply(tokens, preset, nightTokens) {
        if (!tokens) return;
        remembered.day = tokens;
        remembered.night = nightTokens || null;
        remembered.preset = preset || null;
        if (remembered.night && isNight()) tokens = remembered.night;
        // Same body-scope trick as App.applyThemeTokens in app.js (keep in
        // sync): body.night-mode redefines the color tokens at body scope,
        // which beats inline vars on <html> for everything inside body. A
        // chosen non-default preset is pinned inline on <body> so it wins;
        // the default preset stays <html>-only so night mode keeps working.
        var isDefault = !preset || preset === DEFAULT_PRESET;
        var root = document.documentElement;
        var body = document.body;
        Object.keys(tokens).forEach(function (key) {
            root.style.setProperty(key, tokens[key]);
            if (body) {
                if (isDefault) body.style.removeProperty(key);
                else body.style.setProperty(key, tokens[key]);
            }
        });
        // Dark pages also flag the body so stylesheets can swap day-pastel
        // art (sidebar ginghams) for their night variants. Decided by how
        // dark --bg-page really is (the bubble mode alone would call a cream
        // day vibe like Fall "dark"). Keep in sync with app.js.
        if (body) {
            body.classList.toggle('preset-dark', isDarkTokens(tokens));
            // Name the vibe too (per-vibe CSS art). Keep in sync with app.js.
            body.dataset.vibe = preset || DEFAULT_PRESET;
        }
        syncMetaThemeColor(tokens, isDefault);
    }

    // Swap day <-> night whenever any page flips the moon class.
    function watchNight() {
        if (!document.body || typeof MutationObserver === 'undefined') return;
        var wasNight = isNight();
        new MutationObserver(function () {
            var nowNight = isNight();
            if (nowNight === wasNight) return;
            wasNight = nowNight;
            if (remembered.day && remembered.night) {
                apply(remembered.day, remembered.preset, remembered.night);
            }
        }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
    }

    // Android paints the status bar + gesture-nav bar from
    // <meta name="theme-color"> — follow the preset (keep in sync with
    // App._syncMetaThemeColor in app.js). Default preset restores the
    // page's own original hex.
    function syncMetaThemeColor(tokens, isDefault) {
        var meta = document.querySelector('meta[name="theme-color"]');
        if (!meta) {
            meta = document.createElement('meta');
            meta.setAttribute('name', 'theme-color');
            document.head.appendChild(meta);
        }
        if (meta.dataset.defaultContent === undefined) {
            meta.dataset.defaultContent = meta.getAttribute('content') || '';
        }
        var presetColor = tokens && tokens['--meta-theme-color'];
        if (!isDefault && presetColor) meta.setAttribute('content', presetColor);
        else if (meta.dataset.defaultContent) meta.setAttribute('content', meta.dataset.defaultContent);
    }

    // Instant paint from the shared cache (same key app.js writes).
    try {
        var cached = JSON.parse(localStorage.getItem('anam-theme-tokens') || 'null');
        if (cached && cached.tokens) apply(cached.tokens, cached.preset, cached.night_tokens);
        else if (cached) apply(cached, null); // legacy bare-token cache shape
    } catch (_err) { /* corrupt cache, ignore */ }
    watchNight();

    // Then refresh from the server (source of truth) and re-cache.
    fetch('/api/settings/theme')
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
            if (!data || !data.tokens) return;
            apply(data.tokens, data.preset, data.night_tokens);
            try {
                localStorage.setItem('anam-theme-tokens', JSON.stringify({
                    preset: data.preset,
                    tokens: data.tokens,
                    night_tokens: data.night_tokens || null,
                    bubble_tokens: data.bubble_tokens || {},
                }));
            } catch (_err) { /* storage unavailable, non-fatal */ }
        })
        .catch(function () { /* offline / server restarting — cache already painted */ });

    window.AnamTheme = { apply: apply };
})();
