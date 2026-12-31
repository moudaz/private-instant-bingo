import unittest

from bingo.security import AdminGuard, clean_phrases, clean_text


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class CleanTests(unittest.TestCase):
    def test_clean_text(self):
        self.assertIsNone(clean_text(5))
        self.assertEqual(clean_text("  أحمد \t علي  "), "أحمد علي")
        self.assertEqual(clean_text("a\u202eb\u0000c"), "abc")
        self.assertEqual(clean_text("أَحْمَد"), "أَحْمَد")  # diacritics are kept

    def test_clean_phrases(self):
        out = clean_phrases([f"p{i}" for i in range(16)] + ["", "p0"])
        self.assertEqual(len(out), 16)
        for bad in ("str", [f"p{i}" for i in range(15)], [f"p{i}" for i in range(101)], [None] * 16):
            with self.assertRaises(ValueError):
                clean_phrases(bad)


class GuardTests(unittest.TestCase):
    def test_backoff_per_ip(self):
        clock = FakeClock()
        g = AdminGuard("s" * 22, clock=clock)
        self.assertFalse(g.weak)
        for _ in range(AdminGuard.FREE_TRIES):
            self.assertEqual(g.attempt("1.1.1.1", "wrong"), (False, 0))
        ok, retry = g.attempt("1.1.1.1", "s" * 22)  # even the right secret is refused while locked
        self.assertFalse(ok)
        self.assertGreater(retry, 0)
        self.assertEqual(g.attempt("2.2.2.2", "s" * 22), (True, 0))  # other IPs unaffected
        clock.now += 2
        self.assertEqual(g.attempt("1.1.1.1", "s" * 22), (True, 0))
        self.assertEqual(g.attempt("1.1.1.1", None), (False, 0))

    def test_global_cap_only_for_weak_pin(self):
        clock = FakeClock()
        weak = AdminGuard("1234", clock=clock)
        for i in range(AdminGuard.GLOBAL_FAILS_PER_MINUTE):
            weak.attempt(f"10.0.0.{i}", "0000")
        self.assertGreater(weak.attempt("10.9.9.9", "1234")[1], 0)

        strong = AdminGuard("s" * 22, clock=clock)
        for i in range(AdminGuard.GLOBAL_FAILS_PER_MINUTE):
            strong.attempt(f"10.0.0.{i}", "0000")
        self.assertEqual(strong.attempt("10.9.9.9", "s" * 22), (True, 0))


if __name__ == "__main__":
    unittest.main()
