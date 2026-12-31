"""HTTP server and command-line entry point. Standard library only."""

import argparse
import html
import ipaddress
import json
import os
import pkgutil
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import VERSION
from .game import GameError, GameState
from .limits import (
    ADMIN_BODY_MAX,
    KEEPALIVE_SECONDS,
    MAX_BINGOS,
    MAX_NAME_LEN,
    MAX_PHRASE_LEN,
    MAX_PHRASES,
    MAX_SSE_CLIENTS,
    MAX_TURN_SECONDS,
    MIN_PHRASES,
    SMALL_BODY_MAX,
    SOCKET_TIMEOUT,
    STRONG_SECRET_LEN,
)
from .security import AdminGuard, clean_phrases

PKG = __package__ or "bingo"
# All on-disk files (only with --persist) live in one folder, easy to find and delete.
DEFAULT_STATE_FILE = os.path.join(tempfile.gettempdir(), "bingo", "state.json")

SECURITY_HEADERS = (
    ("Content-Security-Policy",
     "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
     "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)

ERROR_STATUS = {"unknown_player": 404}


# ---------------------------------------------------------------- resources
def resource(name):
    """Read a bundled file; works from a folder or from inside a .pyz zipapp."""
    data = pkgutil.get_data(PKG, name)
    if data is None:
        raise OSError(f"missing bundled file: {name}")
    return data


def load_lang(spec):
    """`spec` is a bundled language code (ar, en) or a path to a language JSON file.
    Missing keys fall back to English."""
    base = json.loads(resource("lang/en.json"))
    if spec.lower().endswith(".json"):
        with open(spec, encoding="utf-8") as f:
            data = json.load(f)
    elif re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})?", spec):
        try:
            data = json.loads(resource(f"lang/{spec}.json"))
        except OSError:
            raise ValueError(f"unknown language '{spec}' (bundled: ar, en; or pass a .json file)") from None
    else:
        raise ValueError(f"invalid language '{spec}'")
    ui = dict(base["ui"])
    ui.update({k: str(v) for k, v in data.get("ui", {}).items()})
    direction = data.get("dir", "ltr")
    return {"code": str(data.get("code", spec)), "dir": "rtl" if direction == "rtl" else "ltr", "ui": ui}


def load_phrases(path, lang_code):
    """Load phrases from .txt (one per line, # comments) or .json (list, or {"strings_pool": [...]})."""
    if path:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if path.lower().endswith(".json"):
            data = json.loads(text)
            if isinstance(data, dict):
                data = data.get("phrases", data.get("strings_pool"))
        else:
            data = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    else:
        try:
            data = json.loads(resource(f"phrases/{lang_code}.json"))
        except OSError:
            data = json.loads(resource("phrases/en.json"))
    return clean_phrases(data)


def build_static(lang):
    """Render index.html once at startup: UI text is HTML-escaped, boot data is a JSON data block."""
    limits = {
        "name_max": MAX_NAME_LEN,
        "phrase_max": MAX_PHRASE_LEN,
        "phrases_min": MIN_PHRASES,
        "phrases_max": MAX_PHRASES,
        "admin_body_max": ADMIN_BODY_MAX,
        "max_bingos_max": MAX_BINGOS,
        "turn_seconds_max": MAX_TURN_SECONDS,
    }
    boot = json.dumps({"ui": lang["ui"], "limits": limits}, ensure_ascii=False).replace("<", "\\u003c")
    values = {"lang": lang["code"], "dir": lang["dir"]}
    values.update({k: str(v) for k, v in limits.items()})

    def substitute(match):
        key = match.group(1)
        if key == "boot":
            return boot
        if key in values:
            return html.escape(values[key])
        if key in lang["ui"]:
            return html.escape(lang["ui"][key])
        raise KeyError(f"index.html uses unknown placeholder {{{{{key}}}}}")

    page = re.sub(r"\{\{(\w+)\}\}", substitute, resource("static/index.html").decode("utf-8"))
    return {
        "/": (page.encode("utf-8"), "text/html; charset=utf-8"),
        "/app.js": (resource("static/app.js"), "text/javascript; charset=utf-8"),
        "/style.css": (resource("static/style.css"), "text/css; charset=utf-8"),
    }


