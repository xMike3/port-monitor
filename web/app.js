'use strict';
// Port Monitor page: polls /api/state and shows one card per program listening on a port - what it is,
// whether anyone uses it, and a Stop button for the ones you don't need.

const $ = (sel, el = document) => el.querySelector(sel);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const SECTIONS = [
  { cat: 'dev', title: 'Your projects & dev servers', note: 'Started from your own folders. Safe to stop when you are not working on them.' },
  { cat: 'app', title: 'Apps', note: 'Ports opened by apps you have installed. Quitting the app closes them.' },
  { cat: 'service', title: 'Background services', note: 'Installed services such as VPNs. Turn them off from their own app.' },
  { cat: 'windows', title: 'Windows', note: 'Part of Windows itself. Leave these alone.', fold: true },
];
let state = null;
let filter = load('pm-filter', 'all');
let query = '';
const openKeys = new Set();
let dialogAction = null;

function load(key, fallback) { try { return localStorage.getItem(key) || fallback; } catch (_) { return fallback; } }
function save(key, value) { try { localStorage.setItem(key, value); } catch (_) { /* storage blocked: fine */ } }

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Portmon': '1' }, body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch (_) { /* not JSON */ }
  if (!res.ok) throw new Error((data && data.message) || res.statusText);
  return data;
}

