'use strict';

// ── Terminal setup ────────────────────────────────────────────────────────────

const term = new Terminal({
  cursorBlink: true,
  fontFamily: '"Cascadia Code", "JetBrains Mono", "Fira Code", monospace',
  fontSize: 14,
  lineHeight: 1.2,
  scrollback: 1000,
  theme: {
    background:    '#0d1117',
    foreground:    '#c9d1d9',
    cursor:        '#58a6ff',
    cursorAccent:  '#0d1117',
    selectionBackground: 'rgba(88,166,255,0.3)',
    black:         '#484f58', brightBlack:   '#6e7681',
    red:           '#ff7b72', brightRed:     '#ffa198',
    green:         '#3fb950', brightGreen:   '#56d364',
    yellow:        '#d29922', brightYellow:  '#e3b341',
    blue:          '#58a6ff', brightBlue:    '#79c0ff',
    magenta:       '#bc8cff', brightMagenta: '#d2a8ff',
    cyan:          '#39c5cf', brightCyan:    '#56d4dd',
    white:         '#b1bac4', brightWhite:   '#f0f6fc',
  },
});

const fitAddon = new FitAddon.FitAddon();
term.loadAddon(fitAddon);

// ── Notifications ─────────────────────────────────────────────────────────────

function requestNotificationPermission() {
  if ('Notification' in window && Notification.permission === 'default') {
    Notification.requestPermission();
  }
}

function notify(title, body) {
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  if (document.visibilityState === 'visible' && document.hasFocus()) return;
  new Notification(title, { body, icon: '' });
}

// ── State ─────────────────────────────────────────────────────────────────────

let ws = null;
let reconnectDelay = 1000;
let currentSessionId = null;
let sessionOrder = [];
let sessionMap = {};
const sessionPreviews = {};
const sessionBusy = {};

// ── DOM refs ──────────────────────────────────────────────────────────────────

const sessionListEl      = document.getElementById('session-list');
const sheetSessionList   = document.getElementById('sheet-session-list');
const sheetHandle        = document.getElementById('sheet-handle');
const sheetBackdrop      = document.getElementById('sheet-backdrop');
const bottomSheet        = document.getElementById('bottom-sheet');
const sheetDragHandle    = document.getElementById('sheet-drag-handle');
const handleName         = document.getElementById('handle-name');
const handlePath         = document.getElementById('handle-path');
const handleChevron      = document.getElementById('handle-chevron');
const refreshBtn         = document.getElementById('refresh-btn');
const newSessionBtn      = document.getElementById('new-session-btn');
const refreshBtnM        = document.getElementById('refresh-btn-m');
const newSessionBtnM     = document.getElementById('new-session-btn-m');
const newSessionBtnSheet = document.getElementById('new-session-btn-sheet');
const statusDot          = document.getElementById('status-dot');
const statusDotM         = document.getElementById('status-dot-m');
const statusText         = document.getElementById('status-text');
const placeholderEl      = document.getElementById('placeholder');
const terminalEl         = document.getElementById('terminal');
const confirmOverlay     = document.getElementById('confirm-overlay');
const confirmMsg         = document.getElementById('confirm-msg');
const confirmOkBtn       = document.getElementById('confirm-ok');
const confirmCancel      = document.getElementById('confirm-cancel');

// ── Helpers ───────────────────────────────────────────────────────────────────

function setStatus(state, text) {
  statusDot.className  = `status-dot ${state}`;
  statusDotM.className = `status-dot ${state}`;
  statusText.textContent = text;
}

function showTerminal()    { placeholderEl.classList.add('hidden'); }
function showPlaceholder() { placeholderEl.classList.remove('hidden'); term.reset(); }

function send(msg) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function sendResize() {
  if (currentSessionId) send({ type: 'resize', cols: term.cols, rows: term.rows });
}

