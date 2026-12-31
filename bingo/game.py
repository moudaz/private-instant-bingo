"""Game rules and state. No networking; persistence is opt-in."""

import json
import os
import random
import secrets
import time

from .limits import MAX_BINGOS, MAX_NAME_LEN, MAX_PHRASE_LEN, MAX_PHRASES, MAX_PLAYERS, MAX_TURN_SECONDS, MIN_PHRASES
from .security import clean_phrases, clean_text

SNAPSHOT_FORMAT = 2


class GameError(Exception):
    """A rejected action. `key` maps to an `err_<key>` UI string."""

    def __init__(self, key, **params):
        super().__init__(key)
        self.key = key
        self.params = params


def _lines(size):
    lines = []
    for i in range(size):
        lines.append([i * size + j for j in range(size)])
        lines.append([j * size + i for j in range(size)])
    lines.append([i * size + i for i in range(size)])
    lines.append([i * size + (size - 1 - i) for i in range(size)])
    return lines


LINES = {4: _lines(4), 5: _lines(5)}


def evaluate(board, called):
    """Return (bingos, best_line, marked_total, winning_indices). Free cells are None."""
    size = board["size"]
    marked = [c is None or c in called for c in board["cells"]]
    bingos = best = 0
    winning = set()
    for line in LINES[size]:
        count = sum(1 for k in line if marked[k])
        best = max(best, count)
        if count == size:
            bingos += 1
            winning.update(line)
    return bingos, best, sum(marked), sorted(winning)


def _int_in_range(value, lo, hi):
    if isinstance(value, bool):
        raise GameError("invalid_value")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise GameError("invalid_value") from None
    if not lo <= number <= hi:
        raise GameError("invalid_value")
    return number