// ---------------------------------------------------------------- words for times
function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 50) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  const d = Math.round(s / 86400);
  return d === 1 ? 'yesterday' : `${d} days ago`;
}
function span(sec) {
  if (sec < 3600) return `${Math.max(1, Math.round(sec / 60))} min`;
  if (sec < 86400) { const h = sec / 3600; return `${h < 10 ? h.toFixed(1).replace(/\.0$/, '') : Math.round(h)} h`; }
  const d = sec / 86400;
  const n = d < 10 ? d.toFixed(1).replace(/\.0$/, '') : String(Math.round(d));
  return `${n} ${n === '1' ? 'day' : 'days'}`;
}
function when(ts) {
  return new Date(ts * 1000).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

function usage(g) {
  if (g.active) return { cls: 'ok', text: `In use now${g.clients.length ? ` by ${g.clients.join(', ')}` : ''}` };
  if (g.recent) return { cls: 'ok', text: 'Used in the last few minutes' };
  if (g.last_used) {
    const by = g.last_clients.length ? ` by ${g.last_clients.join(', ')}` : '';
    return { cls: '', text: `Last used ${ago(g.last_used)}${by}`, title: when(g.last_used) };
  }
  const cls = g.category === 'dev' ? 'idle' : '';  // an idle app is normal; an idle dev server may be forgotten
  if (g.started && g.started >= g.first_seen - 5) return { cls, text: `Not used since it started ${ago(g.started)}` };
  return { cls, text: `Not used while Port Monitor was watching (${span(Date.now() / 1000 - g.first_seen)})` };
}

function status(g) {
  if (g.active || g.recent) return 'active';
  if (g.idle_cpu_warning) return 'busy';
  if (g.category === 'dev') return 'idle';
  return ['windows', 'service', 'self'].includes(g.category) ? 'system' : 'quiet';
}
const STATUS_WORD = { active: 'In use', busy: 'Idle but busy', idle: 'Idle', quiet: 'Idle', system: 'System' };

function portTitle(p) {
  const where = { local: 'this PC only', network: 'open to your network', tailnet: 'your Tailscale network' }[p.exposure];
  return [p.port, where, p.hint, p.port >= 49152 ? 'dynamic port (internal)' : ''].filter(Boolean).join(' · ');
}

// ---------------------------------------------------------------- rendering
function matches(g) {
  if (filter === 'dev' && g.category !== 'dev') return false;
  if (filter === 'app' && !['app', 'service', 'self'].includes(g.category)) return false;
  if (filter === 'windows' && g.category !== 'windows') return false;
  if (!query) return true;
  const hay = [g.name, g.what, g.folder, g.context, ...g.ports.map(p => p.port), ...g.processes.map(p => p.name)].join(' ').toLowerCase();
  return query.split(/\s+/).every(w => hay.includes(w));
}

function spark(g) {
  const max = Math.max(1, ...g.activity);
  const used = g.activity.some(v => v > 0);
  const bars = g.activity.map(v => `<i class="${v ? 'on' : ''}" style="height:${v ? Math.max(25, Math.round(100 * v / max)) : 8}%"></i>`).join('');
  const label = used ? 'Connections in the last hour' : 'No connections in the last hour';
  return `<div class="spark-wrap"><div class="spark" role="img" aria-label="${label}" title="${label} (oldest on the left)">${bars}</div><small>last hour</small></div>`;
}

function card(g) {
  const st = status(g);
  const u = usage(g);
  const ports = g.ports.map(p => `<span class="port exp-${p.exposure}${p.port >= 49152 ? ' dyn' : ''}" title="${esc(portTitle(p))}">${p.port}</span>`).join('');
  const meta = [`<span class="use ${u.cls}"${u.title ? ` title="${esc(u.title)}"` : ''}>${esc(u.text)}</span>`];
  if (g.started) meta.push(`<span title="Started ${esc(when(g.started))}">Running ${span(Date.now() / 1000 - g.started)}</span>`);
  if (g.category !== 'windows' && g.category !== 'service') {
    const cpu = g.cpu_pct >= 0.1 ? `${g.cpu_pct}% CPU` : '0% CPU';
    meta.push(`<span class="${g.idle_cpu_warning ? 'hot' : ''}" title="${g.cpu_cores} of ${state.cpus} cores">${cpu}</span>`);
    if (g.mem_mb) meta.push(`<span>${g.mem_mb.toLocaleString()} MB</span>`);
  }
  const flags = [];
  if (g.idle_cpu_warning) flags.push(`<p class="flag busy">Nobody is connected, yet it keeps ${g.cpu_cores >= 0.95 ? `${g.cpu_cores.toFixed(1)} CPU cores` : `${Math.round(g.cpu_cores * 100)}% of a CPU core`} busy. It's probably stuck or forgotten.</p>`);
  if (g.category === 'dev' && g.ports.some(p => p.exposure === 'network')) flags.push('<p class="flag">Other devices on your network can reach it, unless the firewall blocks them.</p>');
  if (g.locked && g.category !== 'windows') flags.push(`<p class="flag muted">${esc(g.locked)}</p>`);
  const btns = [];
  if (g.web_port) btns.push(`<a class="btn" href="http://localhost:${g.web_port}/" target="_blank" rel="noopener noreferrer" data-act="open:${esc(g.key)}">Open</a>`);
  if (g.folder && g.category !== 'windows') btns.push(`<button type="button" class="btn btn-ghost" data-folder="${esc(g.key)}" data-act="folder:${esc(g.key)}">Folder</button>`);
  if (g.stoppable) btns.push(`<button type="button" class="btn btn-stop" data-stop="${esc(g.key)}" data-act="stop:${esc(g.key)}">${esc(g.stop_label)}</button>`);
  else if (g.category === 'self') btns.push('<button type="button" class="btn btn-ghost" data-quit data-act="quit">Quit</button>');
  const procs = g.processes.map(p => `<tr><td>${p.pid}</td><td>${esc(p.name)}</td><td>${p.started ? esc(when(p.started)) : ''}</td><td class="cmd" title="${esc(p.cmd)}">${esc(p.cmd || '(hidden by Windows)')}</td></tr>`).join('');
  const restart = g.restart && g.restart.cmd ? `<p><b>To start it again</b>, run this${g.restart.cwd ? ` in <code>${esc(g.restart.cwd)}</code>` : ''}:</p><pre>${esc(g.restart.cmd)}</pre>` : '';
  const more = g.process_count > g.processes.length ? `<p class="muted">…and ${g.process_count - g.processes.length} more.</p>` : '';
  return `
  <article class="card st-${st}" data-key="${esc(g.key)}">
    <div class="dot" title="${STATUS_WORD[st]}"></div>
    <div class="body">
      <div class="head">
        <h3>${esc(g.name)}</h3>
        ${g.context ? `<span class="ctx">${esc(g.context)}</span>` : ''}
        ${g.has_window ? '<span class="chip" title="It has a window open on screen">window open</span>' : ''}
      </div>
      <p class="what">${esc(g.what)}</p>
      <div class="ports">${ports}</div>
      <div class="meta">${meta.join('')}</div>
      ${flags.join('')}
      <details data-key="${esc(g.key)}"${openKeys.has(g.key) ? ' open' : ''}>
        <summary>Details</summary>
        ${g.folder ? `<p><b>Folder</b> <code>${esc(g.folder)}</code></p>` : ''}
        ${restart}
        <table class="procs"><thead><tr><th>PID</th><th>Program</th><th>Started</th><th>Command</th></tr></thead><tbody>${procs}</tbody></table>
        ${more}
      </details>
    </div>
    <div class="side">
      ${g.category === 'windows' ? '' : spark(g)}
      <div class="btns">${btns.join('')}</div>
    </div>
  </article>`;
}

function render() {
  if (!state) return;
  const groups = state.groups;
  const list = $('#list');
  const focusAct = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.act : null;

  // header + tiles
  const portCount = groups.reduce((n, g) => n + g.ports.length, 0);
  $('#sub').textContent = `${groups.length} programs listening on ${portCount} ports · updated ${new Date(state.generated * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`;
  const inUse = groups.filter(g => g.active || g.recent);
  const idleDev = groups.filter(g => g.category === 'dev' && !g.active && !g.recent);
  const burning = groups.filter(g => g.idle_cpu_warning);
  const exposed = groups.filter(g => g.category !== 'windows' && g.ports.some(p => p.exposure !== 'local'));
  const tile = (cls, n, label, sub) => `<div class="tile ${cls}"><b>${n}</b><span>${label}</span>${sub ? `<small>${sub}</small>` : ''}</div>`;
  $('#tiles').innerHTML = [
    tile('', groups.length, 'listening', `${portCount} ports`),
    tile('t-ok', inUse.length, 'in use now', inUse.slice(0, 3).map(g => esc(g.name)).join(', ')),
    tile(idleDev.length ? 't-idle' : '', idleDev.length, 'idle dev servers', idleDev.slice(0, 3).map(g => esc(g.name)).join(', ')),
    burning.length ? tile('t-busy', burning.length, 'busy for nobody', burning.map(g => `${esc(g.name)} · ${g.cpu_cores.toFixed(1)} cores`).join(', ')) : '',
    tile(exposed.length ? 't-net' : '', exposed.length, 'open beyond this PC', 'apps & projects reachable from your network'),
  ].join('');

  const bulk = groups.filter(g => g.bulk);
  const stopIdle = $('#stopIdle');
  stopIdle.hidden = !bulk.length;
  stopIdle.textContent = `Stop idle dev servers (${bulk.length})`;

  // list
  const shown = groups.filter(matches);
  if (!shown.length) {
    list.innerHTML = `<p class="empty">${query ? `Nothing matches “${esc(query)}”.` : 'Nothing in this view.'}</p>`;
  } else {
    list.innerHTML = SECTIONS.map(sec => {
      const items = shown.filter(g => g.category === sec.cat || (sec.cat === 'app' && g.category === 'self'));
      if (!items.length) return '';
      const inner = `<p class="sec-note">${esc(sec.note)}</p>${items.map(card).join('')}`;
      if (sec.fold && filter !== 'windows' && !query) {
        const open = load('pm-open-windows', '') === '1';
        return `<details class="section fold" id="foldWindows"${open ? ' open' : ''}><summary><h2>${esc(sec.title)} <span class="count">${items.length}</span></h2></summary>${inner}</details>`;
      }
      return `<section class="section"><h2>${esc(sec.title)} <span class="count">${items.length}</span></h2>${inner}</section>`;
    }).join('');
  }
  if (focusAct) {
    const again = list.querySelector(`[data-act="${CSS.escape(focusAct)}"]`);
    if (again) again.focus();
  }
  const s = state.settings || {};
  $('#bgToggle').checked = !!s.background;
  $('#autoToggle').checked = !!state.autostart;
  $('#foot').textContent = `Watching since ${when(state.watching_since)} · history since ${when(state.history_since)} · checks every 3 s · a port counts as used while another program or device is connected to it.`;
}

// ---------------------------------------------------------------- dialogs + actions
function toast(msg, bad) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast' + (bad ? ' bad' : '');
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, 5000);
}

