'use strict';
(function () {
  const BOOT = JSON.parse(document.getElementById('boot').textContent);
  const UI = BOOT.ui;
  const LIMITS = BOOT.limits;
  const $ = (id) => document.getElementById(id);

  function t(key, vars) {
    let s = Object.prototype.hasOwnProperty.call(UI, key) ? UI[key] : key;
    if (vars) Object.keys(vars).forEach((k) => { s = s.split('{' + k + '}').join(String(vars[k])); });
    return s;
  }

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // sessionStorage only: identity lasts as long as the tab, nothing survives closing it.
  const store = {
    get(k) { try { return sessionStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { sessionStorage.setItem(k, v); } catch (e) { /* storage disabled */ } },
    del(k) { try { sessionStorage.removeItem(k); } catch (e) { /* storage disabled */ } },
  };

  let token = null;        // secret, never shown or put in the URL
  let myId = null;         // public id, as seen on the scoreboard
  let myBoard = null;
  let joinVersion = 0;
  let adminPin = null;
  let latestState = null;
  let lastKnownBingos = 0;
  let boardPrimed = false;
  let celebrationTimer = null;
  let isPicking = false;
  let es = null;
  let pollTimer = null;
  let turnDeadline = null;
  let countdownTimer = null;
  let holdTimer = null;
  let holdTriggered = false;

  // ---------------------------------------------------------------- setup
  function readHash() {
    const params = new URLSearchParams(location.hash.replace(/^#/, ''));
    const pin = params.get('admin');
    if (pin) store.set('bingo_admin', pin);
    adminPin = store.get('bingo_admin');
    // Remove the secret from the address bar so it doesn't leak via screen shares or history.
    if (location.hash) history.replaceState(null, '', location.pathname + location.search);
    token = store.get('bingo_token');
  }

  async function init() {
    readHash();
    bindHandlers();
    if (adminPin) $('adminPanel').classList.remove('hidden');
    if (token) await loadMe();
    await refreshState();
    connectSSE();
  }

  // ---------------------------------------------------------------- network
  async function post(path, body) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      cache: 'no-store',
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!data || typeof data !== 'object') data = { ok: false };
    data.status = res.status;
    return data;
  }

  async function refreshState() {
    try {
      const res = await fetch('/api/state', { cache: 'no-store' });
      if (res.ok) renderState(await res.json());
    } catch (e) { /* offline; try again later */ }
  }

  function sseLive() { return !!es && es.readyState === EventSource.OPEN; }
  function startPolling() { if (!pollTimer) pollTimer = setInterval(refreshState, 3000); }
  function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }

  // Live updates via SSE; poll only while SSE is down.
  function connectSSE() {
    if (!('EventSource' in window)) { startPolling(); return; }
    es = new EventSource('/events');
    es.addEventListener('state', (e) => {
      try { renderState(JSON.parse(e.data)); } catch (err) { /* ignore bad frame */ }
    });
    es.onopen = stopPolling;
    es.onerror = () => {
      startPolling();
      if (es && es.readyState === EventSource.CLOSED) { // e.g. server busy: retry later
        es = null;
        setTimeout(connectSSE, 30000);
      }
    };
  }

  // ---------------------------------------------------------------- player
  function showGame(on) {
    $('joinCard').classList.toggle('hidden', on);
    $('gameArea').classList.toggle('hidden', !on);
  }

  function setPlayer(data) {
    myId = data.player.id;
    myBoard = data.board;
    joinVersion = data.version || 0;
    boardPrimed = false;
    showGame(true);
    renderBoard();
  }

  function forgetPlayer() {
    token = null; myId = null; myBoard = null;
    boardPrimed = false; lastKnownBingos = 0;
    store.del('bingo_token');
    showGame(false);
  }

  async function loadMe() {
    try {
      const data = await post('/api/me', { token });
      if (data.ok) setPlayer(data);
      else if (data.status === 404 || data.status === 400) forgetPlayer();
    } catch (e) { /* keep the token; network may come back */ }
  }

  async function joinGame() {
    const name = $('nameInput').value.trim();
    const errEl = $('joinError');
    errEl.textContent = '';
    if (!name) { errEl.textContent = t('name_required'); return; }
    try {
      const data = await post('/api/join', { name });
      if (!data.ok) { errEl.textContent = data.error || t('join_failed'); return; }
      token = data.token;
      store.set('bingo_token', token);
      setPlayer(data);
      if (!sseLive()) refreshState();
    } catch (e) {
      errEl.textContent = t('network_error');
    }
  }

  function isMyTurn() {
    return !!(latestState && myId && !latestState.game_ended &&
      latestState.current_turn && latestState.current_turn.id === myId);
  }

  async function pickCell(i) {
    if (isPicking || !token || !isMyTurn()) return;
    isPicking = true;
    try {
      const data = await post('/api/pick', { token, i });
      if (!data.ok && data.error) alert(data.error);
      if (!sseLive()) await refreshState();
    } catch (e) {
      alert(t('network_error'));
    } finally {
      isPicking = false;
    }
  }

  function showCelebration(count) {
    const box = $('celebrationBanner');
    box.textContent = count === 1 ? t('celebration_first') : t('celebration_many', { n: count });
    box.classList.remove('hidden');
    if (celebrationTimer) clearTimeout(celebrationTimer);
    celebrationTimer = setTimeout(() => box.classList.add('hidden'), 6500);
  }

  // ---------------------------------------------------------------- cell popup
  function showCellModal(cell) {
    const byEl = $('cellModalBy');
    if (cell.by) {
      byEl.textContent = t('picked_by', { name: cell.by });
      byEl.classList.remove('hidden');
    } else if (cell.free) {
      byEl.textContent = t('free_cell_label');
      byEl.classList.remove('hidden');
    } else {
      byEl.classList.add('hidden');
    }
    $('cellModalText').textContent = cell.text;
    $('cellModal').classList.remove('hidden');
  }

  function hideCellModal() { $('cellModal').classList.add('hidden'); }

  function attachLongPress(node, cell, onTap) {
    const startHold = () => {
      holdTriggered = false;
      clearTimeout(holdTimer);
      holdTimer = setTimeout(() => { holdTriggered = true; showCellModal(cell); }, 450);
    };
    const cancelHold = () => clearTimeout(holdTimer);
    node.addEventListener('pointerdown', startHold);
    node.addEventListener('pointerup', cancelHold);
    node.addEventListener('pointerleave', cancelHold);
    node.addEventListener('pointercancel', cancelHold);
    node.addEventListener('contextmenu', (e) => { e.preventDefault(); showCellModal(cell); });
    node.addEventListener('click', () => {
      if (holdTriggered) { holdTriggered = false; return; }
      if (onTap) onTap();
    });
  }

  // ---------------------------------------------------------------- board (marked locally)
  function calledMap() {
    const m = new Map();
    if (latestState) latestState.called.forEach(([i, by]) => m.set(i, by));
    return m;
  }

  function evaluate(board, called) {
    const size = board.size;
    const marked = board.cells.map((c) => !!c.free || called.has(c.i));
    const lines = [];
    const d1 = []; const d2 = [];
    for (let i = 0; i < size; i++) {
      const row = []; const col = [];
      for (let j = 0; j < size; j++) { row.push(i * size + j); col.push(j * size + i); }
      lines.push(row, col);
      d1.push(i * size + i);
      d2.push(i * size + (size - 1 - i));
    }
    lines.push(d1, d2);
    let bingos = 0;
    const win = new Set();
    lines.forEach((line) => {
      if (line.every((k) => marked[k])) { bingos++; line.forEach((k) => win.add(k)); }
    });
    return { bingos, win };
  }

  function renderBoard() {
    if (!myBoard) return;
    const called = calledMap();
    const result = evaluate(myBoard, called);
    if (latestState) {
      if (boardPrimed && result.bingos > lastKnownBingos) showCelebration(result.bingos);
      lastKnownBingos = result.bingos;
      boardPrimed = true;
    }
    const myTurn = isMyTurn();
    const grid = $('boardGrid');
    grid.className = 'grid grid-' + myBoard.size + (myTurn ? '' : ' waiting');
    grid.textContent = '';

    myBoard.cells.forEach((cell, idx) => {
      const by = !cell.free && called.has(cell.i) ? called.get(cell.i) : null;
      const marked = !!cell.free || called.has(cell.i);
      const text = cell.free ? t('free_cell') : cell.text;
      const div = el('div', 'cell');
      let onTap = null;
      if (result.win.has(idx)) div.classList.add('bingo-line');
      else if (cell.free) div.classList.add('free');
      else if (marked) div.classList.add('marked');
      else if (myTurn) {
        div.classList.add('selectable');
        onTap = () => pickCell(cell.i);
      }
      if (by) {
        div.classList.add('has-by');
        div.appendChild(el('div', 'cell-by', by));
      }
      div.appendChild(el('div', 'cell-text', text));
      attachLongPress(div, { text, by, free: !!cell.free }, onTap);
      grid.appendChild(div);
    });
  }

  // ---------------------------------------------------------------- state
  function renderState(state) {
    if (latestState && state.instance === latestState.instance && state.version < latestState.version) return; // stale
    if (latestState && state.instance !== latestState.instance) joinVersion = 0; // server restarted
    latestState = state;

    // Kicked, reset, or server restarted without our player.
    if (myId && state.version >= joinVersion && !state.scoreboard.some((p) => p.id === myId)) forgetPlayer();

    $('playerCountBadge').textContent = state.player_count + ' / ' + state.max_players;

    const banner = $('turnBanner');
    if (state.game_ended) {
      banner.className = 'turn-banner ended';
      banner.textContent = t('game_over_banner');
    } else if (!state.current_turn) {
      banner.className = 'turn-banner';
      banner.textContent = t('waiting_players');
    } else if (isMyTurn()) {
      banner.className = 'turn-banner my-turn';
      banner.textContent = t('your_turn');
    } else {
      banner.className = 'turn-banner';
      banner.textContent = t('turn_of', { name: state.current_turn.name });
    }

    updateCountdown(state);
    renderPodium(state);
    renderLastCalled(state);
    renderScoreboard(state);
    if (adminPin) renderAdmin(state);
    renderBoard();
  }

  function updateCountdown(state) {
    const box = $('turnTimer');
    if (state.turn_remaining == null) {
      turnDeadline = null;
      box.classList.add('hidden');
      if (countdownTimer) { clearInterval(countdownTimer); countdownTimer = null; }
      return;
    }
    turnDeadline = Date.now() + state.turn_remaining * 1000;
    box.classList.remove('hidden');
    tickCountdown();
    if (!countdownTimer) countdownTimer = setInterval(tickCountdown, 1000);
  }

  function tickCountdown() {
    if (turnDeadline == null) return;
    const secs = Math.max(0, Math.ceil((turnDeadline - Date.now()) / 1000));
    $('turnTimer').textContent = t('seconds_left', { n: secs });
  }

  function renderPodium(state) {
    const card = $('podiumCard');
    const list = $('podiumList');
    if (!state.game_ended || !state.scoreboard.length) { card.classList.add('hidden'); return; }
    card.classList.remove('hidden');
    list.textContent = '';
    const medals = ['🥇', '🥈', '🥉'];
    state.scoreboard.slice(0, 3).forEach((p, i) => {
      const row = el('div', 'podium-item podium-' + (i + 1));
      row.append(
        el('span', null, medals[i] + ' ' + p.name),
        el('span', null, t('podium_score', { n: p.bingos, best: p.best_line, size: p.grid_size })),
      );
      list.append(row);
    });
  }

  function renderLastCalled(state) {
    const box = $('lastCalled');
    box.textContent = '';
    if (!state.last_called) { box.textContent = t('none_called'); return; }
    box.append(
      document.createTextNode(t('last_called_prefix') + ' '),
      el('strong', null, t('last_called_text', { text: state.last_called.text })),
      document.createTextNode(' ' + t('last_called_by', { by: state.last_called.by })),
    );
  }

  function renderScoreboard(state) {
    const list = $('scoreboardList');
    list.textContent = '';
    if (!state.scoreboard.length) { list.textContent = t('no_players'); return; }
    state.scoreboard.forEach((p, idx) => {
      let label = (idx + 1) + '. ' + p.name;
      if (p.id === myId) label += t('you_marker');
      if (!state.game_ended && p.is_turn) label += ' 🎯';
      const left = el('div');
      left.append(el('strong', null, label));
      const right = el('div');
      right.append(
        el('span', 'badge badge-bingo', t('bingo_count', { n: p.bingos })),
        el('span', 'badge badge-near', t('nearest', { best: p.best_line, size: p.grid_size })),
      );
      const row = el('div', 'score-row');
      row.append(left, right);
      list.append(row);
    });
  }

  // ---------------------------------------------------------------- admin
  function syncInput(id, value) {
    const input = $(id);
    if (document.activeElement !== input && value != null) input.value = value;
  }

  function renderAdmin(state) {
    $('toggleEndBtn').textContent = state.game_ended ? t('admin_resume') : t('admin_end');
    syncInput('maxBingosInput', state.max_bingos);
    syncInput('turnSecondsInput', state.turn_seconds);

    const mb = t('admin_max_bingos_info', { n: state.max_bingos });
    const counts = { called: state.total_called, pool: state.total_pool, mb };
    const info = $('adminTurnInfo');
    if (state.game_ended) info.textContent = t('admin_status_ended', counts);
    else if (state.current_turn) info.textContent = t('admin_status_turn', Object.assign({ name: state.current_turn.name }, counts));
    else info.textContent = t('admin_status_empty', { mb });

    const list = $('adminPlayersList');
    list.textContent = '';
    state.scoreboard.forEach((p) => {
      const row = el('div', 'score-row compact');
      row.append(el('span', null, p.name + ' (' + t('bingo_count', { n: p.bingos }) + ')'));
      const btn = el('button', 'danger btn-small', t('admin_kick'));
      btn.addEventListener('click', () => adminAction('kick', { target_id: p.id }));
      row.append(btn);
      list.append(row);
    });
  }

  async function adminAction(action, extra) {
    try {
      const data = await post('/api/admin', Object.assign({ pin: adminPin, action }, extra || {}));
      if (!data.ok) {
        alert(data.error || t('auth_error'));
        if (data.code === 'bad_pin') {
          adminPin = null;
          store.del('bingo_admin');
          $('adminPanel').classList.add('hidden');
        }
      } else if (!sseLive()) {
        refreshState();
      }
      return data;
    } catch (e) {
      alert(t('network_error'));
      return { ok: false };
    }
  }

  function readInt(id, min, max) {
    const v = Number($(id).value);
    if (!Number.isInteger(v) || v < min || v > max) {
      alert(t('invalid_range', { min, max }));
      return null;
    }
    return v;
  }

  function toggleEndGame() {
    if (!latestState) return;
    if (latestState.game_ended) adminAction('resume');
    else if (confirm(t('confirm_end'))) adminAction('end');
  }

  async function toggleStringsEditor() {
    const editor = $('stringsEditor');
    editor.classList.toggle('hidden');
    if (!editor.classList.contains('hidden')) {
      const data = await adminAction('get_strings');
      if (data.ok) $('stringsTextarea').value = data.strings.join('\n');
    }
  }

  async function saveStrings() {
    const lines = Array.from(new Set(
      $('stringsTextarea').value.split('\n').map((s) => s.trim()).filter(Boolean),
    ));
    if (lines.length < LIMITS.phrases_min || lines.length > LIMITS.phrases_max) {
      alert(t('phrases_count', { min: LIMITS.phrases_min, max: LIMITS.phrases_max }));
      return;
    }
    if (lines.some((s) => Array.from(s).length > LIMITS.phrase_max)) {
      alert(t('phrase_too_long', { n: LIMITS.phrase_max }));
      return;
    }
    const body = JSON.stringify({ pin: adminPin, action: 'set_strings', strings: lines });
    if (new TextEncoder().encode(body).length > LIMITS.admin_body_max) {
      alert(t('phrases_too_big', { kb: Math.floor(LIMITS.admin_body_max / 1024) }));
      return;
    }
    if (!confirm(t('phrases_confirm'))) return;
    const data = await adminAction('set_strings', { strings: lines });
    if (data.ok) $('stringsEditor').classList.add('hidden');
  }

  // ---------------------------------------------------------------- wiring (no inline handlers: strict CSP)
  function bindHandlers() {
    $('joinBtn').addEventListener('click', joinGame);
    $('nameInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') joinGame(); });
    $('skipBtn').addEventListener('click', () => adminAction('skip'));
    $('randomPickBtn').addEventListener('click', () => adminAction('pick_for_current'));
    $('saveMaxBingosBtn').addEventListener('click', () => {
      const v = readInt('maxBingosInput', 1, LIMITS.max_bingos_max);
      if (v !== null) adminAction('set_max_bingos', { max_bingos: v });
    });
    $('saveTurnSecondsBtn').addEventListener('click', () => {
      const v = readInt('turnSecondsInput', 0, LIMITS.turn_seconds_max);
      if (v !== null) adminAction('set_turn_seconds', { turn_seconds: v });
    });
    $('toggleEndBtn').addEventListener('click', toggleEndGame);
    $('resetBtn').addEventListener('click', () => { if (confirm(t('admin_reset_confirm'))) adminAction('reset'); });
    $('editPhrasesBtn').addEventListener('click', toggleStringsEditor);
    $('savePhrasesBtn').addEventListener('click', saveStrings);
    $('cellModal').addEventListener('click', hideCellModal);
    $('cellModalBox').addEventListener('click', (e) => e.stopPropagation());
  }

  init();
})();