# ---------------------------------------------------------------- app
class App:
    def __init__(self, game, lang, admin_secret, trust_cf=False, max_sse=MAX_SSE_CLIENTS):
        self.game = game
        self.lang = lang
        self.lock = threading.Lock()
        self.clients = set()
        self.max_sse = max_sse
        self.trust_cf = trust_cf
        self.guard = AdminGuard(admin_secret)
        self.instance = secrets.token_hex(4)  # lets clients notice a server restart
        self.static = build_static(lang)

    def t(self, key, **params):
        text = self.lang["ui"].get(key, key)
        try:
            return text.format(**params) if params else text
        except (KeyError, IndexError, ValueError):
            return text

    def state_bytes(self):
        state = self.game.public_state()
        state["instance"] = self.instance
        return json.dumps(state, ensure_ascii=False).encode("utf-8")

    def event_bytes(self):
        return b"event: state\ndata: " + self.state_bytes() + b"\n\n"

    def player_view(self, player):
        return {
            "player": {"id": player["id"], "name": player["name"]},
            "board": self.game.board_view(player),
            "version": self.game.version,
        }

    def broadcast(self):
        """Caller must hold self.lock."""
        msg = self.event_bytes()
        for wfile in list(self.clients):
            try:
                wfile.write(msg)
                wfile.flush()
            except Exception:
                self.clients.discard(wfile)

    def start_ticker(self):
        def run():
            while True:
                time.sleep(1)
                with self.lock:
                    if self.game.tick():
                        self.broadcast()

        threading.Thread(target=run, name="turn-timer", daemon=True).start()


ADMIN_ACTIONS = {
    "skip": lambda app, d: app.game.skip(),
    "pick_for_current": lambda app, d: app.game.pick_for_current(lambda name: app.t("picked_by_admin", name=name)),
    "end": lambda app, d: app.game.end(),
    "resume": lambda app, d: app.game.resume(),
    "reset": lambda app, d: app.game.reset(),
    "kick": lambda app, d: app.game.kick(d.get("target_id")),
    "set_max_bingos": lambda app, d: app.game.set_max_bingos(d.get("max_bingos")),
    "set_turn_seconds": lambda app, d: app.game.set_turn_seconds(d.get("turn_seconds")),
    "set_strings": lambda app, d: app.game.set_strings(d.get("strings")),
}


class RequestError(Exception):
    def __init__(self, status, key):
        super().__init__(key)
        self.status = status
        self.key = key