function ask(title, html, okLabel, action, danger = true) {
  $('#dlgTitle').textContent = title;
  $('#dlgBody').innerHTML = html;
  const ok = $('#dlgOk');
  ok.textContent = okLabel;
  ok.className = 'btn ' + (danger ? 'btn-danger' : 'btn-primary');
  ok.disabled = false;
  dialogAction = action;
  $('#dlg').showModal();
}

function confirmStop(key) {
  const g = state.groups.find(x => x.key === key);
  if (!g) return;
  const verb = g.stop_label === 'Quit app' ? 'Quit' : 'Stop';
  const ports = g.ports.map(p => p.port).join(', ');
  const u = usage(g);
  const parts = [
    `<p>${esc(g.what)}</p>`,
    `<ul class="facts"><li>Frees port${g.ports.length > 1 ? 's' : ''} <b>${esc(ports)}</b></li>`,
    `<li>Ends ${g.process_count} process${g.process_count === 1 ? '' : 'es'}${g.processes.length ? ` (${esc([...new Set(g.processes.map(p => p.name))].slice(0, 4).join(', '))})` : ''}</li>`,
    `<li>${esc(u.text)}</li></ul>`,
  ];
  if (g.active) parts.push(`<p class="flag busy">It is in use right now by ${esc(g.clients.join(', ') || 'another program')}.</p>`);
  if (g.warn) parts.push(`<p class="flag">${esc(g.warn)}</p>`);
  if (g.kind === 'database') parts.push('<p class="flag">The database is asked to shut down cleanly first.</p>');
  if (g.has_window) parts.push('<p class="flag">Its window will close too.</p>');
  if (g.restart && g.restart.cmd) parts.push(`<p class="muted">Anything unsaved in it is lost. To start it again later${g.restart.cwd ? ` (in <code>${esc(g.restart.cwd)}</code>)` : ''}:</p><pre>${esc(g.restart.cmd)}</pre>`);
  ask(`${verb} ${g.name}?`, parts.join(''), verb, () => doStop([g]));
}

