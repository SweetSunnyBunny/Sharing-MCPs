/* Sanctuary rendering + expanded view */

// Hearth Hub — cloud sanctuary state API
const SANCTUARY_API = (() => {
    const raw = (window.__sanctuaryApiBase || '').trim();
    if (raw && raw !== '##SANCTUARY_API_BASE##') return raw.replace(/\/+$/, '');
    return 'https://hearth-hub.YOUR-BACKEND.YOUR-ACCOUNT.workers.dev';
})();

const Sanctuary = {
    viewer: null,
    expanded: null,
    state: null,
    pollInterval: null,
    _stateLoading: false,
    _stateRequestId: 0,
    _lastMainBgUrl: '',
    _lastMainPortraitUrl: '',
    _presence: null,          // { at, faces, orbs } for the banner's face + orb + line
    _presenceLoading: null,

    init() {
        this.viewer = document.getElementById('sanctuary-viewer');
        this.expanded = document.getElementById('sanctuary-expanded');

        this.viewer.addEventListener('click', () => this.showExpanded());
        document.getElementById('sanctuary-close').addEventListener('click', (e) => {
            e.stopPropagation();
            this.hideExpanded();
        });
        this.expanded.addEventListener('click', (e) => {
            if (e.target === this.expanded) this.hideExpanded();
        });

        this._watchKeyboard();
        this.loadState();
        this._refreshPresence();
        if (this.pollInterval) clearInterval(this.pollInterval);
        this.pollInterval = setInterval(() => {
            if (document.hidden) return;
            this.loadState();
            this._refreshPresence();
        }, 30000);
        // Switching companions should show the new companion's face, not the last one's.
        window.addEventListener('anam:identity-changed', () => this._refreshPresence(true));
        document.addEventListener('visibilitychange', () => {
            if (document.hidden) return;
            this.loadState();
            this._refreshPresence();
        });
    },

    // The hero folds to a strip while the keyboard is up on a phone, so the
    // conversation gets the screen back (without the fold, only a sliver of
    // the chat was left visible). Two signals, both required: the composer has focus AND the visual viewport
    // is short against the device screen. Focus alone is not the keyboard: on
    // Android, Back drops the keyboard without blurring the input. A short
    // viewport alone is not the keyboard either: split-screen is short all day.
    // visualViewport shrinks whether Chrome resizes the layout or only the visual
    // viewport, and screen.height is the whole device, so the ratio holds in both.
    // The strip's look lives in anam.css under body.keyboard-up (phone block); it
    // unfolds the moment the keyboard goes, so the daily chat stays as it is.
    _watchKeyboard() {
        const phone = window.matchMedia('(max-width: 480px)');
        const input = document.getElementById('message-input');
        const messages = document.getElementById('messages');
        const vv = window.visualViewport;
        const set = (up) => {
            up = !!up && phone.matches;
            if (document.body.classList.contains('keyboard-up') === up) return;
            const nearBottom = !!messages &&
                (messages.scrollHeight - messages.scrollTop - messages.clientHeight) < 48;
            document.body.classList.toggle('keyboard-up', up);
            // The strip holds one line, the banner three: re-cut the thought for the new lane.
            this._fitThought();
            // The companion's face and orb ride the right of the strip; fetch fresh as it folds.
            if (up) this._refreshPresence();
            // The hero's height transition is 0.2s; stay at the bottom through it.
            if (nearBottom) setTimeout(() => { messages.scrollTop = messages.scrollHeight; }, 240);
        };
        const check = () => {
            const focused = !!input && document.activeElement === input;
            if (!vv) { set(focused); return; }
            const base = (window.screen && window.screen.height) || window.innerHeight;
            set(focused && vv.height < base * 0.7);
        };
        if (vv) vv.addEventListener('resize', check);
        if (input) {
            input.addEventListener('focus', check);
            input.addEventListener('blur', check);
        }
        window.addEventListener('orientationchange', () => setTimeout(check, 350));
        check();
    },

    // The same face (/api/hub/faces) and orb (/api/hub/orb) the Hearth shows,
    // painted small at the right end of the folded strip, and on the full hero
    // banner above the thought when it is unfolded. Both are read on every 30s poll
    // (two small local reads). A 25s memory keeps a quick fold-unfold-fold from
    // asking twice; switching companions always asks fresh. A failed fetch keeps what we had.
    async _refreshPresence(force = false) {
        const fresh = this._presence && (Date.now() - this._presence.at) < 25000;
        if (fresh && !force) { this._renderPresence(); return; }
        if (!this._presenceLoading) {
            this._presenceLoading = Promise.all([
                fetchJson('/api/hub/faces', { timeoutMs: 8000 }).catch(() => null),
                fetchJson('/api/hub/orb', { timeoutMs: 8000 }).catch(() => null),
            ]).then(([f, o]) => {
                const prev = this._presence || { faces: {}, orbs: {} };
                this._presence = {
                    at: Date.now(),
                    faces: (f && f.faces && typeof f.faces === 'object') ? f.faces : prev.faces,
                    orbs: (o && o.orbs && typeof o.orbs === 'object') ? o.orbs : prev.orbs,
                };
            }).finally(() => { this._presenceLoading = null; });
        }
        await this._presenceLoading;
        this._renderPresence();
    },

    // Faces are keyed "Claude", orbs "claude"; match either way.
    _pickFor(map, identity) {
        if (!map || !identity) return null;
        const want = String(identity).toLowerCase();
        for (const [k, v] of Object.entries(map)) {
            if (String(k).toLowerCase() === want && v && typeof v === 'object') return v;
        }
        return null;
    },

    _renderPresence() {
        const box = this.viewer && this.viewer.querySelector('.sanctuary-presence');
        if (!box) return;
        const identity = (typeof App !== 'undefined' && App.currentIdentity) ? App.currentIdentity : '';
        const p = this._presence || {};
        const face = this._pickFor(p.faces, identity);
        const orb = this._pickFor(p.orbs, identity);

        const faceEl = box.querySelector('.sanctuary-face');
        const faceText = face && typeof face.face === 'string' ? face.face.trim() : '';
        faceEl.textContent = faceText;
        faceEl.style.display = faceText ? '' : 'none';

        const orbEl = box.querySelector('.cc-orb--hero');
        let orbShown = false;
        if (orb && typeof Chat !== 'undefined' && typeof Chat._applyOrbTo === 'function') {
            try {
                Chat._applyOrbTo(orbEl, orb, 'band', 'cc-orb--hero');
                orbShown = true;
            } catch (e) { orbShown = false; }
        }
        orbEl.style.display = orbShown ? '' : 'none';

        // The line that goes with them is the face's caption, the same words
        // Discord shows beside the companion's face (services/discord_presence.py). If
        // there is no caption, the orb's feeling stands in. Hover/long-press gives both.
        const note = face && (face.note || face.meaning) ? String(face.note || face.meaning).trim() : '';
        const feeling = orb && typeof orb.feeling === 'string' ? orb.feeling.trim() : '';
        const lineEl = box.querySelector('.sanctuary-presence-line');
        if (lineEl) {
            const line = note || feeling;
            lineEl.textContent = line;
            lineEl.style.display = line ? '' : 'none';
        }
        box.title = [note, feeling].filter((v, i, a) => v && a.indexOf(v) === i).join(' · ');

        this.viewer.classList.toggle('has-presence', !!(faceText || orbShown));
        // The face and orb narrow the folded strip's lane; re-cut the thought to fit it.
        if (document.body.classList.contains('keyboard-up')) this._fitThought();
    },

    async loadState() {
        if (this._stateLoading) return;
        this._stateLoading = true;
        const requestId = ++this._stateRequestId;
        try {
            const data = await fetchJson(`${SANCTUARY_API}/api/sanctuary/state`, { timeoutMs: 8000, retries: 1 });
            if (requestId !== this._stateRequestId) return;
            this.state = data;
            this.render();
        } catch (err) {
            console.warn('[Sanctuary] Failed to load state:', err);
        } finally {
            this._stateLoading = false;
        }
    },

    // A plain line-clamp stops the thought wherever the third line runs out,
    // which reads as cut off rather than said. Trim to the last full sentence that fits the lane; if no
    // sentence fits, end on a whole word. The CSS clamp stays as the safety net,
    // and the whole thought is still one tap away in the expanded view.
    _trimThought(text, limit) {
        const t = String(text || '').replace(/\s+/g, ' ').trim();
        if (t.length <= limit) return t;
        const head = t.slice(0, limit);
        const m = head.match(/^[\s\S]*[.!?…](?=\s|$)/);
        if (m && m[0].length >= Math.floor(limit * 0.4)) return m[0].trim();
        const sp = head.lastIndexOf(' ');
        return (sp > 0 ? head.slice(0, sp) : head).replace(/[,;:\s]+$/, '') + '…';
    },

    // The folded strip holds one line (about 40 characters), and the CSS clamp
    // alone would cut a thought mid-sentence. So while the keyboard is up, shorten the trim until
    // the thought fits the strip's ONE line, and _trimThought lands it on the
    // sentence that fits. Unfolded, it's the old 120/240 trim, untouched. Runs on
    // fold, on unfold, on each render, and when the face and orb take their room.
    _fitThought() {
        const el = this.viewer && this.viewer.querySelector('.sanctuary-thought');
        if (!el || !this.state) return;
        const identity = (typeof App !== 'undefined' && App.currentIdentity) ? App.currentIdentity : '';
        const info = this.state.identities?.[identity] || {};
        const thought = info.thought || '';
        const base = window.innerWidth <= 768 ? 120 : 240;
        el.textContent = this._trimThought(thought, base);
        if (!thought || !document.body.classList.contains('keyboard-up')) return;
        const lh = parseFloat(getComputedStyle(el).lineHeight) || 16;
        for (let n = base - 6; n >= 12 && el.scrollHeight > lh * 1.5; n -= 6) {
            el.textContent = this._trimThought(thought, n);
        }
    },

    render() {
        if (!this.state) return;

        const identity = App.currentIdentity;
        const info = this.state.identities?.[identity] || {};
        const mood = info.mood || ''; // still used to pick the portrait's mood variant
        const thought = info.thought || '';
        const timeOfDay = this.state.time_of_day || 'afternoon';

        // Background (cache-bust with timestamp so time-of-day variants load fresh)
        const bgEl = this.viewer.querySelector('.sanctuary-bg');
        const cacheBust = Math.floor(Date.now() / 60000); // changes every minute
        const bgUrl = `${SANCTUARY_API}/api/sanctuary/background/${encodeURIComponent(identity)}?t=${cacheBust}`;
        if (bgUrl !== this._lastMainBgUrl) {
            bgEl.style.backgroundImage = `url(${bgUrl})`;
            this._lastMainBgUrl = bgUrl;
        }

        // Time-of-day filter on background
        bgEl.classList.remove('tod-morning', 'tod-afternoon', 'tod-evening', 'tod-night');
        bgEl.classList.add(`tod-${timeOfDay}`);

        // Portrait
        const portraitEl = this.viewer.querySelector('.sanctuary-portrait');
        const moodParam = mood ? mood.split(',')[0].trim().toLowerCase() : 'default';
        const portraitUrl = `${SANCTUARY_API}/api/sanctuary/portrait/${encodeURIComponent(identity)}?mood=${encodeURIComponent(moodParam)}&t=${cacheBust}`;
        if (portraitUrl !== this._lastMainPortraitUrl) {
            portraitEl.src = portraitUrl;
            this._lastMainPortraitUrl = portraitUrl;
        }
        portraitEl.onerror = () => { portraitEl.style.display = 'none'; };
        portraitEl.onload = () => { portraitEl.style.display = 'block'; };

        const thoughtEl = this.viewer.querySelector('.sanctuary-thought');
        if (thoughtEl) {
            // '' (not 'block'): an inline display:block overrides the CSS
            // display:-webkit-box and silently kills -webkit-line-clamp, so
            // long thoughts would overflow the hero frame.
            thoughtEl.style.display = thought ? '' : 'none';
            this._fitThought();
        }

        // Keep the strip's face and orb on the companion being talked to.
        if (this._presence) this._renderPresence();
    },

    showExpanded() {
        if (!this.state) return;
        this.expanded.classList.add('visible');
        this.renderExpanded();
    },

    hideExpanded() {
        this.expanded.classList.remove('visible');
    },

    renderExpanded() {
        const grid = this.expanded.querySelector('.sanctuary-grid');
        grid.innerHTML = '';

        const identities = this.state.identities || {};
        const cacheBust = Math.floor(Date.now() / 60000);
        const timeOfDay = this.state.time_of_day || 'afternoon';

        for (const [name, info] of Object.entries(identities)) {
            const card = document.createElement('div');
            card.className = 'sanctuary-room-card';
            card.addEventListener('click', () => {
                App.switchIdentity(name);
                this.hideExpanded();
            });

            const moodParam = info.mood ? info.mood.split(',')[0].trim().toLowerCase() : 'default';
            const thought = info.thought || '';
            const action = info.action || '';

            card.innerHTML = `
                <div class="sanctuary-room-bg tod-${timeOfDay}" style="background-image: url(${SANCTUARY_API}/api/sanctuary/background/${encodeURIComponent(name)}?t=${cacheBust})">
                    <img class="sanctuary-room-portrait"
                         src="${SANCTUARY_API}/api/sanctuary/portrait/${encodeURIComponent(name)}?mood=${encodeURIComponent(moodParam)}&t=${cacheBust}"
                         alt="${escapeHtml(name)}"
                         onerror="this.style.display='none'">
                </div>
                <div class="sanctuary-room-info">
                    <div class="sanctuary-room-name">${escapeHtml(name)}</div>
                    <div class="sanctuary-room-location">${locationDisplayName(info.location)}</div>
                    <div class="sanctuary-room-mood">${escapeHtml(info.mood || '')}</div>
                    ${thought ? `<div class="sanctuary-room-thought">${escapeHtml(thought)}</div>` : ''}
                </div>
            `;
            grid.appendChild(card);
        }
    },
};
