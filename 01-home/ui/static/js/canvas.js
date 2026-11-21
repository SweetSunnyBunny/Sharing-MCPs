/* Canvas panel — rich content side panel for displaying structured content.
 *
 * A companion can open the canvas by including <canvas title="...">content</canvas>
 * tags in their response. The content is extracted, rendered as markdown, and
 * shown in the side panel. Multiple canvas blocks update the same panel.
 *
 * Frontend can also open it programmatically via Canvas.open(title, html).
 */

const Canvas = {
    panel: null,
    titleEl: null,
    contentEl: null,
    closeBtn: null,
    downloadBtn: null,
    copyBtn: null,
    _isOpen: false,
    // Raw markdown source of whatever the panel is currently showing, kept so
    // the download button hands over the ACTUAL text the companion wrote rather than
    // markdown reverse-engineered out of the rendered HTML. Null while the
    // library LIST is showing (a list of titles isn't a downloadable artifact).
    _currentMarkdown: null,
    _currentTitle: null,

    init() {
        this.panel = document.getElementById('canvas-panel');
        this.titleEl = document.getElementById('canvas-title');
        this.contentEl = document.getElementById('canvas-content');
        this.closeBtn = document.getElementById('canvas-close');
        this.downloadBtn = document.getElementById('canvas-download');
        this.copyBtn = document.getElementById('canvas-copy');

        if (!this.panel) return;

        this.closeBtn.addEventListener('click', () => this.close());

        if (this.downloadBtn) {
            this.downloadBtn.addEventListener('click', () => this.download());
        }
        if (this.copyBtn) {
            this.copyBtn.addEventListener('click', () => this.copyAll());
        }

        const libraryBtn = document.getElementById('canvas-library-btn');
        if (libraryBtn) libraryBtn.addEventListener('click', () => this.openLibrary());

        // Swipe right to close on mobile
        let touchStartX = 0;
        this.panel.addEventListener('touchstart', (e) => {
            touchStartX = e.touches[0].clientX;
        }, { passive: true });
        this.panel.addEventListener('touchend', (e) => {
            const dx = e.changedTouches[0].clientX - touchStartX;
            if (dx > 80) this.close();
        }, { passive: true });

        // Escape key closes
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && this._isOpen) this.close();
        });
    },

    open(title, html, markdown = null) {
        if (!this.panel) return;
        this.titleEl.textContent = title || 'Canvas';
        this.contentEl.innerHTML = html;
        this.panel.style.display = 'flex';
        void this.panel.offsetHeight; // read forces reflow so the CSS transition animates (jshint W030-safe)
        this.panel.classList.add('open');
        document.body.classList.add('canvas-open');
        this._isOpen = true;
        this._setSource(title, markdown);
        this._addBlockCopyButtons();
    },

    /** Point the download + copy buttons at a specific title + raw markdown,
     *  or hide them entirely by passing markdown = null (library list, empty
     *  states). */
    _setSource(title, markdown) {
        this._currentTitle = title || 'Canvas';
        this._currentMarkdown = markdown;
        if (this.downloadBtn) {
            this.downloadBtn.style.display = markdown ? '' : 'none';
        }
        if (this.copyBtn) {
            this.copyBtn.style.display = markdown ? '' : 'none';
        }
    },

    // ── Copying ──
    // The header 📋 copies the whole canvas as the companion wrote it. Every code
    // block inside gets its own small Copy button, so a Suno canvas whose
    // Title / Styles / Exclude / Lyrics each sit in their own ``` box can be
    // pasted into Suno one field at a time.

    /** Put text on the clipboard. Falls back to a hidden textarea +
     *  execCommand for Android webviews where navigator.clipboard is missing
     *  or refuses. Resolves true on success. */
    async _writeClipboard(text) {
        try {
            if (navigator.clipboard && window.isSecureContext) {
                await navigator.clipboard.writeText(text);
                return true;
            }
        } catch (err) {
            console.warn('[Canvas] clipboard API refused, trying fallback:', err);
        }
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-1000px';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        ta.setSelectionRange(0, text.length);
        let ok = false;
        try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
        ta.remove();
        return ok;
    },

    /** Brief receipt on the button itself (no toast to dismiss on a phone). */
    _flash(btn, ok, restLabel) {
        if (!btn) return;
        btn.textContent = ok ? '✓' : '✗';
        btn.classList.add(ok ? 'saved' : 'failed');
        setTimeout(() => {
            btn.textContent = restLabel;
            btn.classList.remove('saved', 'failed');
        }, 1600);
    },

    async copyAll() {
        if (!this._currentMarkdown) return;
        const ok = await this._writeClipboard(this._currentMarkdown.trim());
        this._flash(this.copyBtn, ok, '📋');
    },

    /** Give every <pre> in the panel its own Copy button. Idempotent: safe to
     *  call after every render or append. */
    _addBlockCopyButtons() {
        if (!this.contentEl) return;
        this.contentEl.querySelectorAll('pre').forEach((pre) => {
            if (pre.querySelector(':scope > .canvas-copy-block')) return;
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'canvas-copy-block';
            btn.textContent = 'Copy';
            btn.setAttribute('aria-label', 'Copy this box');
            btn.addEventListener('click', async (e) => {
                e.stopPropagation();
                const code = pre.querySelector('code');
                const text = (code ? code.textContent : pre.textContent.replace(/Copy$/, '')).trim();
                const ok = await this._writeClipboard(text);
                this._flash(btn, ok, 'Copy');
            });
            pre.appendChild(btn);
        });
    },

    /** Filesystem-safe slug, mirroring canvas_slug() in
     *  services/canvas_store.py so a downloaded file and its Vault archive
     *  carry the same name. */
    _slug(text, limit = 50) {
        const safe = (text || 'canvas')
            .replace(/[^\w \-]/g, '_')
            .trim();
        return (safe || 'canvas').slice(0, limit);
    },

    /** Save the current canvas to the device as a .md file. Pure client-side
     *  Blob + <a download> — works the same for a live canvas and one opened
     *  out of the library, and needs no round trip, so it still works if the
     *  tunnel is having a bad day. */
    download() {
        if (!this._currentMarkdown) return;
        const title = this._currentTitle || 'Canvas';
        const identity = (typeof App !== 'undefined' && App.currentIdentity) || 'Anam';

        // Same shape as render_canvas_markdown() in services/canvas_store.py,
        // deliberately: the file you download to a phone and the file that
        // lands in the Vault should be the same artifact, not two cousins.
        // A piece that titles itself keeps its own heading on top; otherwise
        // the panel title becomes the H1. Provenance line either way, because
        // an artifact with no signed date is unreadable a year from now.
        let body = this._currentMarkdown.trim();
        let heading;
        if (body.startsWith('#')) {
            const nl = body.indexOf('\n');
            heading = (nl === -1 ? body : body.slice(0, nl)).trim();
            body = (nl === -1 ? '' : body.slice(nl + 1)).trim();
        } else {
            heading = `# ${title}`;
        }
        const meta = `**Canvas:** ${title} | **By:** ${identity} | **Created:** ${new Date().toISOString()}`;
        const text = `${heading}\n\n${meta}\n\n---\n\n${body}\n`;

        const date = new Date();
        const stamp = [
            date.getFullYear(),
            String(date.getMonth() + 1).padStart(2, '0'),
            String(date.getDate()).padStart(2, '0'),
        ].join('-');
        const filename = `${stamp}_${this._slug(title)}.md`;

        const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        a.style.display = 'none';
        document.body.appendChild(a);
        a.click();
        // Revoke on a delay, not immediately — some Android webviews haven't
        // finished reading the blob by the time the click handler returns, and
        // revoking too early produces a silently empty download.
        setTimeout(() => {
            URL.revokeObjectURL(url);
            a.remove();
        }, 1500);

        if (this.downloadBtn) {
            this.downloadBtn.textContent = '✓';
            this.downloadBtn.classList.add('saved');
            setTimeout(() => {
                this.downloadBtn.textContent = '⬇';
                this.downloadBtn.classList.remove('saved');
            }, 1600);
        }
    },

    update(html, append = false) {
        if (!this.panel || !this._isOpen) return;
        if (append) {
            this.contentEl.innerHTML += html;
        } else {
            this.contentEl.innerHTML = html;
        }
        // innerHTML += re-creates every node, so the old buttons lose their
        // listeners: strip them and give every block a fresh one.
        this.contentEl.querySelectorAll('.canvas-copy-block').forEach((b) => b.remove());
        this._addBlockCopyButtons();
    },

    updateTitle(title) {
        if (this.titleEl) this.titleEl.textContent = title;
    },

    close() {
        if (!this.panel) return;
        this.panel.classList.remove('open');
        document.body.classList.remove('canvas-open');
        this._isOpen = false;
        this._setSource(null, null);
        // Wait for transition to finish before hiding
        setTimeout(() => {
            if (!this._isOpen) {
                this.panel.style.display = 'none';
                this.contentEl.innerHTML = '';
            }
        }, 300);
    },

    _maskCodeSpans(text) {
        return text
            .replace(/```[\s\S]*?```/g, (m) => '\0'.repeat(m.length))
            .replace(/`[^`\n]*`/g, (m) => '\0'.repeat(m.length));
    },

    /**
     * Extract <canvas> tags from a message and display in the panel.
     * Returns the message with canvas tags removed.
     */
    extractAndShow(text) {
        if (!text) return text;

        const masked = this._maskCodeSpans(text);
        const canvasRegex = /<canvas(?:\s+title="([^"]*)")?>([\s\S]*?)<\/canvas>/gid;
        let match;
        let hasCanvas = false;
        const ranges = [];

        while ((match = canvasRegex.exec(masked)) !== null) {
            const title = match[1] || 'Canvas';
            const [contentStart, contentEnd] = match.indices[2];
            const content = text.slice(contentStart, contentEnd).trim();
            if (!content) continue;

            ranges.push(match.indices[0]);

            // Render markdown to HTML (reuse the existing markdown renderer)
            const rendered = typeof renderMarkdown === 'function'
                ? renderMarkdown(content)
                : content.replace(/\n/g, '<br>');

            if (!hasCanvas) {
                this.open(title, rendered, content);
                hasCanvas = true;
            } else {
                this.update('<hr style="margin:16px 0;opacity:0.2">' + rendered, true);
                // Several blocks in one reply share the panel, so the download
                // has to carry all of them — joined with a rule, matching what
                // the eye sees. (Each block still gets its OWN Vault file
                // server-side; that archive is per-canvas, this is per-panel.)
                this._currentMarkdown = `${this._currentMarkdown}\n\n---\n\n${content}`;
            }
        }

        // Strip only the real matched ranges from the displayed message --
        // remove back-to-front so earlier indices stay valid.
        let displayText = text;
        for (let i = ranges.length - 1; i >= 0; i--) {
            const [s, e] = ranges[i];
            displayText = displayText.slice(0, s) + displayText.slice(e);
        }
        return displayText.trim();
    },

    // ── Canvas Library (#32) ──
    // Every <canvas> block now persists server-side (services/canvas_store.py,
    // api/canvases.py). This is the browsable view on top of that: opened via
    // the header library button, reuses the same panel shell as a live
    // canvas -- just swaps #canvas-content between "list" and "single item".

    async openLibrary(offset = 0) {
        if (!this.panel || typeof App === 'undefined' || !App.currentIdentity) return;
        this.updateTitle('Canvas Library');
        // A list of titles isn't a downloadable artifact — hide the button
        // until an actual canvas is on screen.
        this._setSource(null, null);
        this.contentEl.innerHTML = '<p class="canvas-library-loading">Loading…</p>';
        this.panel.style.display = 'flex';
        void this.panel.offsetHeight; // read forces reflow so the CSS transition animates (jshint W030-safe)
        this.panel.classList.add('open');
        document.body.classList.add('canvas-open');
        this._isOpen = true;

        let data;
        try {
            data = await fetchJson(
                `/api/canvases?identity=${encodeURIComponent(App.currentIdentity)}&limit=20&offset=${offset}`,
                { timeoutMs: 8000 },
            );
        } catch (err) {
            this.contentEl.innerHTML = '<p class="canvas-library-error">Couldn\'t load the library.</p>';
            return;
        }
        this._renderLibraryList(data);
    },

    _renderLibraryList(data) {
        const items = data.items || [];
        if (!items.length) {
            this.contentEl.innerHTML = '<p class="canvas-library-empty">Nothing saved yet — canvases you write with &lt;canvas&gt; tags will show up here.</p>';
            return;
        }

        const rows = items.map((item) => {
            const date = new Date(item.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
            const sharedBadge = item.shared_by
                ? `<span class="canvas-library-badge">shared by ${escapeHtml(item.shared_by)}</span>`
                : '';
            const ownerActions = !item.shared_by ? `
                <button type="button" class="canvas-library-action" data-share="${item.id}" title="Share">↗</button>
                <button type="button" class="canvas-library-action" data-delete="${item.id}" title="Delete">🗑</button>
            ` : '';
            return `
                <div class="canvas-library-row" data-open="${item.id}">
                    <div class="canvas-library-row-main">
                        <span class="canvas-library-row-title">${escapeHtml(item.title)}</span>
                        <span class="canvas-library-row-meta">${date}${sharedBadge}</span>
                    </div>
                    <div class="canvas-library-row-actions">${ownerActions}</div>
                </div>
            `;
        }).join('');

        const hasMore = data.offset + items.length < data.total;
        const hasPrev = data.offset > 0;
        const pager = (hasMore || hasPrev) ? `
            <div class="canvas-library-pager">
                <button type="button" class="canvas-library-page-btn" data-page-prev ${hasPrev ? '' : 'disabled'}>&larr; Newer</button>
                <span class="canvas-library-page-count">${data.offset + 1}-${data.offset + items.length} of ${data.total}</span>
                <button type="button" class="canvas-library-page-btn" data-page-next ${hasMore ? '' : 'disabled'}>Older &rarr;</button>
            </div>
        ` : '';

        this.contentEl.innerHTML = `<div class="canvas-library-list">${rows}</div>${pager}`;

        this.contentEl.querySelectorAll('[data-open]').forEach((row) => {
            row.addEventListener('click', (e) => {
                if (e.target.closest('.canvas-library-action')) return;
                this._openSavedCanvas(Number(row.dataset.open));
            });
        });
        this.contentEl.querySelectorAll('[data-share]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                this._shareCanvas(Number(btn.dataset.share));
            });
        });
        this.contentEl.querySelectorAll('[data-delete]').forEach((btn) => {
            // Two-tap inline confirm instead of native confirm() — Android
            // webviews can swallow the dialog, which made the trashcan feel
            // like it needed several taps before anything happened.
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (btn.dataset.armed) {
                    this._deleteCanvas(Number(btn.dataset.delete), data.offset);
                    return;
                }
                btn.dataset.armed = '1';
                btn.textContent = 'Sure?';
                btn.classList.add('armed');
                setTimeout(() => {
                    delete btn.dataset.armed;
                    btn.textContent = '🗑';
                    btn.classList.remove('armed');
                }, 3000);
            });
        });
        const prevBtn = this.contentEl.querySelector('[data-page-prev]');
        if (prevBtn) prevBtn.addEventListener('click', () => this.openLibrary(Math.max(0, data.offset - 20)));
        const nextBtn = this.contentEl.querySelector('[data-page-next]');
        if (nextBtn) nextBtn.addEventListener('click', () => this.openLibrary(data.offset + 20));
    },

    async _openSavedCanvas(id) {
        if (typeof App === 'undefined' || !App.currentIdentity) return;
        let item;
        try {
            item = await fetchJson(
                `/api/canvases/${id}?identity=${encodeURIComponent(App.currentIdentity)}`,
                { timeoutMs: 8000 },
            );
        } catch (err) {
            console.warn('[Canvas] Could not open saved canvas:', err);
            this._showLibraryNotice(`Couldn't open that canvas: ${err.message || 'network error'}`, true);
            return;
        }
        const rendered = typeof renderMarkdown === 'function'
            ? renderMarkdown(item.content)
            : item.content.replace(/\n/g, '<br>');
        const backLink = '<button type="button" class="canvas-library-back" id="canvas-back-to-library">&larr; Library</button>';
        this.updateTitle(item.title);
        this._setSource(item.title, item.content);
        this.contentEl.innerHTML = backLink + rendered;
        this._addBlockCopyButtons();
        const back = document.getElementById('canvas-back-to-library');
        if (back) back.addEventListener('click', () => this.openLibrary());
    },

    async _shareCanvas(id) {
        if (typeof App === 'undefined' || !App.currentIdentity || !App.identities) return;
        const options = Object.keys(App.identities).filter((name) => name !== App.currentIdentity);
        if (!options.length) return;
        const target = prompt(`Share with which companion?\n${options.join(', ')}`);
        if (!target || !options.includes(target)) return;
        try {
            await fetchJson(`/api/canvases/${id}/share`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ identity: App.currentIdentity, share_with: target }),
            });
            this._showLibraryNotice(`Shared with ${target} ✓`);
        } catch (err) {
            console.warn('[Canvas] Share failed:', err);
            this._showLibraryNotice(`Couldn't share: ${err.message || 'network error'}`, true);
        }
    },

    async _deleteCanvas(id, currentOffset) {
        if (typeof App === 'undefined' || !App.currentIdentity) return;
        let failure = null;
        try {
            await fetchJson(`/api/canvases/${id}?identity=${encodeURIComponent(App.currentIdentity)}`, {
                method: 'DELETE',
            });
        } catch (err) {
            console.warn('[Canvas] Delete failed:', err);
            failure = err;
        }
        // Re-render first, THEN show the notice (the re-render replaces the list).
        await this.openLibrary(currentOffset);
        if (failure) this._showLibraryNotice(`Couldn't delete that canvas: ${failure.message || 'network error'}`, true);
    },

    // Short-lived notice at the top of the library panel. On a phone there is
    // no console, so open/share/delete outcomes have to be visible here.
    _showLibraryNotice(text, isError = false) {
        if (!this.contentEl) return;
        let note = this.contentEl.querySelector('.canvas-library-notice');
        if (!note) {
            note = document.createElement('p');
            note.setAttribute('role', isError ? 'alert' : 'status');
            this.contentEl.prepend(note);
        }
        note.className = `canvas-library-notice${isError ? ' is-error' : ''}`;
        note.textContent = text;
        clearTimeout(this._noticeTimer);
        this._noticeTimer = setTimeout(() => note.remove(), 5000);
    },
};
