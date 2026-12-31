"""All tunable limits in one place."""

MAX_PLAYERS = 30
MAX_NAME_LEN = 24            # characters (Unicode code points), not bytes: 24 Arabic letters fit
MAX_PHRASE_LEN = 300         # characters per phrase
MIN_PHRASES = 16             # enough for a 4x4 board
MAX_PHRASES = 100
MAX_BINGOS = 12              # 5 rows + 5 columns + 2 diagonals
MAX_TURN_SECONDS = 600       # 0 disables the turn timer

SMALL_BODY_MAX = 1024        # bytes: /api/join, /api/me, /api/pick
ADMIN_BODY_MAX = 16 * 1024   # bytes: /api/admin (carries the phrase list)

MAX_SSE_CLIENTS = 64         # concurrent live-update connections
SOCKET_TIMEOUT = 30          # seconds before a stalled socket is dropped
KEEPALIVE_SECONDS = 15       # must stay below SOCKET_TIMEOUT

STRONG_SECRET_LEN = 16       # admin secrets shorter than this are treated as weak PINs