function confirmBulk() {
  const bulk = state.groups.filter(g => g.bulk);
  if (!bulk.length) return;
  const rows = bulk.map(g => `
    <label class="pick">
      <input type="checkbox" value="${esc(g.key)}"${g.bulk_default ? ' checked' : ''}>
      <span><b>${esc(g.name)}</b> <span class="muted">· ports ${esc(g.ports.map(p => p.port).join(', '))}</span><br>
      <small>${esc(g.what)} · ${esc(usage(g).text)}${g.has_window ? ' · has a window open' : ''}${g.kind === 'database' ? ' · database' : ''}</small></span>
    </label>`).join('');
  ask('Stop idle dev servers?', `<p>Nobody has been connected to these for a while. Pick the ones to stop:</p>${rows}`, 'Stop selected', () => {
    const keys = [...document.querySelectorAll('#dlgBody input[type=checkbox]:checked')].map(i => i.value);
    return doStop(state.groups.filter(g => keys.includes(g.key)));
  });
}

async function doStop(groups) {
  if (!groups.length) return;
  const results = [];
  for (const g of groups) {
    try { results.push(await api('/api/stop', { key: g.key, roots: g.roots })); }
    catch (e) { results.push({ ok: false, message: `${g.name}: ${e.message}` }); }
  }
  const bad = results.filter(r => !r.ok);
  toast(results.map(r => r.message).join(' '), bad.length > 0);
  await refresh();
}

async function quit() {
  ask('Quit Port Monitor?', '<p>It stops watching your ports. "Last used" times are only recorded while it runs.</p>', 'Quit', async () => {
    try { await api('/api/quit', {}); } catch (_) { /* it is going away */ }
    clearInterval(poller);
    document.body.innerHTML = '<p class="bye">Port Monitor has stopped. You can close this window.</p>';
  }, false);
}

// ---------------------------------------------------------------- wiring
async function refresh() {
  try {
    state = await api('/api/state');
    $('#offline').hidden = true;
    render();
  } catch (_) {
    $('#offline').hidden = false;
  }
}

$('#dlgCancel').addEventListener('click', () => $('#dlg').close());
$('#dlgOk').addEventListener('click', async () => {
  const action = dialogAction;
  dialogAction = null;
  $('#dlgOk').disabled = true;
  $('#dlg').close();
  if (action) await action();
});
$('#dlg').addEventListener('close', () => { dialogAction = null; });

$('#list').addEventListener('click', e => {
  const stop = e.target.closest('[data-stop]');
  if (stop) return confirmStop(stop.dataset.stop);
  const folder = e.target.closest('[data-folder]');
  if (folder) return api('/api/open-folder', { key: folder.dataset.folder }).then(r => { if (!r.ok) toast(r.message, true); }).catch(err => toast(err.message, true));
  if (e.target.closest('[data-quit]')) return quit();
  return null;
});
$('#list').addEventListener('toggle', e => {
  const d = e.target;
  if (d.id === 'foldWindows') { save('pm-open-windows', d.open ? '1' : ''); return; }
  if (!d.dataset || !d.dataset.key) return;
  if (d.open) openKeys.add(d.dataset.key); else openKeys.delete(d.dataset.key);
}, true);

document.querySelectorAll('.seg button').forEach(b => {
  b.classList.toggle('on', b.dataset.f === filter);
  b.setAttribute('aria-pressed', String(b.dataset.f === filter));
  b.addEventListener('click', () => {
    filter = b.dataset.f;
    save('pm-filter', filter);
    document.querySelectorAll('.seg button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)); });
    render();
  });
});
$('#q').addEventListener('input', e => { query = e.target.value.trim().toLowerCase(); render(); });
$('#stopIdle').addEventListener('click', confirmBulk);
$('#quitBtn').addEventListener('click', quit);
$('#settingsBtn').addEventListener('click', () => {
  const s = $('#settings');
  s.hidden = !s.hidden;
  $('#settingsBtn').setAttribute('aria-expanded', String(!s.hidden));
});
$('#bgToggle').addEventListener('change', e => api('/api/settings', { background: e.target.checked }).then(refresh).catch(err => toast(err.message, true)));
$('#autoToggle').addEventListener('change', e => api('/api/autostart', { enabled: e.target.checked })
  .then(r => toast(r.autostart ? 'Port Monitor will start with Windows.' : 'Port Monitor won’t start with Windows.'))
  .then(refresh).catch(err => { toast(err.message, true); refresh(); }));

refresh();
// Keep checking while the window is open (more slowly when it's hidden - the watcher itself never stops).
let poller = setInterval(() => { if (!document.hidden || Date.now() % 10000 < 3000) refresh(); }, 3000);
