#!/usr/bin/env python3
import json
import os
import random
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

VERSION = "v 0.0.4"
PORT = int(os.environ.get("PORT", "8000"))
ADMIN_PIN = os.environ.get("ADMIN_PIN", "12345")
STATE_FILE = "/tmp/arabic_bingo_state.json"
MAX_PLAYERS = 30

# Fallback Arabic phrases used only if STATE_FILE is missing or unreadable (recommend 30–50 items)
DEFAULT_STRINGS = [
    "زار أكثر من ٣ دول",
    "يشرب القهوة بدون سكر",
    "يتحدث أكثر من لغتين",
    "يحب السهر أكثر من الاستيقاظ مبكراً",
    "يجيد الطبخ",
    "قرأ أكثر من ٥ كتب هذا العام",
    "يمارس الرياضة بانتظام",
    "يحب الشاي أكثر من القهوة",
    "سافر بالطائرة هذا العام",
    "يعزف على آلة موسيقية",
    "يحب الأكل الحار",
    "ولد في شهر الصيف",
    "لديه حيوان أليف",
    "يفضل البحر على الجبل",
    "يحب أفلام الخيال العلمي",
    "يجيد السباحة",
    "يستخدم نظام أندرويد",
    "يستخدم نظام آيفون",
    "يحب الحلويات الشرقية",
    "شارك في عمل تطوعي",
    "يحب التصوير الفوتوغرافي",
    "يعمل عن بُعد",
    "يحب ألعاب الطاولة",
    "جرب رياضة مغامرات",
    "يحب القراءة قبل النوم",
    "يفضل الشتاء على الصيف",
    "يجيد الرسم أو الخط العربي",
    "زار مدينة ساحلية مؤخراً",
    "يحب مشاهدة الوثائقيات",
    "يستيقظ قبل الفجر",
    "يحب التخييم في البر",
    "لديه هواية غير مألوفة",
    "يفضل العمل الجماعي",
    "يحب حل الألغاز",
    "يتابع كرة القدم",
]

LOCK = threading.Lock()
CLIENTS = []


class GameState:
    def __init__(self):
        self.strings_pool = list(DEFAULT_STRINGS)
        self.players = {}
        self.turn_order = []
        self.turn_index = 0
        self.called_strings = []
        self.game_ended = False
        self.max_bingos = 1
        self.version = 1
        self.load_snapshot()

    def load_snapshot(self):
        if os.path.exists(STATE_FILE):
            try:
                with open(STATE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.strings_pool = data.get("strings_pool", list(DEFAULT_STRINGS))
                self.players = data.get("players", {})
                self.turn_order = data.get("turn_order", [])
                self.turn_index = data.get("turn_index", 0)
                self.called_strings = data.get("called_strings", [])
                self.game_ended = data.get("game_ended", False)
                self.max_bingos = max(1, int(data.get("max_bingos", 1)))
                self.version = data.get("version", 1)
            except Exception:
                pass

    def save_snapshot(self):
        try:
            tmp = STATE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "strings_pool": self.strings_pool,
                        "players": self.players,
                        "turn_order": self.turn_order,
                        "turn_index": self.turn_index,
                        "called_strings": self.called_strings,
                        "game_ended": self.game_ended,
                        "max_bingos": self.max_bingos,
                        "version": self.version,
                    },
                    f,
                    ensure_ascii=False,
                )
            os.replace(tmp, STATE_FILE)
        except Exception:
            pass

    def grid_size(self):
        return 5 if len(self.strings_pool) >= 24 else 4

    def generate_board(self):
        size = self.grid_size()
        called_map = {c["text"]: c.get("by", "") for c in self.called_strings}
        if size == 5:
            chosen = random.sample(self.strings_pool, 24)
            cells = []
            idx = 0
            for r in range(5):
                for c in range(5):
                    if r == 2 and c == 2:
                        cells.append({"text": "مجاني", "marked": True, "free": True, "by": None})
                    else:
                        txt = chosen[idx]
                        idx += 1
                        cells.append({
                            "text": txt,
                            "marked": txt in called_map,
                            "free": False,
                            "by": called_map.get(txt),
                        })
            return {"size": 5, "cells": cells}
        else:
            needed = min(16, len(self.strings_pool))
            chosen = random.sample(self.strings_pool, needed)
            cells = [
                {
                    "text": txt,
                    "marked": txt in called_map,
                    "free": False,
                    "by": called_map.get(txt),
                }
                for txt in chosen
            ]
            return {"size": 4, "cells": cells}

    def evaluate_player(self, p):
        board = p["board"]
        size = board["size"]
        cells = board["cells"]
        if len(cells) < size * size:
            return 0, 0, 0, []

        lines_idx = []
        for i in range(size):
            lines_idx.append([i * size + j for j in range(size)])
            lines_idx.append([j * size + i for j in range(size)])
        lines_idx.append([i * size + i for i in range(size)])
        lines_idx.append([i * size + (size - 1 - i) for i in range(size)])

        bingos = 0
        best_line = 0
        winning_indices = set()
        for line in lines_idx:
            marked_count = sum(1 for idx in line if cells[idx]["marked"])
            if marked_count > best_line:
                best_line = marked_count
            if marked_count == size:
                bingos += 1
                winning_indices.update(line)

        marked_total = sum(1 for c in cells if c["marked"])
        return bingos, best_line, marked_total, sorted(winning_indices)

    def current_player_id(self):
        if self.game_ended or not self.turn_order:
            return None
        self.turn_index %= len(self.turn_order)
        return self.turn_order[self.turn_index]

    def public_state(self):
        cur_id = self.current_player_id()
        scoreboard = []
        for pid, p in self.players.items():
            bingos, best_line, marked_total, _ = self.evaluate_player(p)
            size = p["board"]["size"]
            scoreboard.append(
                {
                    "id": pid,
                    "name": p["name"],
                    "bingos": bingos,
                    "best_line": best_line,
                    "grid_size": size,
                    "marked_total": marked_total,
                    "is_turn": pid == cur_id,
                }
            )
        scoreboard.sort(key=lambda x: (-x["bingos"], -x["best_line"], -x["marked_total"], x["name"]))

        cur_player = self.players.get(cur_id)
        return {
            "version": self.version,
            "game_ended": self.game_ended,
            "max_bingos": self.max_bingos,
            "scoreboard": scoreboard,
            "current_turn": {"id": cur_id, "name": cur_player["name"]} if cur_player else None,
            "called_strings": self.called_strings[-15:],
            "total_called": len(self.called_strings),
            "total_pool": len(self.strings_pool),
            "player_count": len(self.players),
            "max_players": MAX_PLAYERS,
        }


