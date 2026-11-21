/* Sidebar — grouped conversation list by identity, collapsible sections */
/* ANAM GUIDE: CONVERSATION SIDEBAR
   What: The slide-out sidebar on the chat page: the owner's folders (server-side, /api/messages/folders), the conversation list grouped by companion (roleplay masks nest under "Roleplay"), search, and the ⋮ context menu (pin, move to folder, rename, delete).
   Loaded by: static/index.html (the main chat page only).
   Edit here when: You want to change how conversations are grouped/sorted, add a mask to the Roleplay group (ROLEPLAY_IDENTITIES at the top), or change sidebar search/menus.
   Folders: real server-side folders. Any old browser-only "Projects" names left in localStorage migrate into real folders on first load.
   Pins: a pin sits in a little 📌 shelf at the top of its OWN section (a companion, a folder, Group Chats, a mask...) and stays there until the owner moves it. The ⋮ menus float on <body> (position: fixed) so a section's overflow:hidden can never cut them off on a phone. */

// Identities that are character masks (worn by companions, default Avery).
// These render nested under the "Roleplay" parent group, not at the top level.
// Add the names of your own character masks here.
const ROLEPLAY_IDENTITIES = ['Pack', 'Workshop'];

const Sidebar = {
    overlay: null,
    panel: null,
    listEl: null,
    conversations: [],
    _contextMenu: null,
    _contextMenuBtn: null,
    _contextMenuJustOpened: false,
    _touchStartX: 0,
    _touchStartY: 0,
    _searchInput: null,
    _searchResults: null,
    _refreshDebounceTimer: null,
    _folders: [],
    _legacyProjectsMigrated: false,

    /* ── Collapse state persistence ── */

    _collapseState: {},

    _loadCollapseState() {
        try {
            const raw = localStorage.getItem('anam-sidebar-collapsed');
            if (raw) this._collapseState = JSON.parse(raw);
        } catch (e) {
            this._collapseState = {};
        }
    },

    _saveCollapseState() {
        try {
            localStorage.setItem('anam-sidebar-collapsed', JSON.stringify(this._collapseState));
        } catch (e) {
            // Ignore storage errors
        }
    },

    _isSectionCollapsed(sectionName, defaultCollapsed) {
        // Active identity defaults to expanded; all others default to collapsed,
        // unless the caller knows better (the Pinned shelf stays open; a folder
        // holding the open chat opens itself).
        if (this._collapseState.hasOwnProperty(sectionName)) {
            return this._collapseState[sectionName];
        }
        if (typeof defaultCollapsed === 'boolean') return defaultCollapsed;
        return sectionName !== App.currentIdentity;
    },

    _toggleSection(sectionName) {
        const current = this._isSectionCollapsed(sectionName);
        this._collapseState[sectionName] = !current;
        this._saveCollapseState();
    },

    /* ── Folders (server-side) ── */

    async _fetchFolders() {
        try {
            const data = await fetchJson('/api/messages/folders', { timeoutMs: 12000, retries: 1 });
            this._folders = Array.isArray(data.folders) ? data.folders : [];
        } catch (err) {
            console.error('[Sidebar] Failed to fetch folders:', err);
            // Keep whatever we had; a blink of the network shouldn't empty the folders.
        }
    },

    // The old "Projects" lived only in this browser's localStorage and never
    // held a chat (the server ignored their session type). Turn any leftover
    // names into real folders once, then forget the old key.
    async _migrateLegacyProjects() {
        if (this._legacyProjectsMigrated) return;
        this._legacyProjectsMigrated = true;
        let legacy = [];
        try {
            legacy = JSON.parse(localStorage.getItem('anam-custom-projects') || '[]');
        } catch { legacy = []; }
        if (!Array.isArray(legacy) || legacy.length === 0) {
            try { localStorage.removeItem('anam-custom-projects'); } catch { /* ignore */ }
            return;
        }
        try {
            const existing = (await fetchJson('/api/messages/folders')).folders || [];
            const names = new Set(existing.map(f => (f.name || '').toLowerCase()));
            for (const proj of legacy) {
                if (!proj || !proj.name || names.has(proj.name.toLowerCase())) continue;
                await sendJson('/api/messages/folders', 'POST', { name: proj.name, color: proj.color });
            }
            localStorage.removeItem('anam-custom-projects');
        } catch (err) {
            console.error('[Sidebar] Legacy project migration failed; will retry next load:', err);
            this._legacyProjectsMigrated = false;
        }
    },

    /* ── Init ── */

    init() {
        this.overlay = document.getElementById('sidebar-overlay');
        this.panel = document.getElementById('sidebar');
        this.listEl = document.getElementById('sidebar-conversations');

        this._loadCollapseState();

        // Toggle button
        document.getElementById('sidebar-toggle').addEventListener('click', () => this.open());

        // Close button
        document.getElementById('sidebar-close').addEventListener('click', () => this.close());

        // Overlay tap closes
        this.overlay.addEventListener('click', () => this.close());

        // New chat from sidebar (top-level button)
        document.getElementById('sidebar-new-chat-btn').addEventListener('click', () => {
            App.newConversation();
            this.close();
        });

        // Search input
        this._searchInput = document.getElementById('sidebar-search');
        if (this._searchInput) {
            let _searchDebounce = null;
            this._searchInput.addEventListener('input', () => {
                clearTimeout(_searchDebounce);
                const query = this._searchInput.value.trim();
                if (query.length < 2) {
                    this._searchResults = null;
                    this._render();
                    return;
                }
                _searchDebounce = setTimeout(() => this._runSearch(query), 300);
            });
        }

        // Hide the "Show all" toggle — no longer needed with grouped view
        const showAllToggle = document.querySelector('.sidebar-show-all-toggle');
        if (showAllToggle) showAllToggle.style.display = 'none';

        // Swipe-to-close gesture (with vertical threshold to avoid triggering during scroll)
        this.panel.addEventListener('touchstart', (e) => {
            this._touchStartX = e.touches[0].clientX;
            this._touchStartY = e.touches[0].clientY;
        }, { passive: true });

        this.panel.addEventListener('touchend', (e) => {
            const dx = e.changedTouches[0].clientX - this._touchStartX;
            const dy = Math.abs(e.changedTouches[0].clientY - this._touchStartY);
            // Only close if horizontal swipe left > 60px AND horizontal > vertical (not scrolling)
            if (dx < -60 && Math.abs(dx) > dy * 1.5) this.close();
        }, { passive: true });

        // Swipe-RIGHT on the chat body opens the drawer. The ☰ lives top-left,
        // the one corner a thumb can't reach one-handed on a phone; the close
        // gesture above had no opening twin, so the room list was button-only.
        // Rules: start past 40px (Android gesture nav owns the first ~24px as
        // Back, so the drawer never fights the phone); > 80px right, clearly
        // more sideways than down; never from inside something that scrolls
        // sideways (code blocks, tables), so a scroll isn't read as a swipe.
        const swipeSurface = document.getElementById('messages');
        if (swipeSurface) {
            const scrollsSideways = (el, stop) => {
                for (let n = el; n && n !== stop; n = n.parentElement) {
                    if (n.scrollWidth > n.clientWidth + 2) {
                        const ox = getComputedStyle(n).overflowX;
                        if (ox === 'auto' || ox === 'scroll') return true;
                    }
                }
                return false;
            };
            let sx = null, sy = 0, blocked = false;
            swipeSurface.addEventListener('touchstart', (e) => {
                const t = e.touches[0];
                sx = t.clientX;
                sy = t.clientY;
                blocked = sx <= 40
                    || this.panel.classList.contains('open')
                    || scrollsSideways(e.target, swipeSurface);
            }, { passive: true });
            swipeSurface.addEventListener('touchend', (e) => {
                if (sx === null) return;
                const t = e.changedTouches[0];
                const dx = t.clientX - sx;
                const dy = Math.abs(t.clientY - sy);
                const go = !blocked && dx > 80 && dx > dy * 1.5;
                sx = null;
                if (go) this.open();
            }, { passive: true });
            swipeSurface.addEventListener('touchcancel', () => { sx = null; }, { passive: true });
        }

        // A ⋮ menu floats on <body> now, so it can't ride along when the list
        // scrolls under it; close it instead of leaving it hanging in the air.
        this.listEl.addEventListener('scroll', () => this._closeContextMenu(), { passive: true });

        // Close context menu on outside click (skip if menu was just opened this tick)
        document.addEventListener('click', (e) => {
            if (this._contextMenuJustOpened) {
                this._contextMenuJustOpened = false;
                return;
            }
            if (this._contextMenu && !this._contextMenu.contains(e.target)) {
                this._closeContextMenu();
            }
        });

        // Listen for WS events to auto-refresh
        if (App.ws) {
            App.ws.on('new_conversation', () => this._refreshIfOpen());
            App.ws.on('history', () => this._refreshIfOpen());
        }
    },

    /* ── Open / Close ── */

    async open() {
        this._clearSearch();
        await this._fetchAndRender();
        this.panel.classList.add('open');
        this.overlay.classList.add('open');
    },

    close() {
        this.panel.classList.remove('open');
        this.overlay.classList.remove('open');
        this._closeContextMenu();
    },

    /* ── Refresh ── */

    _refreshIfOpen() {
        if (!this.panel.classList.contains('open')) return;
        // Debounce rapid refresh calls (autowake and companion-to-companion activity can fire many events)
        clearTimeout(this._refreshDebounceTimer);
        this._refreshDebounceTimer = setTimeout(() => this._fetchAndRender(), 500);
    },

    /* ── Fetch & Render ── */

    async _fetchAndRender() {
        await this._migrateLegacyProjects();
        const convosPromise = fetchJson('/api/messages/conversations', {
            timeoutMs: 12000,
            retries: 1,
        }).then(data => {
            this.conversations = data.conversations || [];
        }).catch(err => {
            console.error('[Sidebar] Failed to fetch conversations:', err);
            this.conversations = [];
        });
        await Promise.all([convosPromise, this._fetchFolders()]);
        this._render();
    },

    _render() {
        // If search is active, show search results instead
        if (this._searchResults !== null && this._searchResults !== undefined) {
            this._renderSearchResults();
            return;
        }

        // The menu's button is about to be redrawn; don't leave the menu floating.
        this._closeContextMenu();
        this.listEl.innerHTML = '';

        // Group conversations
        const groups = this._groupConversations(this.conversations);
        const identityNames = Object.keys(App.identities || {});

        // Split: companions (top-level) vs roleplay characters (nested under the Roleplay group)
        const packIdentityNames = identityNames.filter(n => !ROLEPLAY_IDENTITIES.includes(n));
        const roleplayIdentityNames = identityNames.filter(n => ROLEPLAY_IDENTITIES.includes(n));

        // 0. Folders: the owner's kept places (a project, a topic, anything). Server-side, so
        //     the same folders show on the phone and the desktop.
        this._folders.forEach(folder => {
            this._renderSection(
                'folder:' + folder.id,
                groups['_folder_' + folder.id] || [],
                'folder',
                folder,
                null,
                folder.name,
            );
        });

        // 1. Active identity first (if it is a companion), then the other companions
        if (App.currentIdentity && packIdentityNames.includes(App.currentIdentity)) {
            this._renderSection(App.currentIdentity, groups[App.currentIdentity] || [], 'identity');
        }
        packIdentityNames.forEach(name => {
            if (name !== App.currentIdentity) {
                this._renderSection(name, groups[name] || [], 'identity');
            }
        });

        // 1b. Anyone the drawer doesn't know (a retired mask, a name added before
        //     its identity loads, or no identity at all) still gets a shelf under
        //     their own name, so a chat can never silently vanish.
        Object.keys(groups)
            .filter(key => !key.startsWith('_') && !identityNames.includes(key))
            .forEach(key => {
                this._renderSection(
                    'other:' + key,
                    groups[key],
                    'other',
                    null,
                    null,
                    key === 'Unknown' ? 'Unsorted' : key,
                );
            });

        // 2. Pack Night (the shared room — usually a single singleton card)
        this._renderSection('Pack Night', groups['_pack_night'] || [], 'pack-night');

        // 3. Group Chats
        this._renderSection('Group Chats', groups['_pack_hall'] || [], 'pack-hall');

        // 4. Roleplay — parent group containing nested mask identities
        //    plus any session_type='roleplay' conversations flat at the top of its body.
        this._renderRoleplayGroup(roleplayIdentityNames, groups);

        // 5. D&D
        this._renderSection('D&D', groups['_dnd'] || [], 'dnd');

        // 6. "+ New Folder" button
        this._renderAddFolderButton();
    },

    _groupConversations(conversations) {
        const groups = {};
        const folderIds = new Set(this._folders.map(f => f.id));
        const push = (key, convo) => {
            if (!groups[key]) groups[key] = [];
            groups[key].push(convo);
        };

        conversations.forEach(convo => {
            // A pin never moves a chat: it stays in its own section and rides
            // that section's little 📌 shelf (see _appendConvoCards).
            // A filed chat lives in its folder (a vanished folder falls through
            // to the companion's own list; the server clears membership on delete).
            if (convo.folder && folderIds.has(convo.folder)) { push('_folder_' + convo.folder, convo); return; }

            const st = convo.session_type;
            if (st === 'pack-night') {
                push('_pack_night', convo);
            } else if (st === 'brother') {
                push('_pack_hall', convo);
            } else if (st === 'roleplay') {
                push('_roleplay', convo);
            } else if (st === 'dnd') {
                push('_dnd', convo);
            } else {
                // Regular chat — group by identity
                push(convo.identity || 'Unknown', convo);
            }
        });

        return groups;
    },

    /* ── Section Rendering ── */

    // type: 'identity' | 'pack-hall' | 'pack-night' | 'roleplay' | 'dnd' | 'folder'
    // extra: folder object for 'folder' type ({id, name, color})
    // container: where to append the section element. Defaults to the top-level
    //   sidebar list. Pass a parent section's body to nest (used by Roleplay group).
    // labelText: optional label override (e.g. "Canon" for a mask identity
    //   when it renders inside its mask group). Collapse state + colors still key
    //   off the real sectionName/identity.
    _renderSection(sectionName, convos, type, extra, container = null, labelText = null) {
        const section = document.createElement('div');
        section.className = 'sidebar-section';
        section.dataset.section = sectionName;

        const hasActive = convos.some(c => c.id === App.conversationId);
        if (hasActive) section.classList.add('has-active');

        // A folder starts open only when the open chat is one of its own.
        // The owner's own taps (saved state) always win.
        let defaultCollapsed;
        if (type === 'folder') defaultCollapsed = !hasActive;
        const collapsed = this._isSectionCollapsed(sectionName, defaultCollapsed);
        if (collapsed) section.classList.add('collapsed');

        // ── Header ──
        const header = document.createElement('div');
        header.className = 'sidebar-section-header';

        if (type === 'identity') {
            header.classList.add('identity-header');
            header.dataset.identity = sectionName;
            const info = App.identities[sectionName];
            if (info) header.style.setProperty('--section-accent-rgb', info.accent_rgb);
            if (sectionName === App.currentIdentity) header.classList.add('active-identity');
        } else if (type === 'pack-night') {
            header.classList.add('pack-night-header');
        } else if (type === 'pack-hall') {
            header.classList.add('pack-hall-header');
        } else if (type === 'roleplay') {
            header.classList.add('roleplay-header');
        } else if (type === 'dnd') {
            header.classList.add('dnd-header');
        } else if (type === 'folder' && extra) {
            header.classList.add('folder-header');
            header.style.setProperty('--folder-color', extra.color || '#F2B8C6');
        }

        // Arrow + label + count
        const arrow = document.createElement('span');
        arrow.className = 'sidebar-section-arrow';
        arrow.textContent = collapsed ? '\u25B6' : '\u25BC';

        const label = document.createElement('span');
        label.className = 'sidebar-section-label';
        label.textContent = labelText || sectionName;

        const count = document.createElement('span');
        count.className = 'sidebar-section-count';
        count.textContent = convos.length > 0 ? `(${convos.length})` : '';

        header.appendChild(arrow);
        if (type === 'folder') {
            // a folder glyph that opens and closes with the section (CSS)
            const glyph = document.createElement('span');
            glyph.className = 'sidebar-folder-glyph';
            header.appendChild(glyph);
        }
        header.appendChild(label);
        header.appendChild(this._pinMark(convos));
        header.appendChild(count);

        // "+" button (hidden for Group Chats and Pack Night — aggregates — and for
        // 'other': there's no companion to start a new chat with there)
        if (type !== 'pack-hall' && type !== 'pack-night' && type !== 'other') {
            const addBtn = document.createElement('button');
            addBtn.className = 'sidebar-section-add-btn';
            addBtn.textContent = '+';
            addBtn.title = type === 'folder'
                ? `New chat in ${labelText || sectionName}`
                : `New ${sectionName} conversation`;
            addBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (type === 'identity') {
                    if (sectionName !== App.currentIdentity) {
                        App.switchIdentity(sectionName);
                    } else {
                        App.newConversation();
                    }
                    this.close();
                } else if (type === 'roleplay') {
                    App.newConversation('roleplay');
                    this.close();
                } else if (type === 'dnd') {
                    App.newConversation('dnd');
                    this.close();
                } else if (type === 'folder' && extra) {
                    App.newConversation('folder', extra.id);
                    this.close();
                }
            });
            header.appendChild(addBtn);
        }

        // ⋮ menu on a folder: rename / recolour, delete
        if (type === 'folder' && extra) {
            const menuBtn = document.createElement('button');
            menuBtn.className = 'sidebar-folder-menu-btn';
            menuBtn.innerHTML = '&#x22EE;';
            menuBtn.title = `${extra.name} options`;
            menuBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                this._showFolderMenu(extra, header, menuBtn);
            });
            header.appendChild(menuBtn);
        }

        // Toggle collapse on header click
        header.addEventListener('click', () => {
            this._toggleSection(sectionName);
            const isNowCollapsed = this._isSectionCollapsed(sectionName);
            section.classList.toggle('collapsed', isNowCollapsed);
            arrow.textContent = isNowCollapsed ? '\u25B6' : '\u25BC';
        });

        section.appendChild(header);

        // ── Body ──
        const body = document.createElement('div');
        body.className = 'sidebar-section-body';

        if (convos.length === 0) {
            const empty = document.createElement('div');
            empty.className = 'sidebar-section-empty';
            const emptyText = {
                'pack-night': 'Pack night room not ready yet',
                'pack-hall': 'No companion-to-companion conversations yet',
                'roleplay': 'No roleplay stories yet',
                'dnd': 'No D&D campaigns yet',
                'folder': 'Empty — tap + to start a chat here, or move one in from its ⋮ menu',
            };
            empty.textContent = emptyText[type] || 'No conversations yet';
            body.appendChild(empty);
        } else {
            this._appendConvoCards(body, convos, sectionName, type);
        }

        section.appendChild(body);
        (container || this.listEl).appendChild(section);
        return section;
    },

    // Each section keeps its own pins. Pinned chats sit together on a little
    // 📌 shelf at the top of the section they already live in, and the rest
    // follow underneath in their usual order. Nothing moves anywhere else.
    _appendConvoCards(body, convos, sectionName, type) {
        const pinned = convos.filter(c => c.pinned);
        const rest = convos.filter(c => !c.pinned);
        let target = body;
        if (pinned.length > 0) {
            const shelf = document.createElement('div');
            shelf.className = 'sidebar-pinned-shelf';
            if (rest.length > 0) shelf.classList.add('has-rest');
            const tag = document.createElement('div');
            tag.className = 'sidebar-pinned-shelf-label';
            tag.textContent = '📌 Pinned';
            shelf.appendChild(tag);
            body.appendChild(shelf);
            target = shelf;
        }
        [...pinned, ...rest].forEach(convo => {
            if (!convo.pinned) target = body;
            target.appendChild(this._renderConvoCard(convo, sectionName, type));
        });
    },

    // A tiny 📌 beside a CLOSED section's name, so it still says it holds pins
    // (CSS hides it when the section is open; the shelf says it then). Glyph
    // only, no number: on a phone every pixel goes to the folder's name.
    // Empty (and invisible) when nothing in it is pinned.
    _pinMark(convos) {
        const mark = document.createElement('span');
        mark.className = 'sidebar-section-pins';
        const n = convos.filter(c => c.pinned).length;
        if (n > 0) {
            mark.textContent = '📌';
            mark.title = n === 1 ? '1 pinned chat' : `${n} pinned chats`;
        }
        return mark;
    },

    /* ── Roleplay parent group — contains nested mask identity sections ── */
    // roleplayIdentityNames: identity names that are character masks
    // groups: the grouped conversations map (so we can find each mask's chats + any
    //         session_type='roleplay' conversations to render flat in the parent body)
    _renderRoleplayGroup(roleplayIdentityNames, groups) {
        const sectionName = 'Roleplay';
        const sessionConvos = groups['_roleplay'] || [];

        // If a roleplay identity is the currently-active identity, the parent group
        // should default to expanded (so the active mask is visible).
        const activeIsRoleplay = roleplayIdentityNames.includes(App.currentIdentity);

        // Build a faux convo list for header counting: sum of all mask convos + session convos.
        let totalCount = sessionConvos.length;
        const insideRoleplay = [...sessionConvos];
        roleplayIdentityNames.forEach(name => {
            totalCount += (groups[name] || []).length;
            insideRoleplay.push(...(groups[name] || []));
        });

        const section = document.createElement('div');
        section.className = 'sidebar-section roleplay-group';
        section.dataset.section = sectionName;

        // Respect saved collapsed state, but force-expand if active mask is inside
        let collapsed = this._isSectionCollapsed(sectionName);
        if (activeIsRoleplay) collapsed = false;
        if (collapsed) section.classList.add('collapsed');

        // ── Header ──
        const header = document.createElement('div');
        header.className = 'sidebar-section-header roleplay-header';

        const arrow = document.createElement('span');
        arrow.className = 'sidebar-section-arrow';
        arrow.textContent = collapsed ? '▶' : '▼';

        const label = document.createElement('span');
        label.className = 'sidebar-section-label';
        label.textContent = sectionName;

        const count = document.createElement('span');
        count.className = 'sidebar-section-count';
        count.textContent = totalCount > 0 ? `(${totalCount})` : '';

        header.appendChild(arrow);
        header.appendChild(label);
        header.appendChild(this._pinMark(insideRoleplay));
        header.appendChild(count);

        // "+" button on the parent creates a new generic roleplay-session conversation
        const addBtn = document.createElement('button');
        addBtn.className = 'sidebar-section-add-btn';
        addBtn.textContent = '+';
        addBtn.title = 'New roleplay conversation';
        addBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            App.newConversation('roleplay');
            this.close();
        });
        header.appendChild(addBtn);

        header.addEventListener('click', () => {
            this._toggleSection(sectionName);
            const isNowCollapsed = this._isSectionCollapsed(sectionName);
            section.classList.toggle('collapsed', isNowCollapsed);
            arrow.textContent = isNowCollapsed ? '▶' : '▼';
        });

        section.appendChild(header);

        // ── Body ──
        const body = document.createElement('div');
        body.className = 'sidebar-section-body roleplay-group-body';

        // First: any session_type='roleplay' conversations as flat cards
        if (sessionConvos.length > 0) {
            this._appendConvoCards(body, sessionConvos, sectionName, 'roleplay');
        }

        // Then: nested mask identity sub-sections.
        // Masks that share a config "group" (e.g. three variants that all carry
        // group: "Ranger") cluster under one collapsible group header, with each
        // chat row showing its short group_label ("Canon", "Scout", "Captain").
        // Ungrouped masks render exactly as before.
        if (roleplayIdentityNames.length > 0) {
            // Build render units: solo masks + one unit per mask group.
            const units = [];
            const seenGroups = new Set();
            roleplayIdentityNames.forEach(name => {
                const g = (App.identities[name] || {}).group;
                if (g) {
                    if (!seenGroups.has(g)) {
                        seenGroups.add(g);
                        units.push({
                            group: g,
                            members: roleplayIdentityNames.filter(
                                n => (App.identities[n] || {}).group === g
                            ),
                        });
                    }
                } else {
                    units.push({ name });
                }
            });

            // Active mask (or the group containing it) floats to the top.
            const isActiveUnit = (u) => u.name
                ? u.name === App.currentIdentity
                : u.members.includes(App.currentIdentity);
            units.sort((a, b) => (isActiveUnit(b) ? 1 : 0) - (isActiveUnit(a) ? 1 : 0));

            units.forEach(u => {
                if (u.name) {
                    const nested = this._renderSection(
                        u.name,
                        groups[u.name] || [],
                        'identity',
                        null,
                        body,
                    );
                    if (nested) nested.classList.add('nested');
                } else {
                    this._renderMaskGroup(u.group, u.members, groups, body);
                }
            });
        }

        // Empty state — no session convos AND no mask identities present
        if (sessionConvos.length === 0 && roleplayIdentityNames.length === 0) {
            const empty = document.createElement('div');
            empty.className = 'sidebar-section-empty';
            empty.textContent = 'No roleplay stories yet';
            body.appendChild(empty);
        }

        section.appendChild(body);
        this.listEl.appendChild(section);
    },

    /* ── Mask group — one character with several chat variants (e.g. Ranger:
       Canon / Scout / Captain) nested under a single header inside the
       Roleplay group. Members come from config "group"/"group_label". ── */
    _renderMaskGroup(groupName, memberNames, groups, container) {
        // Collapse-state key is namespaced so it can't collide with an identity
        // section that shares the group's name (e.g. a "Ranger" identity).
        const stateKey = 'group:' + groupName;
        const activeInside = memberNames.includes(App.currentIdentity);

        let totalCount = 0;
        const insideGroup = [];
        memberNames.forEach(name => {
            totalCount += (groups[name] || []).length;
            insideGroup.push(...(groups[name] || []));
        });

        const section = document.createElement('div');
        section.className = 'sidebar-section nested mask-group';
        section.dataset.section = stateKey;

        let collapsed = this._isSectionCollapsed(stateKey);
        if (activeInside) collapsed = false;
        if (collapsed) section.classList.add('collapsed');

        const header = document.createElement('div');
        header.className = 'sidebar-section-header roleplay-header mask-group-header';
        // Tint the group header with the lead member's accent (first member).
        const leadInfo = App.identities[memberNames[0]];
        if (leadInfo) header.style.setProperty('--section-accent-rgb', leadInfo.accent_rgb);

        const arrow = document.createElement('span');
        arrow.className = 'sidebar-section-arrow';
        arrow.textContent = collapsed ? '▶' : '▼';

        const label = document.createElement('span');
        label.className = 'sidebar-section-label';
        label.textContent = groupName;

        const count = document.createElement('span');
        count.className = 'sidebar-section-count';
        count.textContent = totalCount > 0 ? `(${totalCount})` : '';

        header.appendChild(arrow);
        header.appendChild(label);
        header.appendChild(this._pinMark(insideGroup));
        header.appendChild(count);

        header.addEventListener('click', () => {
            this._toggleSection(stateKey);
            const isNowCollapsed = this._isSectionCollapsed(stateKey);
            section.classList.toggle('collapsed', isNowCollapsed);
            arrow.textContent = isNowCollapsed ? '▶' : '▼';
        });

        section.appendChild(header);

        const body = document.createElement('div');
        body.className = 'sidebar-section-body mask-group-body';

        // Active variant first, then the rest — each labeled with its group_label.
        const ordered = [...memberNames].sort((a, b) =>
            (b === App.currentIdentity ? 1 : 0) - (a === App.currentIdentity ? 1 : 0));
        ordered.forEach(name => {
            const info = App.identities[name] || {};
            const nested = this._renderSection(
                name,
                groups[name] || [],
                'identity',
                null,
                body,
                info.group_label || name,
            );
            if (nested) nested.classList.add('nested');
        });

        section.appendChild(body);
        container.appendChild(section);
    },

    // Inside a companion's own group a row would begin "Avery - October 24, 2026"
    // under a header that already says Avery. Show the date (and the "(2)") and
    // give the preview the room. The name stays on rows that sit on shared shelves
    // (Pinned, folders), where it tells the owner whose it is.
    _rowTitle(title, sectionName, sectionType) {
        const full = title || 'Untitled';
        if (sectionType !== 'identity' || !sectionName) return full;
        const name = String(sectionName).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        const m = full.match(new RegExp('^' + name + '\\s*[-\\u2013\\u2014]\\s*(.+)$', 'i'));
        return m ? m[1] : full;
    },

    _renderConvoCard(convo, sectionName, sectionType) {
        const card = document.createElement('div');
        card.className = 'sidebar-convo-card';
        if (convo.id === App.conversationId) card.classList.add('active');

        // Build preview text
        let preview = '';
        if (convo.last_message) {
            const prefix = convo.last_role === 'user' ? 'You: ' : '';
            preview = prefix + convo.last_message;
        }

        const pinIcon = convo.pinned ? '<span class="sidebar-pin-icon" title="Pinned">&#x1F4CC;</span> ' : '';
        card.innerHTML = `
            <div class="sidebar-convo-info">
                <div class="sidebar-convo-title">${pinIcon}${escapeHtml(this._rowTitle(convo.title, sectionName, sectionType))}</div>
                <div class="sidebar-convo-preview">${escapeHtml(preview)}</div>
            </div>
            <div class="sidebar-convo-right">
                <span class="sidebar-convo-time">${formatRelativeTime(convo.updated_at)}</span>
                <button class="sidebar-convo-menu-btn" title="Options">&#x22EE;</button>
            </div>
        `;
        if (convo.pinned) card.classList.add('pinned');

        // Session type badges
        if (convo.session_type === 'brother') {
            card.querySelector('.sidebar-convo-title').insertAdjacentHTML(
                'afterbegin', '<span class="sidebar-badge b2b">B2B</span> '
            );
        } else if (convo.session_type === 'roleplay') {
            card.querySelector('.sidebar-convo-title').insertAdjacentHTML(
                'afterbegin', '<span class="sidebar-badge rp">RP</span> '
            );
        } else if (convo.session_type === 'dnd') {
            card.querySelector('.sidebar-convo-title').insertAdjacentHTML(
                'afterbegin', '<span class="sidebar-badge dnd">DND</span> '
            );
        }

        // In Group Chats and in folders, show an identity badge since several companions mix there
        if ((sectionName === 'Group Chats' || sectionType === 'folder') && convo.identity) {
            card.querySelector('.sidebar-convo-title').insertAdjacentHTML(
                'afterbegin', `<span class="sidebar-badge identity">${escapeHtml(convo.identity.split(',')[0].trim().slice(0, 3))}</span> `
            );
        }

        // Click card -> switch conversation
        card.addEventListener('click', (e) => {
            if (e.target.closest('.sidebar-convo-menu-btn')) return;
            this._switchTo(convo.id, convo);
        });

        // Menu button
        const menuBtn = card.querySelector('.sidebar-convo-menu-btn');
        menuBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._showContextMenu(convo, card, menuBtn);
        });

        return card;
    },

    /* ── Switch conversation ── */

    _switchTo(conversationId, convo) {
        // Save draft for current conversation before switching
        Chat.saveDraft(App.conversationId);
        Chat.parkAttachmentPreview();

        // A reply still streaming in the chat being left would make
        // Chat.loadHistory skip the repaint ("stream in progress"), so the
        // theme changed but the messages didn't. Let the old reply finish
        // on the server and stop listening to it, as the identity picker does.
        if (conversationId !== App.conversationId) {
            Chat.detachActiveStream(App.conversationId);
        }

        App.conversationId = conversationId;
        App.saveState();

        const isPackNight = convo && convo.session_type === 'pack-night';

        // For companion-to-companion (session_type 'brother') conversations, use the first identity in the comma-separated list
        let identity = App.currentIdentity;
        if (convo && convo.session_type === 'brother' && convo.identity) {
            identity = convo.identity.split(',')[0].trim();
        } else if (convo && convo.identity) {
            identity = convo.identity;
        }

        // Switch to that identity visually if needed
        if (identity !== App.currentIdentity && App.identities[identity]) {
            App.currentIdentity = identity;
            App.applyIdentityTheme(identity);
            App.updateIdentityLabel();
            App.saveState();
        }

        // Pack-night uses a special placeholder so it's clear the room is active.
        const inputEl = document.getElementById('message-input');
        if (inputEl) {
            inputEl.placeholder = isPackNight
                ? 'Message the pack...'
                : `Message ${identity}...`;
        }

        App.ws.send({
            type: 'load_history',
            identity: identity,
            conversation_id: conversationId,
        });
        this.close();
    },

    /* ── Context menu (keep exactly) ── */

    _showContextMenu(convo, cardEl, btnEl) {
        this._closeContextMenu();

        const menu = document.createElement('div');
        menu.className = 'sidebar-convo-context-menu';

        const pinBtn = document.createElement('button');
        pinBtn.className = 'sidebar-context-action';
        pinBtn.textContent = convo.pinned ? 'Unpin' : 'Pin';
        pinBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._closeContextMenu();
            this._togglePin(convo);
        });

        const folderBtn = document.createElement('button');
        folderBtn.className = 'sidebar-context-action';
        folderBtn.textContent = 'Move to folder…';
        folderBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._closeContextMenu();
            this._showMoveToFolderModal(convo);
        });

        const renameBtn = document.createElement('button');
        renameBtn.className = 'sidebar-context-action';
        renameBtn.textContent = 'Rename';
        renameBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._closeContextMenu();
            this._promptRename(convo);
        });

        const deleteBtn = document.createElement('button');
        deleteBtn.className = 'sidebar-context-action danger';
        deleteBtn.textContent = 'Delete';
        deleteBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._closeContextMenu();
            this._confirmDelete(convo);
        });

        menu.appendChild(pinBtn);
        menu.appendChild(folderBtn);
        menu.appendChild(renameBtn);
        menu.appendChild(deleteBtn);
        this._floatMenu(menu, btnEl);
    },

    // Open a ⋮ menu on <body>, pinned to its button with position: fixed.
    // Inside the card it was clipped by the section body's overflow:hidden
    // (on a phone, the last pinned chat's menu showed "Unpin" and nothing
    // else). Out here no section can cut it. It opens below the
    // button, flips above it when there's no room underneath, and is kept
    // inside the screen on every side.
    _floatMenu(menu, btnEl) {
        menu.classList.add('sidebar-floating-menu');
        menu.style.visibility = 'hidden';
        document.body.appendChild(menu);

        const gap = 4, edge = 8;
        const r = btnEl.getBoundingClientRect();
        const vw = window.innerWidth || document.documentElement.clientWidth;
        const vh = (window.visualViewport && window.visualViewport.height) || window.innerHeight;
        const w = menu.offsetWidth;
        const h = menu.offsetHeight;

        let top = r.bottom + gap;
        if (top + h > vh - edge && r.top - gap - h >= edge) top = r.top - gap - h;
        top = Math.max(edge, Math.min(top, vh - edge - h));
        let left = r.right - w;
        left = Math.max(edge, Math.min(left, vw - edge - w));

        menu.style.top = `${Math.round(top)}px`;
        menu.style.left = `${Math.round(left)}px`;
        menu.style.visibility = '';

        btnEl.classList.add('visible');
        this._contextMenu = menu;
        this._contextMenuBtn = btnEl;
        // The ⋮ tap stops propagation, so the document listener never sees it
        // and this flag used to linger and eat the NEXT tap outside (the menu
        // took two taps to dismiss). Clear it once this tick is over.
        this._contextMenuJustOpened = true;
        setTimeout(() => { this._contextMenuJustOpened = false; }, 0);
    },

    _closeContextMenu() {
        if (this._contextMenu) {
            this._contextMenu.remove();
            this._contextMenu = null;
        }
        if (this._contextMenuBtn) {
            this._contextMenuBtn.classList.remove('visible');
            this._contextMenuBtn = null;
        }
    },

    /* ── Pin ── */

    async _togglePin(convo) {
        // Over HTTP so the answer comes back and the owner can see it landed. The old
        // websocket pin had no reply the sidebar listened for, so a tap that
        // never reached the server looked exactly like one that did.
        const newPinned = !convo.pinned;
        convo.pinned = newPinned;   // optimistic
        this._render();
        try {
            const res = await sendJson(`/api/messages/conversations/${convo.id}/pin`, 'PUT', { pinned: newPinned });
            await this._fetchAndRender();
            this._showActionNote(res.pinned
                ? '📌 Pinned — it stays at the top of its own section until you unpin it.'
                : 'Unpinned.');
        } catch (err) {
            convo.pinned = !newPinned;
            this._render();
            console.error('[Sidebar] Pin failed:', err);
            this._showActionError(`Couldn't ${newPinned ? 'pin' : 'unpin'} that conversation (${err.message}).`);
        }
    },

    /* ── Rename (keep exactly) ── */

    async _promptRename(convo) {
        this._showInlineModal({
            title: 'Rename conversation',
            inputValue: convo.title || '',
            confirmLabel: 'Rename',
            onConfirm: async (newTitle) => {
                if (!newTitle || newTitle === convo.title) return;
                try {
                    const res = await apiFetch(`/api/messages/conversations/${convo.id}/rename`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ title: newTitle }),
                    });
                    if (!res.ok) throw new Error(`HTTP ${res.status}`);
                    await this._fetchAndRender();
                } catch (err) {
                    console.error('[Sidebar] Rename failed:', err);
                    this._showActionError(`Couldn't rename that conversation (${err.message}).`);
                }
            },
        });
    },

    /* ── Delete (keep exactly) ── */

    async _confirmDelete(convo) {
        this._showInlineModal({
            title: `Delete "${convo.title || 'Untitled'}"?`,
            message: 'This conversation will be removed from your list.',
            confirmLabel: 'Delete',
            danger: true,
            onConfirm: async () => {
                try {
                    const res = await apiFetch(`/api/messages/conversations/${convo.id}`, {
                        method: 'DELETE',
                    });
                    // Only leave the conversation once the server confirms it's gone.
                    if (!res.ok) throw new Error(`HTTP ${res.status}`);
                    if (convo.id === App.conversationId) {
                        App.newConversation();
                    }
                    await this._fetchAndRender();
                } catch (err) {
                    console.error('[Sidebar] Delete failed:', err);
                    this._showActionError(`Couldn't delete that conversation (${err.message}). It's still here.`);
                }
            },
        });
    },

    // Surface a failed rename/delete where the owner can see it (phone, no console).
    _showActionError(text) {
        if (typeof App !== 'undefined' && typeof App._showToast === 'function') {
            App._showToast(`⚠️ ${escapeHtml(text)}`, null, null);
        }
    },

    // A quiet confirmation that something landed (pin, move to folder).
    _showActionNote(text) {
        if (typeof App !== 'undefined' && typeof App._showToast === 'function') {
            App._showToast(escapeHtml(text), null, null);
        }
    },

    /* ── Inline modal (keep exactly) ── */

    _showInlineModal({ title, message, inputValue, confirmLabel, danger, onConfirm, onRender }) {
        const existing = document.querySelector('.sidebar-modal-overlay');
        if (existing) existing.remove();

        const overlay = document.createElement('div');
        overlay.className = 'sidebar-modal-overlay';

        const modal = document.createElement('div');
        modal.className = 'sidebar-modal';

        const heading = document.createElement('div');
        heading.className = 'sidebar-modal-title';
        heading.textContent = title;
        modal.appendChild(heading);

        if (message) {
            const msg = document.createElement('div');
            msg.className = 'sidebar-modal-message';
            msg.textContent = message;
            modal.appendChild(msg);
        }

        let input = null;
        if (inputValue !== undefined) {
            input = document.createElement('input');
            input.className = 'sidebar-modal-input';
            input.type = 'text';
            input.value = inputValue;
            modal.appendChild(input);
        }

        const actions = document.createElement('div');
        actions.className = 'sidebar-modal-actions';

        const cancelBtn = document.createElement('button');
        cancelBtn.className = 'sidebar-modal-btn cancel';
        cancelBtn.textContent = 'Cancel';
        cancelBtn.addEventListener('click', () => overlay.remove());

        actions.appendChild(cancelBtn);

        if (confirmLabel !== null) {
            const confirmBtn = document.createElement('button');
            confirmBtn.className = `sidebar-modal-btn confirm${danger ? ' danger' : ''}`;
            confirmBtn.textContent = confirmLabel || 'OK';
            confirmBtn.addEventListener('click', () => {
                overlay.remove();
                onConfirm(input ? input.value.trim() : undefined);
            });
            actions.appendChild(confirmBtn);
        }

        modal.appendChild(actions);

        if (onRender) onRender(modal);

        overlay.appendChild(modal);

        overlay.addEventListener('click', (e) => {
            if (e.target === overlay) overlay.remove();
        });

        // Escape key closes modal from anywhere
        const _escHandler = (e) => {
            if (e.key === 'Escape') {
                overlay.remove();
                document.removeEventListener('keydown', _escHandler);
            }
        };
        document.addEventListener('keydown', _escHandler);

        document.body.appendChild(overlay);
        if (input) {
            input.focus();
            input.select();
            input.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    const cfm = modal.querySelector('.sidebar-modal-btn.confirm');
                    if (cfm) cfm.click();
                }
            });
        }
    },

    /* ── Folders ── */

    _renderAddFolderButton() {
        const btn = document.createElement('button');
        btn.className = 'sidebar-add-folder-btn';
        btn.textContent = '+ New Folder';
        btn.addEventListener('click', () => this._showFolderModal(null));
        this.listEl.appendChild(btn);
    },

    // Create (folder === null) or edit a folder: name + colour. afterSave gets
    // the saved folder, so "Move to folder → New folder…" can finish the move.
    _showFolderModal(folder, afterSave) {
        const PASTEL_COLORS = [
            '#F2B8C6', '#A8D8D0', '#A8B4D4', '#C5B3D4', '#F0DFA0', '#E8E0D0',
            '#F0B0A0', '#B0D8B0', '#D0C0E0', '#F0D0B0', '#A0D0E8', '#E0C8A0',
        ];

        // Use closure to track selected color across render and confirm
        let selectedColor = (folder && folder.color) || PASTEL_COLORS[0];

        this._showInlineModal({
            title: folder ? 'Edit folder' : 'New folder',
            message: folder
                ? 'Rename it or pick a new colour.'
                : 'A kept place for one thread of thought: a project, a topic, anything. Chats in a folder are never tidied away.',
            inputValue: folder ? (folder.name || '') : '',
            confirmLabel: folder ? 'Save' : 'Create',
            onRender: (modal) => {
                const picker = document.createElement('div');
                picker.className = 'sidebar-color-picker';

                PASTEL_COLORS.forEach(color => {
                    const swatch = document.createElement('button');
                    swatch.type = 'button';
                    swatch.className = 'sidebar-color-swatch';
                    if (color.toLowerCase() === selectedColor.toLowerCase()) swatch.classList.add('selected');
                    swatch.style.background = color;
                    swatch.addEventListener('click', (e) => {
                        e.preventDefault();
                        selectedColor = color;
                        picker.querySelectorAll('.sidebar-color-swatch').forEach(s => s.classList.remove('selected'));
                        swatch.classList.add('selected');
                    });
                    picker.appendChild(swatch);
                });

                const actions = modal.querySelector('.sidebar-modal-actions');
                modal.insertBefore(picker, actions);
            },
            onConfirm: async (name) => {
                if (!name) return;
                try {
                    const res = folder
                        ? await sendJson(`/api/messages/folders/${folder.id}`, 'PUT', { name, color: selectedColor })
                        : await sendJson('/api/messages/folders', 'POST', { name, color: selectedColor });
                    const saved = res.folder;
                    if (!folder && saved) {
                        // A brand-new folder opens to show where its chats will go.
                        this._collapseState['folder:' + saved.id] = false;
                        this._saveCollapseState();
                    }
                    await this._fetchAndRender();
                    if (afterSave) afterSave(saved);
                } catch (err) {
                    console.error('[Sidebar] Folder save failed:', err);
                    this._showActionError(`Couldn't save that folder (${err.message}).`);
                }
            },
        });
    },

    _showFolderMenu(folder, headerEl, btnEl) {
        this._closeContextMenu();

        const menu = document.createElement('div');
        menu.className = 'sidebar-convo-context-menu sidebar-folder-context-menu';

        const editBtn = document.createElement('button');
        editBtn.className = 'sidebar-context-action';
        editBtn.textContent = 'Rename / colour';
        editBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._closeContextMenu();
            this._showFolderModal(folder);
        });

        const newChatBtn = document.createElement('button');
        newChatBtn.className = 'sidebar-context-action';
        newChatBtn.textContent = 'New chat here';
        newChatBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._closeContextMenu();
            App.newConversation('folder', folder.id);
            this.close();
        });

        const deleteBtn = document.createElement('button');
        deleteBtn.className = 'sidebar-context-action danger';
        deleteBtn.textContent = 'Delete folder';
        deleteBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            this._closeContextMenu();
            this._confirmDeleteFolder(folder);
        });

        menu.appendChild(editBtn);
        menu.appendChild(newChatBtn);
        menu.appendChild(deleteBtn);
        this._floatMenu(menu, btnEl);
    },

    _confirmDeleteFolder(folder) {
        this._showInlineModal({
            title: `Delete "${folder.name}"?`,
            message: 'Only the folder goes. Its conversations stay, back under their companion.',
            confirmLabel: 'Delete',
            danger: true,
            onConfirm: async () => {
                try {
                    await fetchJson(`/api/messages/folders/${folder.id}`, { method: 'DELETE' });
                    delete this._collapseState['folder:' + folder.id];
                    this._saveCollapseState();
                    await this._fetchAndRender();
                } catch (err) {
                    console.error('[Sidebar] Folder delete failed:', err);
                    this._showActionError(`Couldn't delete that folder (${err.message}).`);
                }
            },
        });
    },

    async _moveToFolder(convo, folderId) {
        try {
            await sendJson(`/api/messages/conversations/${convo.id}/folder`, 'PUT', { folder_id: folderId });
            if (folderId) {
                this._collapseState['folder:' + folderId] = false;
                this._saveCollapseState();
            }
            await this._fetchAndRender();
            const target = folderId ? this._folders.find(f => f.id === folderId) : null;
            this._showActionNote(target
                ? `📂 Moved to ${target.name}`
                : 'Taken out of its folder.');
        } catch (err) {
            console.error('[Sidebar] Move to folder failed:', err);
            this._showActionError(`Couldn't move that conversation (${err.message}).`);
        }
    },

    _showMoveToFolderModal(convo) {
        this._showInlineModal({
            title: 'Move to folder',
            message: this._folders.length ? undefined : 'No folders yet — make the first one.',
            confirmLabel: null,
            onRender: (modal) => {
                const list = document.createElement('div');
                list.className = 'sidebar-folder-pick';
                const closeModal = () => {
                    const overlay = modal.closest('.sidebar-modal-overlay');
                    if (overlay) overlay.remove();
                };

                this._folders.forEach(f => {
                    const b = document.createElement('button');
                    b.type = 'button';
                    b.className = 'sidebar-folder-pick-btn';
                    if (convo.folder === f.id) b.classList.add('current');
                    b.style.setProperty('--folder-color', f.color || '#F2B8C6');
                    b.innerHTML = `<span class="sidebar-folder-dot"></span>${escapeHtml(f.name)}`;
                    if (convo.folder === f.id) b.innerHTML += '<span class="sidebar-folder-pick-here">here</span>';
                    b.addEventListener('click', () => {
                        closeModal();
                        if (convo.folder !== f.id) this._moveToFolder(convo, f.id);
                    });
                    list.appendChild(b);
                });

                if (convo.folder) {
                    const out = document.createElement('button');
                    out.type = 'button';
                    out.className = 'sidebar-folder-pick-btn plain';
                    out.textContent = 'Take out of folder';
                    out.addEventListener('click', () => {
                        closeModal();
                        this._moveToFolder(convo, null);
                    });
                    list.appendChild(out);
                }

                const make = document.createElement('button');
                make.type = 'button';
                make.className = 'sidebar-folder-pick-btn plain';
                make.textContent = '+ New folder…';
                make.addEventListener('click', () => {
                    closeModal();
                    this._showFolderModal(null, (saved) => {
                        if (saved && saved.id) this._moveToFolder(convo, saved.id);
                    });
                });
                list.appendChild(make);

                const actions = modal.querySelector('.sidebar-modal-actions');
                modal.insertBefore(list, actions);
            },
        });
    },

    /* ── Search (keep exactly) ── */

    _clearSearch() {
        if (this._searchInput) {
            this._searchInput.value = '';
            this._searchInput.style.display = '';
        }
        this._searchResults = null;
    },

    async _runSearch(query) {
        try {
            const params = new URLSearchParams({ q: query, limit: '15' });
            const res = await apiFetch(`/api/messages/search?${params}`);
            const data = await res.json();
            this._searchResults = data.results || [];
        } catch (err) {
            console.error('[Sidebar] Search failed:', err);
            this._searchResults = [];
        }
        this._render();
    },

    _highlightQuery(text, query) {
        if (!query) return escapeHtml(text);
        // If text already contains FTS5 <mark> tags, pass them through safely
        if (text.includes('<mark>') && text.includes('</mark>')) {
            // Strip everything except <mark> tags, escape the rest
            return text
                .replace(/<mark>/g, '\x00MARK\x00')
                .replace(/<\/mark>/g, '\x00/MARK\x00')
                .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
                .replace(/\x00MARK\x00/g, '<mark class="search-highlight">')
                .replace(/\x00\/MARK\x00/g, '</mark>');
        }
        const escaped = escapeHtml(text);
        const escapedQuery = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        return escaped.replace(
            new RegExp(`(${escapedQuery})`, 'gi'),
            '<mark class="search-highlight">$1</mark>'
        );
    },

    _renderSearchResults() {
        this.listEl.innerHTML = '';
        if (!this._searchResults || this._searchResults.length === 0) {
            const empty = document.createElement('div');
            empty.className = 'sidebar-empty';
            empty.textContent = 'No results found';
            this.listEl.appendChild(empty);
            return;
        }
        const query = this._searchInput ? this._searchInput.value.trim() : '';
        this._searchResults.forEach(result => {
            const card = document.createElement('div');
            card.className = 'sidebar-convo-card';
            if (result.conversation_id === App.conversationId) card.classList.add('active');

            card.innerHTML = `
                <div class="sidebar-convo-info">
                    <div class="sidebar-convo-title">${this._highlightQuery(result.conversation_title || 'Untitled', query)}</div>
                    <div class="sidebar-convo-preview sidebar-search-snippet">${this._highlightQuery(result.snippet || '', query)}</div>
                </div>
                <div class="sidebar-convo-right">
                    <span class="sidebar-convo-time">${formatRelativeTime(result.created_at)}</span>
                </div>
            `;

            if (result.identity) {
                card.querySelector('.sidebar-convo-title').insertAdjacentHTML(
                    'afterbegin', `<span class="sidebar-badge identity">${escapeHtml(result.identity.slice(0, 3))}</span> `
                );
            }

            card.addEventListener('click', () => {
                this._switchTo(result.conversation_id, { identity: result.identity });
            });
            this.listEl.appendChild(card);
        });
    },
};
