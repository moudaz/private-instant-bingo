import http.client
import json
import threading
import unittest

from bingo.game import GameState
from bingo.limits import ADMIN_BODY_MAX, SMALL_BODY_MAX
from bingo.server import App, BingoServer, load_lang, load_phrases

SECRET = "test-secret-0123456789"


class ServerTests(unittest.TestCase):
    def setUp(self):
        lang = load_lang("ar")
        self.game = GameState(load_phrases(None, "ar"))
        self.app = App(self.game, lang, SECRET, max_sse=1)
        self.server = BingoServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=data, headers=hdrs)
        res = conn.getresponse()
        payload = res.read()
        conn.close()
        return res, payload

    def post(self, path, body):
        res, payload = self.request("POST", path, body)
        return res.status, json.loads(payload)

    def test_page_and_headers(self):
        res, body = self.request("GET", "/")
        self.assertEqual(res.status, 200)
        self.assertIn("script-src 'self'", res.getheader("Content-Security-Policy"))
        self.assertEqual(res.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(res.getheader("Server"), "bingo")
        html = body.decode()
        self.assertIn('dir="rtl"', html)
        self.assertNotIn("{{", html)
        self.assertNotIn("googleapis", html)
        self.assertNotIn("onclick", html)
        for path in ("/app.js", "/style.css"):
            self.assertEqual(self.request("GET", path)[0].status, 200)
        self.assertEqual(self.request("GET", "/../bingo/server.py")[0].status, 404)

    def test_request_validation(self):
        res, _ = self.request("POST", "/api/join", raw=b'{"name":"a"}', headers={"Content-Type": "text/plain"})
        self.assertEqual(res.status, 415)
        res, _ = self.request("POST", "/api/join", raw=b"x" * (SMALL_BODY_MAX + 1))
        self.assertEqual(res.status, 413)
        res, _ = self.request("POST", "/api/join", raw=b"{bad")
        self.assertEqual(res.status, 400)
        res, _ = self.request("POST", "/api/join", raw=b"[1,2]")
        self.assertEqual(res.status, 400)
        nested = b"[" * 8000 + b"]" * 8000  # fits in the admin limit, but would overflow the JSON parser
        res, _ = self.request("POST", "/api/admin", raw=nested)
        self.assertEqual(res.status, 400)
        res, _ = self.request("POST", "/api/admin", raw=b"x" * (ADMIN_BODY_MAX + 1))
        self.assertEqual(res.status, 413)

    def test_identity_cannot_be_stolen(self):
        status, a = self.post("/api/join", {"name": "أحمد"})
        self.assertEqual(status, 200)
        status, b = self.post("/api/join", {"name": "سارة"})
        state = json.loads(self.request("GET", "/api/state")[1])
        self.assertNotIn(a["token"], json.dumps(state))
        self.assertEqual(state["current_turn"]["id"], a["player"]["id"])

        cell = next(c["i"] for c in a["board"]["cells"] if "i" in c)
        # Using the public id (what everyone can see) must fail.
        status, r = self.post("/api/pick", {"token": state["current_turn"]["id"], "i": cell})
        self.assertEqual(status, 404)
        status, r = self.post("/api/pick", {"token": b["token"], "i": cell})
        self.assertEqual(r["code"], "not_your_turn")
        status, r = self.post("/api/pick", {"token": a["token"], "i": cell})
        self.assertTrue(r["ok"])
        status, me = self.post("/api/me", {"token": a["token"]})
        self.assertEqual(me["player"]["name"], "أحمد")
        self.assertEqual(self.post("/api/me", {"token": "nope"})[0], 404)

    def test_admin_auth_and_lockout(self):
        for _ in range(5):
            status, r = self.post("/api/admin", {"pin": "wrong", "action": "reset"})
            self.assertEqual(status, 403)
        res, payload = self.request("POST", "/api/admin", {"pin": SECRET, "action": "reset"})
        self.assertEqual(res.status, 429)
        self.assertIsNotNone(res.getheader("Retry-After"))

    def test_admin_actions(self):
        status, r = self.post("/api/admin", {"pin": SECRET, "action": "get_strings"})
        self.assertEqual(len(r["strings"]), len(self.game.strings_pool))
        status, r = self.post("/api/admin", {"pin": SECRET, "action": "set_max_bingos", "max_bingos": 99})
        self.assertEqual(r["code"], "invalid_value")
        status, r = self.post("/api/admin", {"pin": SECRET, "action": "set_max_bingos", "max_bingos": 2})
        self.assertTrue(r["ok"])
        status, r = self.post("/api/admin", {"pin": SECRET, "action": "nope"})
        self.assertEqual(r["code"], "unknown_action")

    def test_sse_cap(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/events")
        res = conn.getresponse()
        self.assertEqual(res.status, 200)
        self.assertTrue(res.readline().startswith(b"event: state"))
        second, _ = self.request("GET", "/events")
        self.assertEqual(second.status, 503)
        conn.close()


if __name__ == "__main__":
    unittest.main()
