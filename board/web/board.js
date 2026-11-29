// Agent Ops Board page: polls /live.json every few seconds, renders agents and tasks, posts drag/status edits.
(function () {
  'use strict';
  const HORIZONS = ['inbox', 'this_week', 'next_week', 'later'];
  const STATUS = ['proposed', 'approved', 'todo', 'in_progress', 'blocked', 'waiting_user', 'done', 'paused', 'dropped'];
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const mins = (m) => (m == null ? '' : m < 60 ? `${Math.round(m)} min` : `${Math.floor(m / 60)} h ${Math.round(m % 60)} min`);

  document.querySelectorAll('nav button').forEach((b) => b.addEventListener('click', () => {
    document.querySelectorAll('nav button, .tab').forEach((x) => x.classList.remove('active'));
    b.classList.add('active');
    $('#' + b.dataset.tab).classList.add('active');
    if (b.dataset.tab === 'tasks') loadTasks();
  }));

  function renderLive(d) {
    $('#overall').textContent = d.overall === 'ok' ? 'all healthy' : d.overall === 'warn' ? 'needs attention' : 'failure';
    $('#overall').className = 'pill ' + d.overall;
    $('#updated').textContent = 'updated ' + d.generated_at.slice(11, 19);
    $('#alerts').innerHTML = d.alerts.map((a) => `<div class="alert ${a.health}"><b>${esc(a.name)}</b> ${esc(a.why)}</div>`).join('');
    const c = d.counts, t = d.tasks || {counts: {}};
    const tiles = [['running', c.running], ['finished (24 h)', c.finished], ['warn', c.warn], ['fail', c.fail],
      ['tasks in progress', t.counts.in_progress || 0], ['tasks needing a person', (t.attention || []).length]];
    $('#stats').innerHTML = tiles.map(([k, v]) => `<div class="stat"><b>${v}</b>${esc(k)}</div>`).join('');
    const items = d.items, byId = {};
    items.forEach((i) => { if (i.id) byId[i.id] = i; });
    const kids = {};
    const roots = [];
    items.forEach((i) => {
      if (i.parent && byId[i.parent]) (kids[i.parent] = kids[i.parent] || []).push(i); else roots.push(i);
    });
    const order = {window: 0, subagent: 1, background: 2, job: 3, daemon: 4};
    roots.sort((a, b) => (order[a.kind] ?? 9) - (order[b.kind] ?? 9));
    const row = (i) => `<li><div class="row"><span class="${i.health}">&#9679;</span><span class="name">${esc(i.name)}</span>
      <span class="tag">${esc(i.kind)}</span><span>${esc(i.state)}</span><span class="meta">${esc([i.model, i.effort].filter(Boolean).join(' '))}</span>
      <span class="meta">${mins(i.minutes)}</span>${i.task_id ? `<span class="meta">task ${esc(i.task_id)}</span>` : ''}
      <span class="meta">${esc(i.why || i.task || '')}</span></div>${(kids[i.id] || []).length ? `<ul>${kids[i.id].map(row).join('')}</ul>` : ''}</li>`;
    $('#tree').innerHTML = roots.map(row).join('') || '<li class="muted">nothing registered yet</li>';
  }

  async function poll() {
    try {
      const r = await fetch('live.json', {cache: 'no-store'});
      if (r.ok) renderLive(await r.json());
    } catch (e) {
      if (window.BOARD_LIVE) renderLive(window.BOARD_LIVE);
      $('#updated').textContent = 'offline copy (start status_board.py for live data)';
    }
  }

  async function loadTasks() {
    let d;
    try {
      d = await (await fetch('api/tasks', {cache: 'no-store'})).json();
    } catch (e) { $('#msg').textContent = 'task API not reachable: open this page from http://127.0.0.1:<port>/'; return; }
    const tops = d.tasks.filter((t) => !t.parent);
    $('#columns').innerHTML = HORIZONS.map((h) => `<div class="col" data-h="${h}"><h3>${h.replace('_', ' ')}</h3>${
      tops.filter((t) => t.horizon === h && !['done', 'dropped'].includes(t.status)).map((t) => card(t, d.tasks)).join('')}</div>`).join('');
    document.querySelectorAll('.card').forEach((el) => el.addEventListener('dragstart', (e) => e.dataTransfer.setData('text/plain', el.dataset.id)));
    document.querySelectorAll('.col').forEach((col) => {
      col.addEventListener('dragover', (e) => { e.preventDefault(); col.classList.add('drop'); });
      col.addEventListener('dragleave', () => col.classList.remove('drop'));
      col.addEventListener('drop', (e) => { e.preventDefault(); col.classList.remove('drop'); op({op: 'move', id: e.dataTransfer.getData('text/plain'), horizon: col.dataset.h}); });
    });
    document.querySelectorAll('.card select').forEach((s) => s.addEventListener('change', () => op({op: 'set', id: s.dataset.id, status: s.value})));
  }

  function card(t, all) {
    const subs = all.filter((s) => s.parent === t.id);
    const opts = STATUS.map((s) => `<option${s === t.status ? ' selected' : ''}>${s}</option>`).join('');
    return `<div class="card" draggable="true" data-id="${esc(t.id)}"><div class="t">${esc(t.title)}</div>
      <div class="d">${esc(t.desc || '')}</div><div><span class="tag">${esc(t.urgency)}</span><span class="tag">${esc(t.importance)}</span>
      ${t.suggest ? `<span class="tag">suggested: ${esc(t.suggest)}</span>` : ''}</div>
      ${subs.length ? `<ul>${subs.map((s) => `<li>${esc(s.title)} <span class="muted">(${esc(s.status)})</span></li>`).join('')}</ul>` : ''}
      <select data-id="${esc(t.id)}">${opts}</select></div>`;
  }

  async function op(body) {
    const r = await fetch('api/op', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const j = await r.json();
    $('#msg').textContent = j.ok ? `saved (rev ${j.rev})` : `refused: ${j.error}`;
    loadTasks();
  }

  poll();
  setInterval(poll, 5000);
})();
