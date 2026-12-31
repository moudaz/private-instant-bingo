# Arabic Bingo

A self-hosted, turn-based, multiplayer Bingo web app. Arabic by default: the interface and phrases are Arabic, right-to-left, unless you choose another language. Other languages work through a language file (see [Languages](#languages)). It uses only the Python 3 standard library and keeps everything in memory by default, so nothing is left behind when the server stops.

## Features

- **AI Generated**: Assume everything is broken :D
- **Zero dependencies**: Python 3.8+ standard library only. Runs on Linux, macOS, Windows and Termux.
- **Memory-less by default**: nothing is written to disk and there are no access logs. Browser identity lives in `sessionStorage`, so it disappears when the tab closes. Saving to disk is opt-in (`--persist`).
- **Privacy**: no third-party requests (system fonts only, no CDNs), `Referrer-Policy: no-referrer`, and no server or Python version in response headers.
- **Turn-based multiplayer**: up to 30 players. Picking a square marks it on every board at the same time.
- **Admin panel**: skip turns, pick randomly for the current player, kick players, edit phrases, set max bingos to auto-end, set a turn timer, end/resume, or reset.
- **Live updates**: Server-Sent Events, falling back to polling only while the live connection is down.
- **Arabic by default, any language via a language file**: English is bundled as a second example and as the fallback for missing text.

## Quick start

```bash
python3 -m bingo
```

The terminal prints the player URL and a **private admin URL**. Unless you set `ADMIN_PIN`, the admin URL contains a random token generated at each start.

```
Bingo 0.1.0 on http://127.0.0.1:8000  (language: ar, phrases: 35)
Admin URL (keep private): http://127.0.0.1:8000/#admin=Q3x...
Persistence: off (everything is forgotten when the server stops)
```

### Single-file build

```bash
python3 build_pyz.py          # creates dist/bingo.pyz (~26 KB)
python3 dist/bingo.pyz        # copy this one file anywhere Python 3 exists
```

## Options

| Option | Env var | Default | Description |
|---|---|---|---|
| `--host` | `HOST` | `127.0.0.1` | Use `0.0.0.0` to play over LAN (the LAN URL is printed) |
| `--port` | `PORT` | `8000` | |
| `--lang` | `BINGO_LANG` | `ar` | `ar`, `en`, or a path to your own language `.json` |
| `--phrases FILE` | | bundled | `.txt` (one phrase per line, `#` comments) or `.json` (list, or `{"strings_pool": [...]}`) |
| `--persist [FILE]` | | off | Save state so the game survives restarts. Default file: `<OS temp>/bingo/state.json`. Delete that folder to clean up. |
| `--turn-seconds N` | | `0` | Auto-skip a player after N seconds (0 = off; the admin can change it live) |
| `--behind-tunnel` | | off | Trust Cloudflare's `CF-Connecting-IP` header for rate limiting |
| | `ADMIN_PIN` | random | Fixed admin secret. Prefer the random one. Short PINs trigger a warning. |

The admin secret is set through the environment only.

Example with your own phrases (the old `arabic_bingo_state.json` format works as-is):

```bash
python3 -m bingo --phrases arabic_bingo_state.json
```

## Languages

Arabic is the default. Any other language can be used through a language file. Only Arabic (`ar`) and English (`en`) ship with the app.

```bash
python3 -m bingo                                   # Arabic (default)
python3 -m bingo --lang en                         # bundled English
python3 -m bingo --lang my_lang.json --phrases my_phrases.txt
```

To add a language, copy [`bingo/lang/en.json`](bingo/lang/en.json) and translate it:

```json
{
  "code": "fr",
  "dir": "ltr",
  "ui": { "title": "Bingo", "join_button": "Rejoindre", "...": "..." }
}
```

- `dir` is `rtl` or `ltr`.
- Any `ui` key you leave out falls back to English.
- Keep `{placeholders}` such as `{name}` and `{n}` as they are.
- Pass your own phrases with `--phrases`. Without it, phrases come from `bingo/phrases/<code>.json` if that file exists, otherwise from the English list.

Current limits:

- **One language per server.** Whoever starts the server chooses it; players can't switch.
- **Persian/Urdu spelling:** names and phrases have invisible formatting characters removed (to stop text-direction tricks). That also removes the zero-width non-joiner (ZWNJ) these languages use.
- **Western digits only** (1, 2, 3) in numbers the app inserts.
- **System fonts only**, so less common scripts depend on what each device has installed.

## Sharing with other players

### Option A: Same Wi-Fi (LAN)

```bash
python3 -m bingo --host 0.0.0.0
```

Players open the printed `LAN URL`. Traffic stays on your network and no third party is involved. **Security note:** this is plain, unencrypted HTTP. Anyone on the same Wi-Fi can capture the traffic, including names, player tokens and the admin token. Only use it on a network you trust, such as your home Wi-Fi, not a café or venue network.

### Option B: Cloudflare Quick Tunnel

Works over any network without port forwarding, and the connection is encrypted (HTTPS). **Privacy note:** Cloudflare terminates TLS, so it can see the traffic (names and picks).

1. Install `cloudflared`:
   - Debian/Ubuntu x86_64: `curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o /tmp/cloudflared.deb && sudo dpkg -i /tmp/cloudflared.deb`
   - Debian/Ubuntu ARM64 (Raspberry Pi / Linux on Android): same, with `cloudflared-linux-arm64.deb`
   - Arch: `sudo pacman -S cloudflared` · Termux: `pkg install cloudflared` · Windows: `winget install Cloudflare.cloudflared` · macOS: `brew install cloudflared`
2. Run the game and the tunnel:

```bash
python3 -m bingo --behind-tunnel
cloudflared tunnel --url http://127.0.0.1:8000
```

Share the `https://<random>.trycloudflare.com` link. For your admin view, append the `#admin=...` part printed by the server.

## Security model

- **Player identity**: each player gets a secret token on join, which only their own browser holds. The scoreboard shows a separate public ID, so seeing the scoreboard does not let anyone act as another player.
- **Admin secret**: a random 128-bit token by default. It is compared in constant time. It is removed from the address bar after loading so it doesn't leak through screen shares or history.
- **Brute-force protection** (in memory): after 5 failures an IP is backed off exponentially. For weak `ADMIN_PIN`s, a global cap is added as well.
- **Request limits**: request bodies are capped at 1 KB (16 KB for admin, which carries the phrase list). The server also checks JSON types, enforces a 24-character name limit (characters, not bytes) and phrase limits, and requires `Content-Type: application/json`, which blocks cross-site form posts.
- **Connection limits**: at most 64 live connections, and 30-second socket timeouts.
- **Headers**: strict `Content-Security-Policy` (no inline scripts or styles), `X-Frame-Options: DENY`, `nosniff`, `no-referrer`.

All limits live in [`bingo/limits.py`](bingo/limits.py).

## Development

```bash
python3 -m unittest discover -s tests -t .
```

Layout:

```
bingo/
  server.py      HTTP handler + CLI
  game.py        game rules/state (no networking)
  security.py    input cleaning, admin brute-force guard
  limits.py      all tunable limits
  static/        index.html, app.js, style.css
  lang/          UI text per language
  phrases/       default phrases per language
tests/
build_pyz.py     single-file build
```
