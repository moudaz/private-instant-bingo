import json
import os
import tempfile
import unittest

from bingo.game import GameError, GameState, evaluate
from bingo.limits import MAX_NAME_LEN, MAX_PLAYERS

PHRASES = [f"phrase {i}" for i in range(30)]


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def by_name(game, name):
    return next((tok, p) for tok, p in game.players.items() if p["name"] == name)


class EvaluateTests(unittest.TestCase):
    def test_row_and_free_centre(self):
        board = {"size": 5, "cells": list(range(12)) + [None] + list(range(12, 24))}
        self.assertEqual(evaluate(board, set())[0], 0)
        bingos, best, marked, win = evaluate(board, {10, 11, 12, 13})  # row 2 with free centre
        self.assertEqual(bingos, 1)
        self.assertEqual(best, 5)
        self.assertEqual(marked, 5)
        self.assertEqual(win, [10, 11, 12, 13, 14])

    def test_diagonal_4x4(self):
        board = {"size": 4, "cells": list(range(16))}
        self.assertEqual(evaluate(board, {0, 5, 10, 15})[0], 1)


class GameTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.game = GameState(PHRASES, clock=self.clock)

    def test_board_size_follows_pool(self):
        self.assertEqual(self.game.generate_board()["size"], 5)
        self.assertEqual(GameState(PHRASES[:20]).generate_board()["size"], 4)

    def test_join_validation(self):
        with self.assertRaises(GameError) as e:
            self.game.join("   ")
        self.assertEqual(e.exception.key, "name_required")
        with self.assertRaises(GameError) as e:
            self.game.join("x" * (MAX_NAME_LEN + 1))
        self.assertEqual(e.exception.key, "name_too_long")
        self.game.join("ع" * MAX_NAME_LEN)  # 24 Arabic letters fit (characters, not bytes)
        self.game.join("Sara")
        with self.assertRaises(GameError) as e:
            self.game.join("SARA")
        self.assertEqual(e.exception.key, "name_taken")
        _, p = self.game.join("A\u202eB\nC")  # bidi override and newline cleaned
        self.assertEqual(p["name"], "AB C")

    def test_full(self):
        for i in range(MAX_PLAYERS):
            self.game.join(f"p{i}")
        with self.assertRaises(GameError) as e:
            self.game.join("late")
        self.assertEqual(e.exception.key, "full")

    def test_public_state_hides_tokens(self):
        token, player = self.game.join("Sara")
        dumped = json.dumps(self.game.public_state())
        self.assertNotIn(token, dumped)
        self.assertIn(player["id"], dumped)

    def test_pick_rules(self):
        t1, p1 = self.game.join("A")
        t2, _ = self.game.join("B")
        cell = p1["board"]["cells"][0]
        with self.assertRaises(GameError) as e:
            self.game.pick(t2, cell)
        self.assertEqual(e.exception.key, "not_your_turn")
        with self.assertRaises(GameError) as e:
            self.game.pick(p1["id"], cell)  # public id is not a credential
        self.assertEqual(e.exception.key, "unknown_player")
        missing = next(i for i in range(len(PHRASES)) if i not in p1["board"]["cells"])
        with self.assertRaises(GameError):
            self.game.pick(t1, missing)
        with self.assertRaises(GameError):
            self.game.pick(t1, True)
        self.game.pick(t1, cell)
        self.assertEqual(self.game.called, [{"i": cell, "by": "A"}])
        self.assertEqual(self.game.current_token(), t2)

    def test_auto_end_at_max_bingos(self):
        token, p = self.game.join("Solo")
        cells = p["board"]["cells"]
        row = [cells[k] for k in range(5)]
        for i in row:
            self.game.pick(token, i)
        self.assertTrue(self.game.game_ended)
        with self.assertRaises(GameError):
            self.game.pick(token, cells[6])

    def test_kick_keeps_turn_consistent(self):
        tokens = [self.game.join(n)[0] for n in "ABC"]
        self.game.skip()  # B's turn
        self.game.kick(self.game.players[tokens[0]]["id"])
        self.assertEqual(self.game.current_token(), tokens[1])
        self.game.kick(self.game.players[tokens[1]]["id"])
        self.assertEqual(self.game.current_token(), tokens[2])
        self.assertFalse(self.game.kick("nope"))

    def test_reset_keeps_pool(self):
        self.game.set_strings([f"new {i}" for i in range(20)])
        self.game.join("A")
        self.game.reset()
        self.assertEqual(self.game.players, {})
        self.assertEqual(self.game.strings_pool[0], "new 0")

    def test_value_validation(self):
        for bad in (0, 13, "x", None, True):
            with self.assertRaises(GameError):
                self.game.set_max_bingos(bad)
        self.game.set_max_bingos(3)
        with self.assertRaises(GameError):
            self.game.set_turn_seconds(601)
        with self.assertRaises(GameError):
            self.game.set_strings(["a"] * 20)  # dedupes to 1
        with self.assertRaises(GameError):
            self.game.set_strings([1, 2, 3])
        with self.assertRaises(GameError):
            self.game.set_strings(["x" * 301] + PHRASES)

    def test_turn_timer(self):
        t1, _ = self.game.join("A")
        t2, _ = self.game.join("B")
        self.assertFalse(self.game.tick())  # timer off
        self.game.set_turn_seconds(30)
        self.clock.now += 29
        self.assertFalse(self.game.tick())
        self.assertAlmostEqual(self.game.public_state()["turn_remaining"], 1.0)
        self.clock.now += 1
        self.assertTrue(self.game.tick())
        self.assertEqual(self.game.current_token(), t2)

    def test_pick_for_current(self):
        self.game.join("A")
        self.assertTrue(self.game.pick_for_current(lambda n: n + " (admin)"))
        self.assertEqual(self.game.called[0]["by"], "A (admin)")


class SnapshotTests(unittest.TestCase):
    def test_off_by_default_and_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.json")
            g = GameState(PHRASES)
            g.join("A")
            self.assertFalse(os.path.exists(path))

            g = GameState(PHRASES, state_file=path)
            token, p = g.join("A")
            g.pick(token, p["board"]["cells"][0])
            self.assertTrue(os.path.exists(path))

            g2 = GameState(PHRASES, state_file=path)
            self.assertTrue(g2.load_snapshot())
            self.assertEqual(g2.players[token]["name"], "A")
            self.assertEqual(len(g2.called), 1)

            g3 = GameState(PHRASES, state_file=path)
            self.assertFalse(g3.load_snapshot(expected_pool=[f"other {i}" for i in range(20)]))

    def test_corrupt_file_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.json")
            with open(path, "w") as f:
                f.write("{not json")
            g = GameState(PHRASES, state_file=path)
            self.assertFalse(g.load_snapshot())
            self.assertEqual(g.players, {})


if __name__ == "__main__":
    unittest.main()