class GameState:
    """Players are keyed by a secret token; only the public `id` is ever broadcast."""

    def __init__(self, phrases, state_file=None, turn_seconds=0, clock=time.monotonic):
        self.clock = clock
        self.state_file = state_file
        self.strings_pool = list(phrases)
        self.max_bingos = 1
        self.turn_seconds = turn_seconds
        self.version = 1
        self._new_round()

    def _new_round(self):
        self.players = {}     # secret token -> {"id", "name", "board": {"size", "cells": [pool index | None]}}
        self.turn_order = []  # secret tokens
        self.turn_index = 0
        self.called = []      # [{"i": pool index, "by": caller name}]
        self.game_ended = False
        self.turn_started = self.clock()

    # ---- helpers -------------------------------------------------------
    def called_set(self):
        return {c["i"] for c in self.called}

    def current_token(self):
        if self.game_ended or not self.turn_order:
            return None
        self.turn_index %= len(self.turn_order)
        return self.turn_order[self.turn_index]

    def _advance_turn(self):
        if self.turn_order:
            self.turn_index = (self.turn_index + 1) % len(self.turn_order)
        self.turn_started = self.clock()

    def _changed(self):
        self.version += 1
        self.save_snapshot()

    def generate_board(self):
        n = len(self.strings_pool)
        if n >= 24:
            cells = random.sample(range(n), 24)
            cells.insert(12, None)  # free centre square
            return {"size": 5, "cells": cells}
        return {"size": 4, "cells": random.sample(range(n), 16)}

    # ---- player actions ------------------------------------------------
    def join(self, raw_name):
        name = clean_text(raw_name)
        if not name:
            raise GameError("name_required")
        if len(name) > MAX_NAME_LEN:
            raise GameError("name_too_long", n=MAX_NAME_LEN)
        if len(self.players) >= MAX_PLAYERS:
            raise GameError("full", n=MAX_PLAYERS)
        key = name.casefold()
        if any(p["name"].casefold() == key for p in self.players.values()):
            raise GameError("name_taken")
        token = secrets.token_urlsafe(16)
        player = {"id": secrets.token_hex(6), "name": name, "board": self.generate_board()}
        self.players[token] = player
        if not self.turn_order:
            self.turn_started = self.clock()
        self.turn_order.append(token)
        self._changed()
        return token, player

    def pick(self, token, index):
        if self.game_ended:
            raise GameError("game_ended")
        player = self.players.get(token) if isinstance(token, str) else None
        if player is None:
            raise GameError("unknown_player")
        if self.current_token() != token:
            raise GameError("not_your_turn")
        if (
            not isinstance(index, int)
            or isinstance(index, bool)
            or index not in player["board"]["cells"]
            or index in self.called_set()
        ):
            raise GameError("invalid_pick")
        self._apply_pick(player["name"], index)

    def _apply_pick(self, by, index):
        self.called.append({"i": index, "by": by})
        called = self.called_set()
        if any(evaluate(p["board"], called)[0] >= self.max_bingos for p in self.players.values()):
            self.game_ended = True  # auto-halt and announce winners
        else:
            self._advance_turn()
        self._changed()

    # ---- admin actions (return True when state changed) ----------------
    def skip(self):
        if self.game_ended or not self.turn_order:
            return False
        self._advance_turn()
        self._changed()
        return True

    def pick_for_current(self, label):
        """`label(name)` returns the caller name to display, e.g. "Sara (by admin)"."""
        token = self.current_token()
        if token is None:
            return False
        player = self.players[token]
        called = self.called_set()
        open_cells = [c for c in player["board"]["cells"] if c is not None and c not in called]
        if open_cells:
            self._apply_pick(label(player["name"]), random.choice(open_cells))
        else:
            self._advance_turn()
            self._changed()
        return True

    def end(self):
        if self.game_ended:
            return False
        self.game_ended = True
        self._changed()
        return True

    def resume(self):
        if not self.game_ended:
            return False
        self.game_ended = False
        self.turn_started = self.clock()
        self._changed()
        return True

    def kick(self, public_id):
        token = next((t for t, p in self.players.items() if p["id"] == public_id), None)
        if token is None:
            return False
        del self.players[token]
        idx = self.turn_order.index(token)
        was_current = idx == self.turn_index % len(self.turn_order)
        self.turn_order.pop(idx)
        if idx < self.turn_index:
            self.turn_index -= 1
        self.turn_index = self.turn_index % len(self.turn_order) if self.turn_order else 0
        if was_current:
            self.turn_started = self.clock()
        self._changed()
        return True

    def reset(self):
        """Clear players and called phrases; the phrase pool is kept."""
        self._new_round()
        self._changed()
        return True

    def set_max_bingos(self, value):
        self.max_bingos = _int_in_range(value, 1, MAX_BINGOS)
        self._changed()
        return True

    def set_turn_seconds(self, value):
        self.turn_seconds = _int_in_range(value, 0, MAX_TURN_SECONDS)
        self.turn_started = self.clock()
        self._changed()
        return True

    def set_strings(self, raw):
        try:
            phrases = clean_phrases(raw)
        except ValueError:
            raise GameError("phrases_invalid", min=MIN_PHRASES, max=MAX_PHRASES, len=MAX_PHRASE_LEN) from None
        self.strings_pool = phrases
        self._new_round()
        self._changed()
        return True

    def tick(self):
        """Auto-skip an idle player when the turn timer runs out. Returns True if it skipped."""
        if self.turn_seconds <= 0 or self.game_ended or not self.turn_order:
            return False
        if self.clock() - self.turn_started < self.turn_seconds:
            return False
        self._advance_turn()
        self._changed()
        return True

    # ---- views ---------------------------------------------------------
    def board_view(self, player):
        pool = self.strings_pool
        cells = [{"free": True} if c is None else {"i": c, "text": pool[c]} for c in player["board"]["cells"]]
        return {"size": player["board"]["size"], "cells": cells}

    def public_state(self):
        """Everything here is visible to anyone. Never include secret tokens."""
        cur = self.current_token()
        called = self.called_set()
        scoreboard = []
        for token, p in self.players.items():
            bingos, best, marked, _ = evaluate(p["board"], called)
            scoreboard.append({
                "id": p["id"],
                "name": p["name"],
                "bingos": bingos,
                "best_line": best,
                "grid_size": p["board"]["size"],
                "marked_total": marked,
                "is_turn": token == cur,
            })
        scoreboard.sort(key=lambda x: (-x["bingos"], -x["best_line"], -x["marked_total"], x["name"]))
        cur_player = self.players.get(cur) if cur else None
        last = self.called[-1] if self.called else None
        remaining = None
        if self.turn_seconds and cur_player:
            remaining = round(max(0.0, self.turn_seconds - (self.clock() - self.turn_started)), 1)
        return {
            "version": self.version,
            "game_ended": self.game_ended,
            "max_bingos": self.max_bingos,
            "turn_seconds": self.turn_seconds,
            "turn_remaining": remaining,
            "scoreboard": scoreboard,
            "current_turn": {"id": cur_player["id"], "name": cur_player["name"]} if cur_player else None,
            "called": [[c["i"], c["by"]] for c in self.called],
            "last_called": {"text": self.strings_pool[last["i"]], "by": last["by"]} if last else None,
            "total_called": len(self.called),
            "total_pool": len(self.strings_pool),
            "player_count": len(self.players),
            "max_players": MAX_PLAYERS,
        }

    # ---- opt-in persistence -------------------------------------------
    def save_snapshot(self):
        if not self.state_file:
            return
        data = {
            "format": SNAPSHOT_FORMAT,
            "strings_pool": self.strings_pool,
            "players": self.players,
            "turn_order": self.turn_order,
            "turn_index": self.turn_index,
            "called": self.called,
            "game_ended": self.game_ended,
            "max_bingos": self.max_bingos,
            "turn_seconds": self.turn_seconds,
            "version": self.version,
        }
        tmp = self.state_file + ".tmp"
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.state_file)), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self.state_file)  # atomic: a crash mid-save never leaves a half-written file
        except OSError:
            pass

    def load_snapshot(self, expected_pool=None):
        """Restore a saved game. Skipped if the file is invalid or its pool differs from `expected_pool`."""
        if not self.state_file or not os.path.exists(self.state_file):
            return False
        try:
            with open(self.state_file, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("format") != SNAPSHOT_FORMAT:
                return False
            pool = clean_phrases(data["strings_pool"])
            if expected_pool is not None and pool != list(expected_pool):
                return False
            n = len(pool)
            players = {}
            for token, p in data["players"].items():
                size, cells = p["board"]["size"], p["board"]["cells"]
                if size not in LINES or len(cells) != size * size:
                    raise ValueError("bad board")
                if any(c is not None and not (type(c) is int and 0 <= c < n) for c in cells):
                    raise ValueError("bad cell")
                players[str(token)] = {"id": str(p["id"]), "name": str(p["name"])[:MAX_NAME_LEN],
                                       "board": {"size": size, "cells": list(cells)}}
            called = [{"i": int(c["i"]), "by": str(c["by"])} for c in data["called"] if 0 <= int(c["i"]) < n]
            turn_order = [t for t in data["turn_order"] if t in players]
            turn_index = int(data["turn_index"])
            max_bingos = _int_in_range(data.get("max_bingos", 1), 1, MAX_BINGOS)
            turn_seconds = _int_in_range(data.get("turn_seconds", 0), 0, MAX_TURN_SECONDS)
            version = int(data.get("version", 1))
            # Everything validated; apply atomically.
            self.strings_pool = pool
            self.players = players
            self.turn_order = turn_order
            self.turn_index = turn_index
            self.called = called
            self.game_ended = bool(data["game_ended"])
            self.max_bingos = max_bingos
            self.turn_seconds = turn_seconds
            self.version = version
            self.turn_started = self.clock()
            return True
        except (OSError, ValueError, KeyError, TypeError, AttributeError, GameError):
            return False