GAME = GameState()


def broadcast_state():
    payload = json.dumps(GAME.public_state(), ensure_ascii=False).encode("utf-8")
    msg = b"event: state\ndata: " + payload + b"\n\n"
    dead = []
    for wfile in list(CLIENTS):
        try:
            wfile.write(msg)
            wfile.flush()
        except Exception:
            dead.append(wfile)
    for d in dead:
        if d in CLIENTS:
            CLIENTS.remove(d)


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>لعبة البينغو</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Cairo:wght@500;700;800&display=swap');
  :root {
    --bg: #0f172a;
    --card: #1e293b;
    --card-border: #334155;
    --primary: #10b981;
    --primary-dark: #059669;
    --accent: #f59e0b;
    --danger: #ef4444;
    --text: #f8fafc;
    --muted: #94a3b8;
  }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  body {
    margin: 0; padding: 12px;
    font-family: 'Cairo', system-ui, -apple-system, sans-serif;
    background: var(--bg); color: var(--text);
    line-height: 1.4;
  }
  .container { max-width: 560px; margin: 0 auto; }
  .card {
    background: var(--card); border: 1px solid var(--card-border);
    border-radius: 14px; padding: 14px; margin-bottom: 12px;
  }
  h1, h2, h3 { margin: 0 0 8px 0; }
  h1 { font-size: 1.35rem; text-align: center; }

  /* Celebration Banner */
  .celebration-banner {
    background: linear-gradient(135deg, #f59e0b, #d97706);
    color: #451a03;
    border-radius: 12px;
    padding: 12px;
    text-align: center;
    font-weight: 800;
    font-size: 1.15rem;
    margin-bottom: 12px;
    box-shadow: 0 6px 20px rgba(245, 158, 11, 0.35);
    animation: popIn 0.35s ease;
  }
  @keyframes popIn {
    0% { transform: scale(0.9); opacity: 0; }
    100% { transform: scale(1); opacity: 1; }
  }

  /* End Game Podium */
  .podium-card {
    background: linear-gradient(180deg, rgba(245, 158, 11, 0.2), rgba(30, 41, 59, 0.95));
    border: 2px solid var(--accent);
    text-align: center;
  }
  .podium-item {
    display: flex; align-items: center; justify-content: space-between;
    padding: 10px 12px; margin-top: 8px;
    border-radius: 10px; background: rgba(15, 23, 42, 0.75);
    font-weight: 700;
  }
  .podium-1 { border: 1.5px solid #fbbf24; font-size: 1.05rem; }
  .podium-2 { border: 1.5px solid #cbd5e1; }
  .podium-3 { border: 1.5px solid #d97706; }

  .turn-banner {
    position: sticky; top: 8px; z-index: 20;
    text-align: center; padding: 12px; border-radius: 12px;
    font-weight: 800; font-size: 1.05rem; margin-bottom: 12px;
    background: #1e293b; border: 2px solid var(--card-border);
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.35);
  }
  .turn-banner.my-turn {
    background: rgba(16, 185, 129, 0.25);
    border-color: var(--primary);
    color: #6ee7b7;
    animation: pulse 1.6s infinite;
  }
  .turn-banner.ended {
    background: rgba(245, 158, 11, 0.22);
    border-color: var(--accent);
    color: #fcd34d;
  }
  @keyframes pulse {
    0%, 100% { transform: scale(1); }
    50% { transform: scale(1.015); }
  }
  .last-called {
    text-align: center; font-size: 0.9rem; color: var(--muted);
    margin-bottom: 10px;
  }
  .last-called strong { color: var(--accent); }
  .grid { display: grid; gap: 6px; margin-bottom: 12px; transition: opacity 0.2s ease; }
  .grid.waiting { opacity: 0.78; }
  .grid-5 { grid-template-columns: repeat(5, minmax(0, 1fr)); }
  .grid-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .cell {
    position: relative;
    aspect-ratio: 1 / 1;
    background: #0f172a;
    border: 1.5px solid #334155;
    border-radius: 10px;
    padding: 4px;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    text-align: center;
    font-size: clamp(0.62rem, 2.4vw, 0.8rem);
    font-weight: 700;
    overflow: hidden;
    user-select: none;
    -webkit-user-select: none;
    -webkit-touch-callout: none;
    transition: 0.15s ease;
  }
  .cell-by {
    position: absolute;
    top: 2px; left: 3px; right: 3px;
    font-size: 0.56rem;
    font-weight: 800;
    line-height: 1.15;
    background: rgba(0, 0, 0, 0.35);
    color: #fef08a;
    border-radius: 5px;
    padding: 1px 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .cell-text {
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    text-overflow: ellipsis;
    word-break: break-word;
    overflow-wrap: anywhere;
    line-height: 1.22;
    max-width: 100%;
  }
  .cell.has-by .cell-text {
    margin-top: 13px;
    -webkit-line-clamp: 2;
  }
  /* Tap-and-hold detail popup */
  .cell-modal {
    position: fixed; inset: 0; z-index: 100;
    background: rgba(15, 23, 42, 0.78);
    display: flex; align-items: center; justify-content: center;
    padding: 20px;
    backdrop-filter: blur(2px);
  }
  .cell-modal-box {
    background: #1e293b;
    border: 2px solid var(--accent);
    border-radius: 16px;
    padding: 18px 20px;
    max-width: 340px; width: 100%;
    text-align: center;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
  }
  .cell-modal-by {
    font-size: 0.85rem;
    color: #fcd34d;
    margin-bottom: 8px;
    font-weight: 700;
  }
  .cell-modal-text {
    font-size: 1.08rem;
    font-weight: 800;
    color: #f8fafc;
    line-height: 1.5;
    word-break: break-word;
  }
  .cell-modal-hint {
    margin-top: 12px;
    font-size: 0.75rem;
    color: var(--muted);
  }
  .cell.selectable {
    border-color: var(--primary);
    cursor: pointer;
    background: rgba(16, 185, 129, 0.08);
  }
  .cell.selectable:active { transform: scale(0.95); }
  .cell.marked {
    background: var(--primary-dark);
    border-color: #34d399;
    color: #ffffff;
  }
  .cell.free {
    background: #b45309;
    border-color: var(--accent);
    color: #fff;
  }
  .cell.bingo-line {
    background: linear-gradient(135deg, #f59e0b, #b45309);
    border-color: #fef08a;
    color: #fff;
    box-shadow: 0 0 10px rgba(251, 191, 36, 0.5);
  }
  input[type="text"], textarea {
    width: 100%; padding: 11px 12px; border-radius: 10px;
    border: 1px solid #475569; background: #0f172a; color: #fff;
    font-family: inherit; font-size: 1rem; margin-bottom: 10px;
  }
  button {
    width: 100%; padding: 11px; border: none; border-radius: 10px;
    background: var(--primary); color: #052e16;
    font-family: inherit; font-weight: 800; font-size: 0.95rem;
    cursor: pointer;
  }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  button.secondary { background: #334155; color: #f8fafc; }
  button.warn { background: var(--accent); color: #451a03; }
  button.danger { background: var(--danger); color: #fff; }
  .score-row {
    display: flex; align-items: center; justify-content: space-between;
    padding: 8px 10px; border-bottom: 1px solid #334155; font-size: 0.92rem;
  }
  .score-row:last-child { border-bottom: none; }
  .badge {
    display: inline-block; padding: 2px 8px; border-radius: 999px;
    font-size: 0.78rem; font-weight: 700; margin-right: 4px;
  }
  .badge-bingo { background: var(--accent); color: #451a03; }
  .badge-near { background: #334155; color: #e2e8f0; }
  .admin-box { border: 2px solid var(--accent); }
  .btn-row { display: flex; gap: 8px; margin-bottom: 8px; }
  .error { color: #fca5a5; font-size: 0.88rem; margin-bottom: 8px; text-align: center; }
  .hidden { display: none !important; }
</style>
</head>
<body>
<div class="container">
  <h1>🎯 البينغو</h1>

  <!-- Celebration Banner -->
  <div id="celebrationBanner" class="celebration-banner hidden"></div>

  <!-- End Game Podium -->
  <div id="podiumCard" class="card podium-card hidden">
    <h2>🏁 انتهت اللعبة — الفائزون!</h2>
    <div id="podiumList"></div>
  </div>

  <!-- Admin Panel -->
  <div id="adminPanel" class="card admin-box hidden">
    <h2>⚙️ لوحة تحكم المشرف</h2>
    <div id="adminTurnInfo" style="margin-bottom:8px;font-size:0.9rem;color:#fcd34d;"></div>
    <div class="btn-row">
      <button class="warn" onclick="adminAction('skip')">تخطي الدور الحالي</button>
      <button class="secondary" onclick="adminAction('pick_for_current')">اختيار عشوائي للاعب</button>
    </div>
    <div class="btn-row" style="align-items:center;">
      <label for="maxBingosInput" style="font-size:0.85rem;white-space:nowrap;color:#fcd34d;font-weight:700;">أقصى عدد بينغو للإنهاء:</label>
      <input type="number" id="maxBingosInput" min="1" max="12" value="1" style="width:68px;padding:8px;margin:0;border-radius:8px;border:1px solid #475569;background:#0f172a;color:#fff;text-align:center;font-family:inherit;font-weight:700;">
      <button class="secondary" style="width:auto;padding:8px 14px;" onclick="saveMaxBingos()">حفظ</button>
    </div>
    <div class="btn-row">
      <button id="toggleEndBtn" class="warn" onclick="toggleEndGame()">🏁 إنهاء اللعبة</button>
      <button class="danger" onclick="if(confirm('هل أنت متأكد من تصفير اللعبة بالكامل؟')) adminAction('reset')">تصفير اللعبة</button>
    </div>
    <button class="secondary" style="margin-bottom:8px;" onclick="toggleStringsEditor()">تعديل العبارات</button>
    <div id="stringsEditor" class="hidden" style="margin-top:8px;">
      <textarea id="stringsTextarea" rows="6" placeholder="عبارة في كل سطر..."></textarea>
      <button onclick="saveStrings()">حفظ العبارات وتحديث اللعبة</button>
    </div>
    <div id="adminPlayersList" style="margin-top:10px;"></div>
  </div>

  <!-- Join Card -->
  <div id="joinCard" class="card">
    <h2 style="text-align:center;">أدخل اسمك للانضمام</h2>
    <div id="joinError" class="error"></div>
    <input type="text" id="nameInput" maxlength="24" placeholder="الاسم (مثال: أحمد / سارة)" onkeydown="if(event.key==='Enter') joinGame()">
    <button onclick="joinGame()">دخول اللعبة</button>
  </div>

  <!-- Active Game Area -->
  <div id="gameArea" class="hidden">
    <div id="turnBanner" class="turn-banner">جاري الاتصال...</div>
    <div id="lastCalled" class="last-called"></div>
    <div id="boardGrid" class="grid grid-5 waiting"></div>
  </div>

  <!-- Live Scoreboard -->
  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
      <h3 style="margin:0;">🏆 لوحة الصدارة المباشرة</h3>
      <span id="playerCountBadge" style="font-size:0.82rem;color:var(--muted);">0 / 30</span>
    </div>
    <div id="scoreboardList" style="color:var(--muted);font-size:0.9rem;">لا يوجد لاعبون بعد</div>
  </div>
</div>

<!-- Tap & Hold Full Cell Popup -->
<div id="cellModal" class="cell-modal hidden" onclick="hideCellModal()">
  <div class="cell-modal-box" onclick="event.stopPropagation()">
    <div id="cellModalBy" class="cell-modal-by hidden"></div>
    <div id="cellModalText" class="cell-modal-text"></div>
    <div class="cell-modal-hint">اضغط في أي مكان للإغلاق</div>
  </div>
</div>

<script>
  let playerId = null;
  let adminPin = null;
  let myBoard = null;
  let myWinningIndices = [];
  let lastKnownBingos = 0;
  let latestState = null;
  let celebrationTimer = null;
  let isPicking = false;

  function parseHash() {
    const hash = window.location.hash.replace(/^#/, '');
    const params = new URLSearchParams(hash);
    if (params.get('admin')) {
      adminPin = params.get('admin');
      localStorage.setItem('bingo_admin_pin', adminPin);
    } else if (localStorage.getItem('bingo_admin_pin')) {
      adminPin = localStorage.getItem('bingo_admin_pin');
    }
    if (params.get('player')) {
      playerId = params.get('player');
      localStorage.setItem('bingo_player_id', playerId);
    } else if (localStorage.getItem('bingo_player_id')) {
      playerId = localStorage.getItem('bingo_player_id');
      updateUrlHash();
    }
  }

  function updateUrlHash() {
    const params = new URLSearchParams();
    if (playerId) params.set('player', playerId);
    if (adminPin) params.set('admin', adminPin);
    const str = params.toString();
    if (str) history.replaceState(null, '', '#' + str);
  }

  async function init() {
    parseHash();
    if (adminPin) {
      document.getElementById('adminPanel').classList.remove('hidden');
    }
    if (playerId) {
      await fetchMyBoard(true);
    }
    await fetchState();
    connectSSE();
    setInterval(fetchState, 3000);
  }

  async function fetchState() {
    try {
      const res = await fetch('/api/state', { cache: 'no-store' });
      const state = await res.json();
      renderState(state);
      if (playerId) {
        await fetchMyBoard(false);
      }
    } catch (e) {}
  }

  function showCelebration(count) {
    const el = document.getElementById('celebrationBanner');
    el.textContent = count === 1
      ? '🎉 مبروك! حققت أول بينغو لك! 🎉'
      : `🎉 رائع! وصلت إلى ${count} بينغو! 🎉`;
    el.classList.remove('hidden');
    if (celebrationTimer) clearTimeout(celebrationTimer);
    celebrationTimer = setTimeout(() => el.classList.add('hidden'), 6500);
  }

  async function fetchMyBoard(initial = false) {
    try {
      const res = await fetch('/api/me?player_id=' + encodeURIComponent(playerId), { cache: 'no-store' });
      const data = await res.json();
      if (data.ok) {
        myBoard = data.player.board;
        myWinningIndices = data.winning_indices || [];
        const currentBingos = data.bingos || 0;
        if (!initial && currentBingos > lastKnownBingos) {
          showCelebration(currentBingos);
        }
        lastKnownBingos = currentBingos;

        document.getElementById('joinCard').classList.add('hidden');
        document.getElementById('gameArea').classList.remove('hidden');
        renderBoard();
      } else {
        playerId = null;
        lastKnownBingos = 0;
        localStorage.removeItem('bingo_player_id');
        updateUrlHash();
        document.getElementById('joinCard').classList.remove('hidden');
        document.getElementById('gameArea').classList.add('hidden');
      }
    } catch (e) {}
  }

  async function joinGame() {
    const name = document.getElementById('nameInput').value.trim();
    const errEl = document.getElementById('joinError');
    errEl.textContent = '';
    if (!name) {
      errEl.textContent = 'يرجى إدخال اسمك أولاً.';
      return;
    }
    try {
      const res = await fetch('/api/join', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name })
      });
      const data = await res.json();
      if (!data.ok) {
        errEl.textContent = data.error || 'تعذر الانضمام';
        return;
      }
      playerId = data.player.id;
      myBoard = data.player.board;
      myWinningIndices = data.winning_indices || [];
      lastKnownBingos = data.bingos || 0;
      localStorage.setItem('bingo_player_id', playerId);
      updateUrlHash();
      document.getElementById('joinCard').classList.add('hidden');
      document.getElementById('gameArea').classList.remove('hidden');
      if (latestState) renderState(latestState);
      renderBoard();
      await fetchState();
    } catch (e) {
      errEl.textContent = 'حدث خطأ في الاتصال، حاول مرة أخرى.';
    }
  }

  async function pickCell(text) {
    if (isPicking || !playerId || !latestState || latestState.game_ended || !latestState.current_turn) return;
    if (latestState.current_turn.id !== playerId) return;
    isPicking = true;
    try {
      const res = await fetch('/api/pick', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ player_id: playerId, text })
      });
      const data = await res.json();
      if (!data.ok && data.error) {
        alert(data.error);
      }
      await fetchState();
    } catch (e) {
      alert('حدث خطأ في الاتصال، حاول مرة أخرى.');
    } finally {
      isPicking = false;
    }
  }

  let holdTimer = null;
  let holdTriggered = false;

  function showCellModal(cell) {
    const byEl = document.getElementById('cellModalBy');
    if (cell.by) {
      byEl.textContent = `تم الاختيار بواسطة: ${cell.by}`;
      byEl.classList.remove('hidden');
    } else if (cell.free) {
      byEl.textContent = 'مربع مجاني';
      byEl.classList.remove('hidden');
    } else {
      byEl.classList.add('hidden');
    }
    document.getElementById('cellModalText').textContent = cell.text;
    document.getElementById('cellModal').classList.remove('hidden');
  }

  function hideCellModal() {
    document.getElementById('cellModal').classList.add('hidden');
  }

  function attachLongPress(el, cell, onTap) {
    const startHold = () => {
      holdTriggered = false;
      clearTimeout(holdTimer);
      holdTimer = setTimeout(() => {
        holdTriggered = true;
        showCellModal(cell);
      }, 450);
    };
    const cancelHold = () => {
      clearTimeout(holdTimer);
    };

    el.addEventListener('pointerdown', startHold);
    el.addEventListener('pointerup', cancelHold);
    el.addEventListener('pointerleave', cancelHold);
    el.addEventListener('pointercancel', cancelHold);
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      showCellModal(cell);
    });
    el.addEventListener('click', () => {
      if (holdTriggered) {
        holdTriggered = false;
        return;
      }
      if (onTap) onTap();
    });
  }

  function renderBoard() {
    if (!myBoard) return;
    const grid = document.getElementById('boardGrid');
    const isMyTurn = latestState && !latestState.game_ended && latestState.current_turn && latestState.current_turn.id === playerId;
    grid.className = 'grid grid-' + myBoard.size + (isMyTurn ? '' : ' waiting');
    grid.innerHTML = '';
    const winSet = new Set(myWinningIndices);

    myBoard.cells.forEach((cell, idx) => {
      const div = document.createElement('div');
      div.className = 'cell';
      let onTap = null;
      if (winSet.has(idx)) {
        div.classList.add('bingo-line');
      } else if (cell.free) {
        div.classList.add('free');
      } else if (cell.marked) {
        div.classList.add('marked');
      } else if (isMyTurn) {
        div.classList.add('selectable');
        onTap = () => pickCell(cell.text);
      }

      if (cell.by) {
        div.classList.add('has-by');
        const bySpan = document.createElement('div');
        bySpan.className = 'cell-by';
        bySpan.textContent = cell.by;
        div.appendChild(bySpan);
      }

      const txtSpan = document.createElement('div');
      txtSpan.className = 'cell-text';
      txtSpan.textContent = cell.text;
      div.appendChild(txtSpan);

      attachLongPress(div, cell, onTap);
      grid.appendChild(div);
    });
  }

  function renderState(state) {
    latestState = state;
    document.getElementById('playerCountBadge').textContent = `${state.player_count} / ${state.max_players}`;

    const banner = document.getElementById('turnBanner');
    if (state.game_ended) {
      banner.className = 'turn-banner ended';
      banner.textContent = '🏁 انتهت اللعبة! شكراً لمشاركتكم';
    } else if (!state.current_turn) {
      banner.className = 'turn-banner';
      banner.textContent = 'في انتظار انضمام اللاعبين...';
    } else if (state.current_turn.id === playerId) {
      banner.className = 'turn-banner my-turn';
      banner.textContent = '✨ دورك الآن! اضغط على أي مربع غير محدد لاختياره';
    } else {
      banner.className = 'turn-banner';
      banner.textContent = `⏳ الدور الآن عند: ${state.current_turn.name}`;
    }

    // End Game Podium
    const podiumCard = document.getElementById('podiumCard');
    if (state.game_ended && state.scoreboard && state.scoreboard.length > 0) {
      podiumCard.classList.remove('hidden');
      const medals = ['🥇', '🥈', '🥉'];
      const top3 = state.scoreboard.slice(0, 3);
      document.getElementById('podiumList').innerHTML = top3.map((p, i) => `
        <div class="podium-item podium-${i + 1}">
          <span>${medals[i]} ${escapeHtml(p.name)}</span>
          <span>${p.bingos} بينغو (${p.best_line}/${p.grid_size})</span>
        </div>
      `).join('');
    } else {
      podiumCard.classList.add('hidden');
    }

    const lastEl = document.getElementById('lastCalled');
    if (state.called_strings && state.called_strings.length > 0) {
      const last = state.called_strings[state.called_strings.length - 1];
      lastEl.innerHTML = `آخر عبارة تم اختيارها: <strong>«${escapeHtml(last.text)}»</strong> (بواسطة ${escapeHtml(last.by)})`;
    } else {
      lastEl.textContent = 'لم يتم اختيار أي عبارة بعد';
    }

    // Scoreboard
    const sbEl = document.getElementById('scoreboardList');
    if (!state.scoreboard || state.scoreboard.length === 0) {
      sbEl.textContent = 'لا يوجد لاعبون بعد';
    } else {
      sbEl.innerHTML = state.scoreboard.map((p, idx) => {
        const turnMark = (!state.game_ended && p.is_turn) ? ' 🎯' : '';
        const meMark = (p.id === playerId) ? ' (أنت)' : '';
        return `<div class="score-row">
          <div><strong>${idx + 1}. ${escapeHtml(p.name)}${meMark}${turnMark}</strong></div>
          <div>
            <span class="badge badge-bingo">${p.bingos} بينغو</span>
            <span class="badge badge-near">الأقرب: ${p.best_line}/${p.grid_size}</span>
          </div>
        </div>`;
      }).join('');
    }

    // Admin updates
    if (adminPin) {
      const endBtn = document.getElementById('toggleEndBtn');
      endBtn.textContent = state.game_ended ? '▶️ استئناف اللعبة' : '🏁 إنهاء اللعبة';

      const maxBingosEl = document.getElementById('maxBingosInput');
      if (maxBingosEl && document.activeElement !== maxBingosEl && state.max_bingos) {
        maxBingosEl.value = state.max_bingos;
      }

      const info = document.getElementById('adminTurnInfo');
      const mbText = `الحد الأقصى للبينغو: ${state.max_bingos || 1}`;
      if (state.game_ended) {
        info.textContent = `الحالة: منتهية | العبارات المختارة: ${state.total_called}/${state.total_pool} | ${mbText}`;
      } else {
        info.textContent = state.current_turn
          ? `الدور الحالي: ${state.current_turn.name} | العبارات المختارة: ${state.total_called}/${state.total_pool} | ${mbText}`
          : `لا يوجد لاعبون حالياً | ${mbText}`;
      }

      const listEl = document.getElementById('adminPlayersList');
      listEl.innerHTML = state.scoreboard.map(p => `
        <div class="score-row" style="padding:4px 0;">
          <span>${escapeHtml(p.name)} (${p.bingos} بينغو)</span>
          <button class="danger" style="width:auto;padding:4px 10px;font-size:0.8rem;" onclick="kickPlayer('${p.id}')">طرد</button>
        </div>
      `).join('');
    }

    if (myBoard) {
      renderBoard();
    }
  }

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
  }

  function connectSSE() {
    const es = new EventSource('/events');
    es.addEventListener('state', async (e) => {
      const state = JSON.parse(e.data);
      renderState(state);
      if (playerId) {
        await fetchMyBoard(false);
      }
    });
    es.onerror = () => {
      // Polling fallback keeps the game moving even if SSE drops
    };
  }

  async function adminAction(action, extra = {}) {
    try {
      const res = await fetch('/api/admin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin: adminPin, action, ...extra })
      });
      const data = await res.json();
      if (!data.ok) alert(data.error || 'خطأ في الصلاحيات');
      await fetchState();
    } catch (e) {
      alert('حدث خطأ في الاتصال.');
    }
  }

  function toggleEndGame() {
    if (!latestState) return;
    if (latestState.game_ended) {
      adminAction('resume');
    } else if (confirm('هل تريد إنهاء اللعبة وإعلان الفائزين؟')) {
      adminAction('end');
    }
  }

  function saveMaxBingos() {
    const val = parseInt(document.getElementById('maxBingosInput').value, 10);
    if (!val || val < 1) {
      alert('يرجى إدخال رقم صحيح (١ أو أكثر).');
      return;
    }
    adminAction('set_max_bingos', { max_bingos: val });
  }

  function kickPlayer(targetId) {
    adminAction('kick', { target_id: targetId });
  }

  async function toggleStringsEditor() {
    const ed = document.getElementById('stringsEditor');
    ed.classList.toggle('hidden');
    if (!ed.classList.contains('hidden')) {
      const res = await fetch('/api/strings');
      const data = await res.json();
      document.getElementById('stringsTextarea').value = data.strings.join('\n');
    }
  }

  async function saveStrings() {
    const lines = document.getElementById('stringsTextarea').value
      .split('\n').map(s => s.trim()).filter(Boolean);
    if (lines.length < 16) {
      alert('يرجى إدخال ١٦ عبارة على الأقل.');
      return;
    }
    await adminAction('set_strings', { strings: lines });
    document.getElementById('stringsEditor').classList.add('hidden');
  }

  init();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif parsed.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            with LOCK:
                CLIENTS.append(self.wfile)
                initial = json.dumps(GAME.public_state(), ensure_ascii=False).encode("utf-8")

            try:
                self.wfile.write(b"event: state\ndata: " + initial + b"\n\n")
                self.wfile.flush()
                while True:
                    time.sleep(25)
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except Exception:
                pass
            finally:
                with LOCK:
                    if self.wfile in CLIENTS:
                        CLIENTS.remove(self.wfile)

        elif parsed.path == "/api/state":
            with LOCK:
                self.send_json(GAME.public_state())

        elif parsed.path == "/api/me":
            qs = dict(part.split("=", 1) for part in parsed.query.split("&") if "=" in part)
            pid = qs.get("player_id", "")
            with LOCK:
                player = GAME.players.get(pid)
                if not player:
                    self.send_json({"ok": False})
                else:
                    bingos, _, _, winning_indices = GAME.evaluate_player(player)
                    self.send_json(
                        {
                            "ok": True,
                            "player": player,
                            "bingos": bingos,
                            "winning_indices": winning_indices,
                        }
                    )

        elif parsed.path == "/api/strings":
            with LOCK:
                self.send_json({"ok": True, "strings": GAME.strings_pool})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        data = self.read_json()

        if parsed.path == "/api/join":
            name = str(data.get("name", "")).strip()
            if not name:
                return self.send_json({"ok": False, "error": "الاسم مطلوب"})
            with LOCK:
                if len(GAME.players) >= MAX_PLAYERS:
                    return self.send_json({"ok": False, "error": "اكتمل العدد (٣٠ لاعباً)"})
                norm = name.lower()
                if any(p["name"].strip().lower() == norm for p in GAME.players.values()):
                    return self.send_json({"ok": False, "error": "هذا الاسم مستخدم حالياً، اختر اسماً مختلفاً"})

                pid = str(uuid.uuid4())
                player = {
                    "id": pid,
                    "name": name,
                    "board": GAME.generate_board(),
                }
                GAME.players[pid] = player
                GAME.turn_order.append(pid)
                GAME.version += 1
                GAME.save_snapshot()
                bingos, _, _, winning_indices = GAME.evaluate_player(player)
                broadcast_state()
                return self.send_json(
                    {
                        "ok": True,
                        "player": player,
                        "bingos": bingos,
                        "winning_indices": winning_indices,
                    }
                )

        elif parsed.path == "/api/pick":
            pid = data.get("player_id")
            text = str(data.get("text", "")).strip()
            with LOCK:
                if GAME.game_ended:
                    return self.send_json({"ok": False, "error": "انتهت اللعبة"})
                if GAME.current_player_id() != pid:
                    return self.send_json({"ok": False, "error": "ليس دورك"})
                player = GAME.players.get(pid)
                if not player:
                    return self.send_json({"ok": False})
                valid_cell = next(
                    (c for c in player["board"]["cells"] if c["text"] == text and not c["marked"] and not c["free"]),
                    None,
                )
                if not valid_cell:
                    return self.send_json({"ok": False, "error": "خيار غير صالح"})

                self._apply_pick(player["name"], text)
                return self.send_json({"ok": True})

        elif parsed.path == "/api/admin":
            if str(data.get("pin", "")) != ADMIN_PIN:
                return self.send_json({"ok": False, "error": "رمز المشرف غير صحيح"}, 403)
            action = data.get("action")
            with LOCK:
                if action == "skip":
                    if not GAME.game_ended and GAME.turn_order:
                        GAME.turn_index = (GAME.turn_index + 1) % len(GAME.turn_order)
                        GAME.version += 1
                        GAME.save_snapshot()
                        broadcast_state()
                elif action == "pick_for_current":
                    if not GAME.game_ended:
                        cur_id = GAME.current_player_id()
                        player = GAME.players.get(cur_id)
                        if player:
                            unmarked = [c["text"] for c in player["board"]["cells"] if not c["marked"] and not c["free"]]
                            if unmarked:
                                self._apply_pick(player["name"] + " (بواسطة المشرف)", random.choice(unmarked))
                            else:
                                GAME.turn_index = (GAME.turn_index + 1) % len(GAME.turn_order)
                                GAME.version += 1
                                GAME.save_snapshot()
                                broadcast_state()
                elif action == "end":
                    GAME.game_ended = True
                    GAME.version += 1
                    GAME.save_snapshot()
                    broadcast_state()
                elif action == "resume":
                    GAME.game_ended = False
                    GAME.version += 1
                    GAME.save_snapshot()
                    broadcast_state()
                elif action == "kick":
                    tid = data.get("target_id")
                    if tid in GAME.players:
                        idx = GAME.turn_order.index(tid) if tid in GAME.turn_order else -1
                        del GAME.players[tid]
                        if idx != -1:
                            GAME.turn_order.pop(idx)
                            if idx < GAME.turn_index and GAME.turn_index > 0:
                                GAME.turn_index -= 1
                            if GAME.turn_order:
                                GAME.turn_index %= len(GAME.turn_order)
                            else:
                                GAME.turn_index = 0
                        GAME.version += 1
                        GAME.save_snapshot()
                        broadcast_state()
                elif action == "reset":
                    GAME.players.clear()
                    GAME.turn_order.clear()
                    GAME.turn_index = 0
                    GAME.called_strings.clear()
                    GAME.game_ended = False
                    GAME.version += 1
                    if os.path.exists(STATE_FILE):
                        os.remove(STATE_FILE)
                    broadcast_state()
                elif action == "set_max_bingos":
                    try:
                        val = int(data.get("max_bingos", 1))
                        if val >= 1:
                            GAME.max_bingos = val
                            GAME.version += 1
                            GAME.save_snapshot()
                            broadcast_state()
                    except Exception:
                        pass
                elif action == "set_strings":
                    new_strings = list(dict.fromkeys(data.get("strings", [])))
                    if len(new_strings) >= 16:
                        GAME.strings_pool = new_strings
                        GAME.players.clear()
                        GAME.turn_order.clear()
                        GAME.turn_index = 0
                        GAME.called_strings.clear()
                        GAME.game_ended = False
                        GAME.version += 1
                        GAME.save_snapshot()
                        broadcast_state()
            return self.send_json({"ok": True})

        self.send_response(404)
        self.end_headers()

    def _apply_pick(self, caller_name, text):
        GAME.called_strings.append({"text": text, "by": caller_name})
        for p in GAME.players.values():
            for c in p["board"]["cells"]:
                if c["text"] == text:
                    c["marked"] = True
                    c["by"] = caller_name
        # Auto-halt game and announce winners when any player reaches max_bingos
        for p in GAME.players.values():
            bingos, _, _, _ = GAME.evaluate_player(p)
            if bingos >= GAME.max_bingos:
                GAME.game_ended = True
                break
        if not GAME.game_ended and GAME.turn_order:
            GAME.turn_index = (GAME.turn_index + 1) % len(GAME.turn_order)
        GAME.version += 1
        GAME.save_snapshot()
        broadcast_state()


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    base_url = f"http://127.0.0.1:{PORT}"
    admin_url = f"{base_url}/#admin={ADMIN_PIN}"
    print(f"Arabic Bingo {VERSION} running on {base_url}")
    print(f"Admin URL (click to open): {admin_url}")
    server.serve_forever()