# ---------------------------------------------------------------- http
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = SOCKET_TIMEOUT

    POST_ROUTES = {
        "/api/join": (SMALL_BODY_MAX, "handle_join"),
        "/api/me": (SMALL_BODY_MAX, "handle_me"),
        "/api/pick": (SMALL_BODY_MAX, "handle_pick"),
        "/api/admin": (ADMIN_BODY_MAX, "handle_admin"),
    }

    @property
    def app(self):
        return self.server.app

    def version_string(self):
        return "bingo"  # don't advertise Python/OS versions

    def log_message(self, format, *args):
        pass  # no access logs: nothing about players is recorded

    def end_headers(self):
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        super().end_headers()

    # ---- responses
    def send_body(self, status, body, content_type, cache="no-store", extra=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status=200, extra=()):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_body(status, body, "application/json; charset=utf-8", extra=extra)

    def fail(self, status, key, extra=(), **params):
        self.send_json({"ok": False, "code": key, "error": self.app.t("err_" + key, **params)}, status, extra)

    def fail_game(self, err):
        self.fail(ERROR_STATUS.get(err.key, 400), err.key, **err.params)

    # ---- request parsing
    def read_json(self, limit):
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise RequestError(400, "bad_request")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            raise RequestError(400, "bad_request")
        if length > limit:
            self.close_connection = True  # body left unread
            raise RequestError(413, "too_large")
        if length == 0:
            return {}
        try:
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            # RecursionError: deeply nested JSON like [[[[...]]]] must not crash the handler.
            self.close_connection = True
            raise RequestError(400, "bad_request") from None
        if not isinstance(data, dict):
            raise RequestError(400, "bad_request")
        return data

    def client_ip(self):
        if self.app.trust_cf:
            header = self.headers.get("CF-Connecting-IP", "").strip()
            try:
                return str(ipaddress.ip_address(header))
            except ValueError:
                pass
        return self.client_address[0]

    # ---- routing
    def do_GET(self):
        path = urlparse(self.path).path
        static = self.app.static.get(path)
        if static:
            body, content_type = static
            self.send_body(200, body, content_type, cache="no-cache")
        elif path == "/events":
            self.stream_events()
        elif path == "/api/state":
            with self.app.lock:
                body = self.app.state_bytes()
            self.send_body(200, body, "application/json; charset=utf-8")
        else:
            self.fail(404, "not_found")

    def do_POST(self):
        route = self.POST_ROUTES.get(urlparse(self.path).path)
        if route is None:
            self.close_connection = True
            return self.fail(404, "not_found")
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            # Also blocks cross-site form posts: browsers must preflight JSON, and we never allow CORS.
            self.close_connection = True
            return self.fail(415, "unsupported_type")
        limit, method = route
        try:
            data = self.read_json(limit)
        except RequestError as err:
            return self.fail(err.status, err.key)
        getattr(self, method)(data)

    # ---- endpoints
    def stream_events(self):
        app = self.app
        with app.lock:
            full = len(app.clients) >= app.max_sse
        if full:
            return self.fail(503, "busy")
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            with app.lock:
                if len(app.clients) >= app.max_sse:
                    return
                app.clients.add(self.wfile)
                self.wfile.write(app.event_bytes())
            while self.wfile in app.clients:
                time.sleep(KEEPALIVE_SECONDS)
                self.wfile.write(b": keepalive\n\n")
        except Exception:
            pass
        finally:
            with app.lock:
                app.clients.discard(self.wfile)

    def handle_join(self, data):
        app = self.app
        with app.lock:
            try:
                token, player = app.game.join(data.get("name"))
            except GameError as err:
                result = err
            else:
                result = {"ok": True, "token": token, **app.player_view(player)}
                app.broadcast()
        if isinstance(result, GameError):
            return self.fail_game(result)
        self.send_json(result)

    def handle_me(self, data):
        app = self.app
        token = data.get("token")
        with app.lock:
            player = app.game.players.get(token) if isinstance(token, str) else None
            result = {"ok": True, **app.player_view(player)} if player else None
        if result is None:
            return self.fail(404, "unknown_player")
        self.send_json(result)

    def handle_pick(self, data):
        app = self.app
        with app.lock:
            try:
                app.game.pick(data.get("token"), data.get("i"))
            except GameError as err:
                result = err
            else:
                result = None
                app.broadcast()
        if result is not None:
            return self.fail_game(result)
        self.send_json({"ok": True})

    def handle_admin(self, data):
        app = self.app
        ok, retry_after = app.guard.attempt(self.client_ip(), data.get("pin"))
        if retry_after:
            return self.fail(429, "locked", extra=(("Retry-After", str(retry_after)),), n=retry_after)
        if not ok:
            return self.fail(403, "bad_pin")
        action = data.get("action")
        if action == "get_strings":
            with app.lock:
                strings = list(app.game.strings_pool)
            return self.send_json({"ok": True, "strings": strings})
        handler = ADMIN_ACTIONS.get(action) if isinstance(action, str) else None
        if handler is None:
            return self.fail(400, "unknown_action")
        with app.lock:
            try:
                changed = handler(app, data)
            except GameError as err:
                result = err
            else:
                result = None
                if changed:
                    app.broadcast()
        if result is not None:
            return self.fail_game(result)
        self.send_json({"ok": True})


class BingoServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, app):
        self.app = app
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, Handler)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], OSError):
            return  # disconnects and timeouts are normal; don't log client addresses
        super().handle_error(request, client_address)


# ---------------------------------------------------------------- cli
def lan_ip():
    """Best-effort LAN address. UDP connect sends no packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="bingo",
        description="Self-hosted, memory-less, turn-based multiplayer bingo. "
                    "Set ADMIN_PIN in the environment to choose the admin secret; otherwise a random one is generated.",
    )
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"),
                        help="address to bind (default 127.0.0.1; use 0.0.0.0 for LAN play)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")), help="port (default 8000)")
    parser.add_argument("--lang", default=os.environ.get("BINGO_LANG", "ar"),
                        help="UI language: ar, en, or a path to a language .json file (default ar)")
    parser.add_argument("--phrases", metavar="FILE",
                        help="phrases file: .txt (one per line) or .json (list or {\"strings_pool\": [...]})")
    parser.add_argument("--persist", nargs="?", const=DEFAULT_STATE_FILE, metavar="FILE",
                        help=f"save game state to disk so it survives restarts (off by default; FILE defaults to {DEFAULT_STATE_FILE}, "
                             "and temporary files are written next to FILE)")
    parser.add_argument("--turn-seconds", type=int, default=0,
                        help=f"auto-skip a player after this many seconds (0-{MAX_TURN_SECONDS}, default 0 = off)")
    parser.add_argument("--behind-tunnel", action="store_true",
                        help="trust Cloudflare's CF-Connecting-IP header for rate limiting (only with cloudflared)")
    parser.add_argument("--version", action="version", version=f"bingo {VERSION}")
    args = parser.parse_args(argv)
    if not 0 <= args.turn_seconds <= MAX_TURN_SECONDS:
        parser.error(f"--turn-seconds must be between 0 and {MAX_TURN_SECONDS}")
    return args


def main(argv=None):
    args = parse_args(argv)
    try:
        lang = load_lang(args.lang)
        phrases = load_phrases(args.phrases, lang["code"])
    except (OSError, ValueError) as err:
        sys.exit(f"bingo: {err}")

    game = GameState(phrases, state_file=args.persist, turn_seconds=args.turn_seconds)
    restored = bool(args.persist) and game.load_snapshot(expected_pool=phrases if args.phrases else None)

    secret = os.environ.get("ADMIN_PIN") or secrets.token_urlsafe(16)
    app = App(game, lang, secret, trust_cf=args.behind_tunnel)
    try:
        server = BingoServer((args.host, args.port), app)
    except OSError as err:
        sys.exit(f"bingo: cannot listen on {args.host}:{args.port}: {err}")
    app.start_ticker()

    shown_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    if ":" in shown_host:
        shown_host = f"[{shown_host}]"
    base_url = f"http://{shown_host}:{args.port}"
    print(f"Bingo {VERSION} on {base_url}  (language: {lang['code']}, phrases: {len(game.strings_pool)})", flush=True)
    if args.host in ("0.0.0.0", "::", ""):
        ip = lan_ip()
        if ip:
            print(f"LAN URL:   http://{ip}:{args.port}", flush=True)
    print(f"Admin URL (keep private): {base_url}/#admin={secret}", flush=True)
    if len(secret) < STRONG_SECRET_LEN:
        print(f"Warning: ADMIN_PIN is short; unset it to get a random {STRONG_SECRET_LEN}+ character token.", flush=True)
    if args.persist:
        print(f"Persistence: ON -> {args.persist}" + (" (restored saved game)" if restored else ""), flush=True)
    else:
        print("Persistence: off (everything is forgotten when the server stops)", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
