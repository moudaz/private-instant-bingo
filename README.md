# Arabic Bingo (`bingo.py`)

A self-hosted, single-file, turn-based Arabic Bingo web app built with Python's standard library. Uses Server-Sent Events (SSE) with an automatic HTTP polling fallback for real-time updates, and stores session state locally in JSON.

## Features

- **AI Generated** — Assume everything is broken :D .
- **Zero dependencies** — Runs with Python 3 standard library only.
- **Turn-based multiplayer** — Up to 30 players; picking a square marks it on every player's board simultaneously.
- **Admin panel** — Skip turns, pick randomly for the current player, kick players, edit phrases, set max bingos to auto-end, end/resume, or reset the game.
- **Caller tracking & truncation** — Shows who picked each square with clean truncation and a tap-and-hold (long press) popup for full names and long phrases.
- **Late-joiner friendly** — New players automatically receive boards pre-marked with previously called phrases.
- **Persistence** — Saves state snapshots to `/tmp/arabic_bingo_state.json`.

## Quick Start (Any Linux Machine)

1. **Ensure Python 3 is installed:**

```bash
python3 --version
```

2. **(Optional) Load your custom phrases JSON:**

```bash
cp arabic_bingo_state.json /tmp/arabic_bingo_state.json
```

3. **Run the server:**

```bash
python3 bingo.py
```

By default, it starts on port `8000` with Admin PIN `12345` and prints the clickable Admin URL in the terminal.

## Custom Port & Admin PIN

Override defaults using environment variables:

```bash
PORT=8888 ADMIN_PIN=1234 python3 bingo.py
```

- **Player URL:** `http://127.0.0.1:8888`
- **Admin URL:** `http://127.0.0.1:8888/#admin=1234`

## Sharing with Other Players

### Option A: Cloudflare Quick Tunnel (Recommended)

Works over any network (Wi-Fi or cellular) without router port forwarding:

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

Check the logs and share the generated `https://<random>.trycloudflare.com` link with players, and append `/#admin=12345` for your admin view.

### Option B: Same Wi-Fi (LAN)

Change `"127.0.0.1"` to `"0.0.0.0"` at the bottom of `bingo.py`, restart the server, and have players visit `http://<YOUR_LOCAL_IP>:8000`.

## Optional Bash Helpers (`~/.bashrc`)

Add these shortcuts to your `~/.bashrc` to quickly reload config, launch the game, and start a tunnel:

```bash
# Reload ~/.bashrc quickly
alias sourceit="source ~/.bashrc"

# Start Bingo with optional port and admin PIN: doBingo [port] [pin]
doBingo() {
  PORT="${1:-8000}" ADMIN_PIN="${2:-12345}" python3 bingo.py
}

# Start a Cloudflare Quick Tunnel on the given port (defaults to 8000)
doTunnel() {
  cloudflared tunnel --url "http://127.0.0.1:${1:-8000}"
}
```

Reload once with `source ~/.bashrc`, then use them anytime:

```bash
sourceit
doBingo 8888 1234
doTunnel 8888
```

## Notes

- If `/tmp/arabic_bingo_state.json` is missing or unreadable, `bingo.py` falls back to `DEFAULT_STRINGS` inside the script.
- To reset the game completely, use the Admin Panel's reset button or delete `/tmp/arabic_bingo_state.json`.