function escHtml(str) {
  return str.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function tildefy(path, username) {
  if (!path) return path;
  for (const home of [`/Users/${username}`, `/home/${username}`]) {
    if (path === home) return '~';
    if (path.startsWith(home + '/')) return '~/' + path.slice(home.length + 1);
  }
  return path;
}

// ── Bottom sheet ──────────────────────────────────────────────────────────────

let sheetOpen = false;

function openSheet() {
  sheetOpen = true;
  bottomSheet.style.transform = 'translateY(0)';
  sheetBackdrop.style.opacity = '1';
  sheetBackdrop.style.pointerEvents = 'auto';
  handleChevron.style.transform = 'rotate(180deg)';
}

function closeSheet() {
  sheetOpen = false;
  bottomSheet.style.transform = 'translateY(100%)';
  sheetBackdrop.style.opacity = '0';
  sheetBackdrop.style.pointerEvents = 'none';
  handleChevron.style.transform = '';
}

function updateHandleBar() {
  const s = sessionMap[currentSessionId];
  handleName.textContent = s ? s.name : 'No session';
  handlePath.textContent = tildefy(s?.path, s?.username) ?? '';
}

// Drag-to-dismiss on the drag pill
let dragStartY = 0;
function initSheetDrag() {
  sheetDragHandle.addEventListener('touchstart', e => {
    dragStartY = e.touches[0].clientY;
    bottomSheet.style.transition = 'none';
  }, { passive: true });

  sheetDragHandle.addEventListener('touchmove', e => {
    const dy = Math.max(0, e.touches[0].clientY - dragStartY);
    bottomSheet.style.transform = `translateY(${dy}px)`;
    sheetBackdrop.style.opacity = String(Math.max(0, 1 - dy / 200));
  }, { passive: true });

  sheetDragHandle.addEventListener('touchend', e => {
    bottomSheet.style.transition = 'transform 0.3s cubic-bezier(0.32,0.72,0,1)';
    const dy = e.changedTouches[0].clientY - dragStartY;
    if (dy > 80) closeSheet(); else openSheet();
  });
}

// ── Confirmation dialog ───────────────────────────────────────────────────────

function confirmAction(message) {
  return new Promise(resolve => {
    confirmMsg.textContent = message;
    confirmOverlay.classList.remove('hidden');
    confirmOkBtn.focus();

    function cleanup(result) {
      confirmOverlay.classList.add('hidden');
      confirmOkBtn.removeEventListener('click', onOk);
      confirmCancel.removeEventListener('click', onCancel);
      confirmOverlay.removeEventListener('click', onBackdrop);
      document.removeEventListener('keydown', onKey);
      resolve(result);
    }
    const onOk       = () => cleanup(true);
    const onCancel   = () => cleanup(false);
    const onBackdrop = e => { if (e.target === confirmOverlay) cleanup(false); };
    const onKey      = e => { if (e.key === 'Escape') cleanup(false); else if (e.key === 'Enter') cleanup(true); };

    confirmOkBtn.addEventListener('click', onOk);
    confirmCancel.addEventListener('click', onCancel);
    confirmOverlay.addEventListener('click', onBackdrop);
    document.addEventListener('keydown', onKey);
  });
}

async function closeSession(sessionId, sessionName) {
  const ok = await confirmAction(`Close session "${sessionName}"?`);
  if (ok) send({ type: 'close_session', session_id: sessionId });
}

// ── Session list rendering ────────────────────────────────────────────────────

function buildSessionItems(container, sessions) {
  container.innerHTML = '';

  const byPath = {};
  for (const s of sessions) {
    const key = s.path ?? '';
    if (!byPath[key]) byPath[key] = [];
    byPath[key].push(s);
  }

  for (const [path, group] of Object.entries(byPath)) {
    if (path) {
      const header = document.createElement('div');
      header.className = 'session-group-header';
      header.textContent = tildefy(path, group[0]?.username);
      container.appendChild(header);
    }
    for (const s of group) {
      const item = document.createElement('div');
      const busy = sessionBusy[s.id] ?? false;
      item.className = 'session-item' + (s.id === currentSessionId ? ' active' : '') + (busy ? ' busy' : '');
      item.dataset.sessionId = s.id;
      const preview     = sessionPreviews[s.id] ?? '';
      const previewHtml = preview ? `<div class="session-preview">${escHtml(preview)}</div>` : '';
      item.innerHTML = `
        <span class="session-status-dot"></span>
        <div class="session-info">
          <div class="session-name">${escHtml(s.name)}</div>
          ${previewHtml}
        </div>
        <button class="session-close" title="Close session">✕</button>`;
      item.addEventListener('click', () => { connectSession(s.id); closeSheet(); });
      item.querySelector('.session-close').addEventListener('click', e => {
        e.stopPropagation();
        closeSession(s.id, s.name);
      });
      container.appendChild(item);
    }
  }
}

function renderSessions(sessions) {
  if (currentSessionId && !sessions.find(s => s.id === currentSessionId)) {
    currentSessionId = null;
    showPlaceholder();
  }

  if (!sessions.length) {
    sessionListEl.innerHTML = '<div class="empty-state">No sessions found</div>';
    sheetSessionList.innerHTML = '<div class="empty-state">No sessions found</div>';
    updateHandleBar();
    return;
  }

  sessionMap = Object.fromEntries(sessions.map(s => [s.id, s]));

  // Order follows the grouped-by-path visual order
  const byPath = {};
  for (const s of sessions) {
    const key = s.path ?? '';
    if (!byPath[key]) byPath[key] = [];
    byPath[key].push(s);
  }
  sessionOrder = Object.values(byPath).flat().map(s => s.id);

  if (!currentSessionId) connectSession(sessions[0].id);

  buildSessionItems(sessionListEl, sessions);
  buildSessionItems(sheetSessionList, sessions);
  updateHandleBar();
}

function updateSessionPreview(sessionId, preview, busy) {
  sessionPreviews[sessionId] = preview;
  if (busy !== undefined) sessionBusy[sessionId] = busy;
  for (const container of [sessionListEl, sheetSessionList]) {
    const item = container.querySelector(`.session-item[data-session-id="${sessionId}"]`);
    if (!item) continue;
    if (busy !== undefined) item.classList.toggle('busy', busy);
    let el = item.querySelector('.session-preview');
    if (preview) {
      if (!el) {
        el = document.createElement('div');
        el.className = 'session-preview';
        item.querySelector('.session-info').appendChild(el);
      }
      el.textContent = preview;
    } else if (el) {
      el.remove();
    }
  }
}

function markActiveSession(sessionId) {
  for (const container of [sessionListEl, sheetSessionList]) {
    for (const el of container.querySelectorAll('.session-item')) {
      el.classList.toggle('active', el.dataset.sessionId === sessionId);
    }
  }
  updateHandleBar();
}

// ── Session connection ────────────────────────────────────────────────────────

function connectSession(sessionId) {
  currentSessionId = sessionId;
  markActiveSession(sessionId);
  showTerminal();
  term.reset();
  term.write('\x1b[?25l\r\nConnecting to session…\r\n');
  send({ type: 'connect', session_id: sessionId });
  fitAddon.fit();
  sendResize();
}

// ── WebSocket message handler ─────────────────────────────────────────────────

function handleMessage(event) {
  const msg = JSON.parse(event.data);
  switch (msg.type) {
    case 'sessions':        renderSessions(msg.sessions);                      break;
    case 'connected':       break;
    case 'session_created': connectSession(msg.session_id);                    break;
    case 'output':          term.write(msg.data);                              break;
    case 'preview':         updateSessionPreview(msg.session_id, msg.preview, msg.busy); break;
    default:                console.warn('Unknown message type:', msg.type);
  }
}

// ── WebSocket lifecycle ───────────────────────────────────────────────────────

function connect() {
  setStatus('connecting', 'Connecting…');
  ws = new WebSocket(`ws://${location.host}/ws`);

  ws.onopen = () => {
    reconnectDelay = 1000;
    setStatus('connected', 'Connected');
    send({ type: 'list_sessions' });
    if (currentSessionId) connectSession(currentSessionId);
  };

  ws.onmessage = handleMessage;

  ws.onclose = () => {
    setStatus('disconnected', `Reconnecting in ${reconnectDelay / 1000}s…`);
    setTimeout(connect, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, 30_000);
  };

  ws.onerror = () => {};
}

// ── Bootstrap ─────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  term.open(terminalEl);
  fitAddon.fit();
  requestNotificationPermission();
  initSheetDrag();

  term.onBell(() => {
    const sessionName = sessionListEl.querySelector('.session-item.active .session-name')?.textContent ?? 'terminal';
    notify('remterm', `Bell in ${sessionName}`);
  });

  connect();

  sheetHandle.addEventListener('click', () => sheetOpen ? closeSheet() : openSheet());
  sheetBackdrop.addEventListener('click', closeSheet);

  refreshBtn.addEventListener('click',         () => send({ type: 'list_sessions' }));
  refreshBtnM.addEventListener('click',        () => send({ type: 'list_sessions' }));
  newSessionBtn.addEventListener('click',      () => send({ type: 'create_session' }));
  newSessionBtnM.addEventListener('click',     () => send({ type: 'create_session' }));
  newSessionBtnSheet.addEventListener('click', () => send({ type: 'create_session' }));

  term.onData(data => {
    if (currentSessionId) send({ type: 'input', data });
  });

  window.addEventListener('resize', () => { fitAddon.fit(); sendResize(); });

  window.addEventListener('keydown', e => {
    if (!e.metaKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
    e.preventDefault();
    const idx = sessionOrder.indexOf(currentSessionId);
    if (idx === -1 || sessionOrder.length < 2) return;
    const next = e.key === 'ArrowUp'
      ? (idx - 1 + sessionOrder.length) % sessionOrder.length
      : (idx + 1) % sessionOrder.length;
    connectSession(sessionOrder[next]);
  });
});
