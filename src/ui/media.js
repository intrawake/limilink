'use strict';

function previewKind(item) {
    if (item.mime.startsWith('image/')) return 'img';
    if (item.mime.startsWith('audio/')) return 'audio';
    if (item.mime !== 'application/octet-stream') return null;
    if (/\.(mp4|m4v|webm|mov|ogv)$/i.test(item.name)) return 'video';
    if (/\.html?$/i.test(item.name)) return 'demo';
    return null;
}

function demoUrl(item) {
    return `/demo.html#${encodeURIComponent(item.session_id)}/${item.id}`;
}

function demoLink(item) {
    const link = document.createElement('a');
    link.href = demoUrl(item);
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = 'Open demo';
    link.setAttribute('aria-label', `Open demo ${item.name}`);
    return link;
}

function showPinDialog(dialog) {
    const depth = (history.state?.pinDepth ?? 0) + 1;
    history.pushState({pinDepth: depth}, '');
    const back = event => {
        if ((event.state?.pinDepth ?? 0) < depth) dialog.close();
    };
    window.addEventListener('popstate', back);
    dialog.addEventListener('close', () => {
        window.removeEventListener('popstate', back);
        dialog.remove();
        if (history.state?.pinDepth === depth) history.back();
    }, {once: true});
    document.body.append(dialog);
    dialog.showModal();
}

function openDemo(url) {
    const dialog = document.createElement('dialog');
    dialog.id = 'media-demo';
    dialog.setAttribute('aria-label', 'HTML demo');
    const viewer = document.createElement('iframe');
    viewer.title = 'Demo viewer';
    viewer.referrerPolicy = 'no-referrer';
    viewer.addEventListener('load', () => {
        // A missing viewer document has no Close button of its own.
        if (dialog.open && !viewer.contentDocument?.getElementById('exit')) dialog.close('unavailable');
    }, {once: true});
    dialog.addEventListener('close', () => {
        if (dialog.returnValue === 'unavailable') notice('Pin unavailable.');
    }, {once: true});
    viewer.src = url;
    dialog.append(viewer);
    showPinDialog(dialog);
}

function previewPin(card) {
    const {item, kind} = card;
    if (!kind || card.preview?.open) return;
    if (kind === 'demo') return openDemo(demoUrl(item));
    const dialog = document.createElement('dialog');
    dialog.id = 'media-preview';
    dialog.setAttribute('aria-label', item.name);
    const title = document.createElement('strong');
    title.textContent = item.name;
    const close = document.createElement('button');
    close.className = 'quiet-button'; close.textContent = 'Close';
    close.onclick = () => dialog.close();
    card.player?.pause();
    const content = document.createElement(kind);
    content.onerror = () => {
        const message = document.createElement('p');
        message.textContent = 'Preview unavailable. You can download the original from Pins.';
        content.replaceWith(message);
    };
    dialog.addEventListener('close', () => {
        content.onerror = null;
        content.removeAttribute('src');
        if (kind !== 'img') { content.pause(); content.load(); }
        if (card.preview === dialog) card.preview = null;
    }, {once: true});
    if (kind === 'img') content.alt = item.name;
    else { content.controls = true; content.playsInline = true; content.preload = 'none'; }
    dialog.append(title, close, content);
    card.preview = dialog;
    showPinDialog(dialog);
    content.src = item.url;
    if (kind !== 'img') content.play().catch(() => {}); // Native controls remain available.
}

