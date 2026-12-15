/* StreamBridge camera page. Every link is relative: it works at / and at /camera/<node>/. */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const grid = $('grid'), dlg = $('dlg'), form = $('form'), msg = $('formMsg');
  const ADMIN = document.body.dataset.admin === '1';   // viewers: no form, no Edit, no addresses
  if ($('signOut')) {                                    // standalone (2.3.0): its own sign-in
    $('signOut').addEventListener('click', () => {
      fetch('api/logout', { method: 'POST', credentials: 'same-origin', headers: { 'X-Requested-With': 'streambridge' } })
        .finally(() => { location.href = 'login'; });
    });
  }
  // Administrators: the node's Control page is EdgeShell's own page (services, hotspot,
  // power). This page only links to it, without a Referer: it can never act there.
  const seg = (location.pathname.match(/^\/camera\/([A-Za-z0-9._-]{1,100})\//) || [])[1];
  if (ADMIN && seg && $('ctlLink')) {
    $('ctlLink').href = '/nodes/control/' + encodeURIComponent(seg);
    $('ctlLink').hidden = false;
  }
  // 2.4.0: EdgeShell opens this page in a window of its own (?popup=1): a Close button,
  // and Esc closes it (after the camera form, and never while a camera is full screen).
  const POPUP = new URLSearchParams(location.search).get('popup') === '1';
  function closeWindow() {
    window.close();
    setTimeout(() => { if (!window.closed) document.title = 'Close this window · Cameras'; }, 200);
  }
  if (POPUP && $('closeWin')) {
    $('closeWin').hidden = false;
    $('closeWin').addEventListener('click', closeWindow);
  }
  document.addEventListener('keydown', (e) => {
    if (!POPUP || e.key !== 'Escape' || e.defaultPrevented || document.fullscreenElement) return;
    if (dlg && !dlg.hidden) return;                     // Esc closes the camera form first
    closeWindow();
  });
  const playing = {};               // camera id -> true while its stream is shown
  let cams = [], editing = null;

  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function api(path, method, body) {
    const opt = { method: method || 'GET', credentials: 'same-origin', headers: {} };
    if (method && method !== 'GET') opt.headers['X-Requested-With'] = 'streambridge';
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    return fetch(path, opt).then((r) => r.json().catch(() => ({ success: false, message: 'HTTP ' + r.status }))
      .then((d) => { if (!r.ok && d.success !== false) d.success = false; return d; }));
  }

  const SAY = { live: 'Live', connecting: 'Connecting...', offline: 'Offline', idle: 'Not playing', removed: 'Removed' };
  function tile(c) {
    const t = el('section', 'cam'); t.dataset.id = c.id;
    const head = el('div', 'head');
    head.appendChild(el('span', 'name', c.name));
    if (ADMIN && c.host) head.appendChild(el('span', 'where', c.host + ':' + c.port));
    const st = el('span', 'pill'); st.dataset.role = 'state'; head.appendChild(st);
    t.appendChild(head);
    const view = el('div', 'view'); view.dataset.role = 'view'; t.appendChild(view);
    const bar = el('div', 'bar');
    const play = el('button', 'btn small', 'Play'); play.type = 'button'; play.dataset.role = 'toggle';
    play.addEventListener('click', () => (playing[c.id] ? stop(c.id) : start(c.id)));
    const full = el('button', 'btn small', 'Full screen'); full.type = 'button';
    full.addEventListener('click', () => { if (view.requestFullscreen) view.requestFullscreen(); });
    const snap = el('a', 'btn small', 'Snapshot'); snap.href = 'snapshot/' + encodeURIComponent(c.id) + '.jpg'; snap.target = '_blank'; snap.rel = 'noopener';
    const edit = el('button', 'btn small', 'Edit'); edit.type = 'button'; edit.addEventListener('click', () => openForm(c));
    [play, full, snap].concat(ADMIN ? [edit] : []).forEach((b) => bar.appendChild(b));
    t.appendChild(bar);
    return t;
  }

  function draw() {
    const ids = new Set(cams.map((c) => c.id));
    [...grid.children].forEach((t) => { if (!ids.has(t.dataset.id)) { stop(t.dataset.id); t.remove(); } });
    cams.forEach((c) => {
      let t = grid.querySelector('[data-id="' + CSS.escape(c.id) + '"]');
      if (!t || t.dataset.sig !== c.name + c.host + c.port) {
        const fresh = tile(c); fresh.dataset.sig = c.name + c.host + c.port;
        if (t) grid.replaceChild(fresh, t); else grid.appendChild(fresh);
        t = fresh; showView(c.id);
      }
      const s = (c.status && c.status.state) || 'idle';
      const pill = t.querySelector('[data-role=state]');
      pill.textContent = SAY[s] || s; pill.className = 'pill ' + s;
      pill.title = (c.status && c.status.error) || '';
      const say = t.querySelector('.say');
      if (say) say.textContent = s === 'offline' ? 'Offline: ' + (c.status.error || 'no picture') + '. Retrying...'
        : s === 'connecting' ? 'Connecting to the camera...' : '';
      if (say) say.hidden = !say.textContent;
    });
    $('empty').hidden = cams.length > 0;
    if ($('addBtn')) $('addBtn').disabled = cams.length >= (window.SB_MAX || 8);
  }

  function showView(id) {
    const t = grid.querySelector('[data-id="' + CSS.escape(id) + '"]'); if (!t) return;
    const view = t.querySelector('[data-role=view]'); view.textContent = '';
    const btn = t.querySelector('[data-role=toggle]');
    if (playing[id]) {
      const img = el('img'); img.alt = 'Live picture'; img.decoding = 'async';
      img.src = 'stream/' + encodeURIComponent(id) + '.mjpg?t=' + Date.now();
      img.addEventListener('error', () => { if (playing[id]) setTimeout(() => { if (playing[id]) showView(id); }, 3000); });
      view.appendChild(img); btn.textContent = 'Stop';
      clearTimeout(playing[id].renew);
      playing[id].renew = setTimeout(() => { if (playing[id]) showView(id); }, 55 * 60 * 1000);  // streams end after an hour
    } else {
      const p = el('button', 'play', 'Play'); p.type = 'button'; p.addEventListener('click', () => start(id));
      view.appendChild(p); btn.textContent = 'Play';
    }
    const say = el('div', 'say'); say.hidden = true; view.appendChild(say);
  }
  function start(id) { playing[id] = playing[id] || {}; showView(id); }
  function stop(id) {
    if (playing[id]) clearTimeout(playing[id].renew);
    delete playing[id];
    const t = grid.querySelector('[data-id="' + CSS.escape(id) + '"]');
    if (t) { const img = t.querySelector('img'); if (img) img.src = ''; showView(id); }
  }

  function load() {
    return api('api/cameras').then((d) => {
      if (!d.success) { grid.textContent = d.message || 'Could not read the cameras.'; return; }
      window.SB_MAX = d.max; cams = d.cameras; draw();
    }).catch(() => {});
  }

  // ---------------------------------------------------------------- the form
  function openForm(c) {
    editing = c || null;
    form.reset(); msg.textContent = ''; msg.className = 'msg';
    $('dlgTitle').textContent = c ? 'Edit ' + c.name : 'Add camera';
    $('delBtn').hidden = !c; $('clearRow').hidden = !(c && c.has_password);
    $('pw').placeholder = c && c.has_password ? 'unchanged (saved)' : '';
    if (c) ['name', 'brand', 'host', 'port', 'path', 'username'].forEach((k) => { form.elements[k].value = c[k] == null ? '' : c[k]; });
    else { form.elements.brand.value = 'tapo'; form.elements.path.value = 'stream2'; }
    dlg.hidden = false; form.elements.name.focus();
  }
  function closeForm() { dlg.hidden = true; editing = null; }
  function values() {
    const v = {}; ['name', 'brand', 'host', 'port', 'path', 'username', 'password'].forEach((k) => { v[k] = form.elements[k].value; });
    v.port = parseInt(v.port, 10) || 554; v.clear_password = form.elements.clear_password.checked;
    if (editing) v.id = editing.id;
    return v;
  }
  function say(text, ok) { msg.textContent = text; msg.className = 'msg ' + (ok ? 'ok' : 'bad'); }

  if (ADMIN && form) {
  $('brand').addEventListener('change', (e) => {
    const p = e.target.selectedOptions[0].dataset.path; if (p) form.elements.path.value = p;
  });
  $('testBtn').addEventListener('click', () => {
    const b = $('testBtn'); b.disabled = true; say('Asking the camera for a picture (up to 20 s)...', true);
    api('api/cameras/test', 'POST', values()).then((d) => say(d.message, d.success)).finally(() => { b.disabled = false; });
  });
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const v = values();
    api(editing ? 'api/cameras/' + encodeURIComponent(editing.id) : 'api/cameras', editing ? 'PUT' : 'POST', v).then((d) => {
      if (!d.success) { say(d.message || 'Not saved.', false); return; }
      if (editing) stop(editing.id);
      closeForm(); load();
    });
  });
  $('delBtn').addEventListener('click', () => {
    if (!editing || !confirm('Remove ' + editing.name + ' from this node?')) return;
    const id = editing.id;
    api('api/cameras/' + encodeURIComponent(id), 'DELETE').then((d) => { if (d.success) { stop(id); closeForm(); load(); } else say(d.message, false); });
  });
  $('cancelBtn').addEventListener('click', closeForm);
  dlg.addEventListener('click', (e) => { if (e.target === dlg) closeForm(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !dlg.hidden) { e.preventDefault(); closeForm(); } });
  $('addBtn').addEventListener('click', () => openForm(null));
  }
  $('playAll').addEventListener('click', () => cams.forEach((c) => start(c.id)));
  $('stopAll').addEventListener('click', () => cams.forEach((c) => stop(c.id)));
  // a hidden tab stops its streams (no bandwidth for nobody) and resumes when shown
  let paused = [];
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { paused = Object.keys(playing); paused.forEach(stop); }
    else { paused.forEach(start); paused = []; }
  });

  load();
  setInterval(load, 3000);
})();