class SessionMediaShelf {
    constructor() {
        this.panel = document.getElementById('session-media');
        this.summary = document.getElementById('media-summary');
        this.status = document.getElementById('media-status');
        this.list = document.getElementById('media-items');
        this.actionStatus = document.getElementById('media-action-status');
        this.uploadButton = document.getElementById('media-upload');
        this.filePicker = document.getElementById('media-file');
        this.trashPanel = document.getElementById('media-trash');
        this.trashLabel = document.getElementById('media-trash-label');
        this.trashList = document.getElementById('media-trash-items');
        this.emptyButton = document.getElementById('media-empty');
        this.clearButton = document.getElementById('media-clear');
        // Older app shells don't have the bulk action. Keep link and panel handlers live.
        this.clearButton?.addEventListener('click', () => this.deleteUnstarred());
        this.trash = [];
        let pickerGeneration;
        this.uploadButton.addEventListener('click', () => {
            pickerGeneration = this.generation;
            this.filePicker.click();
        });
        this.filePicker.addEventListener('change', () => {
            const file = this.filePicker.files[0];
            this.filePicker.value = '';
            if (!file) return;
            if (pickerGeneration !== this.generation) {
                this.actionStatus.textContent = 'Conversation changed. Choose the file again to upload it here.';
                return;
            }
            void this.upload(file);
        });
        this.emptyButton.addEventListener('click', () => { void this.emptyTrash(); });
        this.session = null; this.generation = 0; this.revision = null;
        this.request = null; this.cards = new Map(); this.open = false;
        this.toggle = document.getElementById('media-toggle');
        this.close = document.getElementById('media-close');
        this.backdrop = document.getElementById('media-backdrop');
        this.overlay = matchMedia('(max-width: 1180px)');
    }
    updateOverlay() {
        const modal = this.open && this.overlay.matches;
        const activityModal = !document.getElementById('activity-panel').hidden && this.overlay.matches;
        this.backdrop.hidden = !modal;
        document.getElementById('conversation').inert = modal || activityModal || app.classList.contains('sidebar-open');
        document.getElementById('session-sidebar').inert = modal || activityModal || (mobile.matches && !app.classList.contains('sidebar-open'));
        this.panel.setAttribute('role', modal ? 'dialog' : 'complementary');
        if (modal) this.panel.setAttribute('aria-modal', 'true'); else this.panel.removeAttribute('aria-modal');
    }
    setOpen(value, panelEvent) {
        this.open = value; this.panel.hidden = !value;
        if (!panelEvent) document.dispatchEvent(new CustomEvent('limilink:panel', {detail: value ? 'pins' : null}));
        if (value && this.overlay.matches && typeof setDrawer === 'function') setDrawer(false, false);
        this.toggle.setAttribute('aria-expanded', String(value));
        this.updateOverlay();
        if (value) { this.close.focus({preventScroll:true}); void this.refresh(); }
        else if (!panelEvent?.detail) this.toggle.focus({preventScroll:true});
    }
    cancel() {
        if (!this.request) return;
        clearTimeout(this.request.timeout); this.request.controller.abort(); this.request = null;
    }
    stop(card) {
        card.preview?.close();
        if (card.player) { card.player.pause(); card.player.removeAttribute('src'); card.player.load(); }
        card.node.remove();
    }
    changed() {
        if (this.session === currentSession) { void this.refresh(); return; }
        document.getElementById('media-demo')?.close?.();
        document.getElementById('media-preview')?.close?.();
        this.cancel(); ++this.generation;
        for (const card of this.cards.values()) this.stop(card);
        this.cards.clear(); this.list.replaceChildren();
        this.session = currentSession; this.revision = null;
        this.pending = 0;
        if (this.clearButton) this.clearButton.hidden = true;
        this.trashPanel.open = false;
        this.renderTrash([]);
        this.emptyButton.disabled = false;
        this.uploadButton.disabled = !this.session;
        this.actionStatus.textContent = '';
        this.summary.textContent = 'Pins'; this.toggle.textContent = 'Pins';
        this.status.textContent = this.session ? 'Loading pins…' : 'Choose a conversation.';
        void this.refresh();
    }
    valid(item, id) {
        const types = ['image/png','image/jpeg','image/gif','image/webp','audio/mpeg','audio/wav','audio/ogg','audio/mp4','audio/flac','application/octet-stream'];
        return item && item.version === 1 && item.session_id === id && /^[0-9a-f]{32}$/.test(item.id)
            && (item.starred === undefined || typeof item.starred === 'boolean')
            && types.includes(item.mime) && typeof item.name === 'string' && item.name.length > 0 && [...item.name].length <= 160
            && Number.isInteger(item.size) && item.size > 0 && item.size <= 64 * 1024**2
            && /^[0-9a-f]{64}$/.test(item.sha256) && Number.isFinite(item.created_at) && item.created_at > 0
            && item.url === `/sessions/${encodeURIComponent(id)}/media/${item.id}/content`
            && item.download_url === item.url + '?download=1';
    }
    card(item) {
        const node = document.createElement('figure');
        const title = document.createElement('figcaption');
        const size = item.size >= 1024**2 ? `${(item.size / 1024**2).toFixed(1)} MiB` : `${(item.size / 1024).toFixed(1)} KiB`;
        title.textContent = `${item.name} · ${size}`;
        let player = null;
        if (item.mime.startsWith('audio/')) {
            player = document.createElement('audio');
            player.controls = true; player.preload = 'none'; player.src = item.url;
            node.append(player);
            player.onerror = () => {
                if (!player.hasAttribute('src')) return;
                const fallback = document.createElement('small');
                fallback.textContent = 'Playback unavailable. Download the original instead.';
                node.append(fallback);
            };
        }
        const download = document.createElement('a');
        download.href = item.download_url; download.download = item.name; download.textContent = 'Download';
        const remove = this.button('Delete', `Delete pin ${item.name}`, () => {
            void this.changePin(card.item, remove, false);
        });
        const star = this.button('☆', `Star ${item.name}`, () => {
            if (this.cards.get(item.id) !== card) return;
            void this.mutate(star, `/${item.id}/star?starred=${!card.item.starred}`, {method:'PUT'}, 'Star');
        });
        star.className = 'icon-button media-star';
        remove.className = 'quiet-button media-remove';
        const card = {node, player, item, remove, star, kind: previewKind(item)};
        const actions = document.createElement('div'); actions.className = 'media-actions';
        actions.append(star);
        if (card.kind === 'demo') actions.append(demoLink(item));
        else if (card.kind && !player) {
            const label = card.kind === 'video' ? 'Play' : 'View';
            actions.append(this.button(label, `${label} ${item.name}`, () => previewPin(card)));
        }
        actions.append(remove);
        if ('popover' in download) {
            download.id = 'download-' + item.id;
            download.popover = 'auto';
            download.addEventListener('click', () => download.hidePopover());
            const more = this.button('⋯', `More actions for ${item.name}`);
            more.className = 'icon-button';
            more.setAttribute('popovertarget', download.id);
            actions.append(more);
        }
        actions.append(download);
        node.append(title, actions);
        return card;
    }
    render(items) {
        const sorted = [...items].sort((a, b) => b.created_at - a.created_at || b.id.localeCompare(a.id));
        const ids = new Set(sorted.map(item => item.id));
        // Insert new cards in chronological position; never move/restart an existing audio node.
        for (const [id, card] of this.cards) if (!ids.has(id)) { this.stop(card); this.cards.delete(id); }
        let next = null;
        for (const item of sorted.reverse()) {
            if (!this.cards.has(item.id)) {
                const card = this.card(item); this.cards.set(item.id, card); this.list.insertBefore(card.node, next);
            }
            const card = this.cards.get(item.id);
            card.item = item;
            card.star.hidden = item.starred === undefined;
            card.star.textContent = item.starred ? '★' : '☆';
            card.star.setAttribute('aria-pressed', String(!!item.starred));
            next = card.node;
        }
        this.summary.textContent = `Pins (${items.length})`;
        this.toggle.textContent = `Pins (${items.length})`;
        this.status.textContent = items.length ? '' : 'No pins yet.';
    }
    unstarredIds() {
        return [...this.cards.values()].filter(card => card.item.starred === false).map(card => card.item.id);
    }
    updateBulk() {
        if (!this.clearButton) return;
        const count = this.unstarredIds().length;
        this.clearButton.hidden = !count;
        this.clearButton.disabled = !!this.pending || !this.revision;
        this.clearButton.textContent = `Delete unstarred (${count})`;
    }
    deleteUnstarred() {
        const ids = this.unstarredIds();
        if (!ids.length) return;
        return this.mutate(this.clearButton, '/trash/unstarred',
            {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ids})},
            'Delete unstarred');
    }
    button(label, name, action) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'quiet-button';
        button.textContent = label;
        button.setAttribute('aria-label', name);
        if (action) button.addEventListener('click', action);
        return button;
    }
    renderTrash(items) {
        if (items.length === this.trash.length && items.every((item, i) => item.id === this.trash[i].id)) return;
        this.trash = items;
        this.trashPanel.hidden = !items.length;
        this.trashLabel.textContent = `Trash (${items.length})`;
        this.trashList.replaceChildren();
        for (const item of items) {
            const row = document.createElement('li');
            const title = document.createElement('span');
            title.textContent = item.name;
            const restore = this.button('Restore', `Restore ${item.name}`, () => {
                void this.changePin(item, restore, true);
            });
            row.append(title, restore);
            this.trashList.append(row);
        }
    }
    changePin(item, button, restore) {
        if (item.session_id !== this.session) return;
        return this.mutate(button, `/${item.id}${restore ? '/restore' : ''}`,
            {method: restore ? 'POST' : 'DELETE'}, restore ? 'Restore' : 'Move to Trash', () => {
                const active = [...this.cards.values()].map(card => card.item);
                this.render(restore ? [...active, item] : active.filter(other => other.id !== item.id));
                this.renderTrash(restore ? this.trash.filter(other => other.id !== item.id)
                    : this.trash.some(other => other.id === item.id) ? this.trash : [...this.trash, item]);
            });
    }
    emptyTrash() {
        if (this.emptyButton.disabled || !this.trash.length) return;
        const ids = this.trash.map(item => item.id);
        if (!confirm(`Permanently delete ${ids.length} ${ids.length === 1 ? 'file' : 'files'} from Trash?`)) return;
        return this.mutate(this.emptyButton, '/trash/empty',
            {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ids})},
            'Empty Trash', () => this.renderTrash(this.trash.filter(item => !ids.includes(item.id))));
    }
    upload(file) {
        if (file.size === 0 || file.size > 64 * 1024**2) {
            this.actionStatus.textContent = 'Choose a nonempty file up to 64 MiB.';
            return;
        }
        let rid;
        try { rid = newSendId(); }
        catch { this.actionStatus.textContent = 'Could not identify the upload.'; return; }
        const query = new URLSearchParams({filename:file.name, allow_file:'true'});
        return this.mutate(this.uploadButton, `/${rid}?${query}`,
            {method:'PUT', body:file, headers:{'Content-Type':'application/octet-stream'}},
            'Upload', null, 125000);
    }
    async mutate(button, path, options, label, apply, timeoutMs = 8000) {
        const id = this.session, generation = this.generation;
        if (!id || id !== currentSession || button.disabled) return;
        const focused = document.activeElement === button;
        button.disabled = true;
        ++this.pending;
        this.updateBulk();
        this.actionStatus.textContent = label === 'Upload' ? 'Uploading…' : '';
        this.cancel();
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), timeoutMs);
        const owned = () => this.session === id && this.generation === generation;
        try {
            const response = await fetch(`/sessions/${encodeURIComponent(id)}/media${path}`,
                {...options, signal:controller.signal});
            if (!response.ok) {
                const data = await response.json();
                throw Error(typeof data.detail === 'string' ? data.detail : 'Request failed.');
            }
            if (!owned()) return;
            this.cancel();
            apply?.();
            this.revision = null;
            if (this.open && focused && (!button.isConnected || !button.getClientRects().length)
                && (document.activeElement === button || document.activeElement === document.body)) {
                this.close.focus({preventScroll:true});
            }
            this.actionStatus.textContent = '';
            void this.refresh();
        } catch (error) {
            if (owned()) this.actionStatus.textContent =
                `${label} not confirmed: ${controller.signal.aborted ? 'request timed out' : error.message}`;
        } finally {
            clearTimeout(timeout);
            if (owned()) {
                button.disabled = false;
                --this.pending;
                this.updateBulk();
            }
        }
    }
    async refresh() {
        if (!this.session || this.request || document.visibilityState !== 'visible') return;
        const id = this.session, generation = this.generation;
        const controller = new AbortController();
        const request = {controller, timeout:setTimeout(() => controller.abort(), 8000)};
        this.request = request;
        const owned = () => this.request === request && this.session === id && this.generation === generation;
        const valid = () => owned() && !controller.signal.aborted;
        try {
            const query = this.revision ? '?revision=' + encodeURIComponent(this.revision) : '';
            const response = await fetch(`/sessions/${encodeURIComponent(id)}/media${query}`, {cache:'no-store',signal:controller.signal});
            const data = await response.json();
            if (!valid()) return;
            if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Media request failed.');
            if (!/^[0-9a-f]{64}$/.test(data.revision)) throw Error('Incomplete media snapshot.');
            if (data.unchanged === true) {
                if (data.revision !== this.revision) throw Error('Unknown media snapshot.');
                this.status.textContent = this.cards.size ? '' : 'No pins yet.';
                return;
            }
            if (!Array.isArray(data.media) || !Array.isArray(data.trash)) throw Error('Incomplete media snapshot.');
            const all = [...data.media, ...data.trash];
            if (all.length > 128 || new Set(all.map(item => item?.id)).size !== all.length
                || !all.every(item => this.valid(item,id))) throw Error('Incomplete media snapshot.');
            for (const item of data.media) {
                const old = this.cards.get(item.id)?.item;
                if (old && ['name','mime','size','sha256','created_at'].some(key => old[key] !== item[key])) throw Error('Published media changed unexpectedly.');
            }
            this.render(data.media); this.renderTrash(data.trash); this.revision = data.revision;
            this.updateBulk();
        } catch (error) {
            if (owned()) { this.status.textContent = `Media unavailable: ${controller.signal.aborted ? 'check timed out' : error.message} Existing pins were not cleared.`; }
        } finally {
            clearTimeout(request.timeout);
            if (this.request === request) this.request = null;
        }
    }
}

const sessionMediaShelf = new SessionMediaShelf();
let pinClick = 0;
document.addEventListener('click', async event => {
    const link = event.target.closest('a');
    if (!link || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    if (link.href.startsWith(location.origin + '/demo.html#')) {
        event.preventDefault();
        openDemo(link.href);
        return;
    }
    if (!link.closest('#chat-container') || link.origin !== location.origin || link.search || link.hash
        || !currentSession || sessionMediaShelf.session !== currentSession) return;
    const canonical = /^\/sessions\/([^/]+)\/media\/([^/]+)\/content\/?$/.exec(link.pathname);
    const id = canonical?.[2] ?? /^\/\.media\/([^/]+)\/data\/?$/.exec(link.pathname)?.[1];
    if (!id) return;
    event.preventDefault();
    if (!/^[a-f0-9]{32}$/.test(id)) return notice('Pin unavailable.');
    const shelf = sessionMediaShelf, generation = shelf.generation, click = ++pinClick;
    const stale = () => click !== pinClick || generation !== shelf.generation || !link.isConnected;
    if (canonical && canonical[1] !== encodeURIComponent(currentSession)) {
        // Look up just this Pin. Never put another conversation's files on our shelf.
        try {
            const owner = decodeURIComponent(canonical[1]);
            if (!/^[\p{L}\p{N}_-]+$/u.test(owner)) throw Error();
            const {media} = await api(`/sessions/${encodeURIComponent(owner)}/media/${id}`, {
                mode: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(8000),
            });
            if (stale()) return;
            if (!shelf.valid(media, owner) || media.id !== id) throw Error();
            const kind = previewKind(media);
            if (kind) previewPin({item: media, kind});
            else {
                const download = document.createElement('a');
                download.href = media.download_url; download.download = media.name;
                download.click();
            }
        } catch { if (!stale()) notice('Pin unavailable.'); }
        return;
    }
    if (!shelf.cards.has(id)) {
        // A new reply can beat the next Pins poll.
        shelf.cancel();
        await shelf.refresh();
        if (stale()) return;
    }
    const card = shelf.cards.get(id);
    if (!card) notice('Pin unavailable.');
    else if (card.kind) previewPin(card);
    else card.node.querySelector('a[download]').click();
});
document.addEventListener('limilink:session', () => sessionMediaShelf.changed());
document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') sessionMediaShelf.cancel(); else void sessionMediaShelf.refresh();
});
window.addEventListener('focus', () => { void sessionMediaShelf.refresh(); });
sessionMediaShelf.toggle.addEventListener('click', () => sessionMediaShelf.setOpen(!sessionMediaShelf.open));
sessionMediaShelf.close.addEventListener('click', () => sessionMediaShelf.setOpen(false));
sessionMediaShelf.backdrop.addEventListener('click', () => sessionMediaShelf.setOpen(false));
sessionMediaShelf.overlay.addEventListener('change', () => sessionMediaShelf.updateOverlay());
mobile.addEventListener('change', () => sessionMediaShelf.updateOverlay());
document.addEventListener('limilink:panel', event => {
    if (event.detail !== 'pins' && sessionMediaShelf.open) sessionMediaShelf.setOpen(false, event);
});
sessionMediaShelf.panel.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
        if ('popover' in sessionMediaShelf.panel && sessionMediaShelf.panel.querySelector(':popover-open')) return;
        event.preventDefault(); sessionMediaShelf.setOpen(false);
    }
    if (event.key === 'Tab' && sessionMediaShelf.overlay.matches) {
        const controls = [...sessionMediaShelf.panel.querySelectorAll('button, a, audio, summary')].filter(node => !node.disabled && node.getClientRects().length);
        const first = controls[0], last = controls.at(-1);
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    }
});
setInterval(() => { void sessionMediaShelf.refresh(); }, 3000);
sessionMediaShelf.changed();
