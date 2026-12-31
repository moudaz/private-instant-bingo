"""Input cleaning and admin brute-force protection."""

import collections
import hmac
import math
import threading
import time
import unicodedata

from .limits import MAX_PHRASE_LEN, MAX_PHRASES, MIN_PHRASES, STRONG_SECRET_LEN

# Control, format (incl. bidi overrides such as U+202E), surrogate and private-use characters.
_DROP_CATEGORIES = {"Cc", "Cf", "Cs", "Co"}


def clean_text(value):
    """Collapse whitespace and drop invisible/control characters. Returns None for non-strings."""
    if not isinstance(value, str):
        return None
    collapsed = " ".join(value.split())
    kept = "".join(ch for ch in collapsed if unicodedata.category(ch) not in _DROP_CATEGORIES)
    return " ".join(kept.split())


def clean_phrases(items):
    """Validate a phrase list: strings only, blanks skipped, duplicates removed, bounded size."""
    if not isinstance(items, list):
        raise ValueError("phrases must be a list of strings")
    out, seen = [], set()
    for item in items:
        text = clean_text(item)
        if text is None:
            raise ValueError("phrases must be a list of strings")
        if not text:
            continue
        if len(text) > MAX_PHRASE_LEN:
            raise ValueError(f"a phrase is longer than {MAX_PHRASE_LEN} characters")
        if text not in seen:
            seen.add(text)
            out.append(text)
    if not MIN_PHRASES <= len(out) <= MAX_PHRASES:
        raise ValueError(f"need between {MIN_PHRASES} and {MAX_PHRASES} unique phrases, got {len(out)}")
    return out


class AdminGuard:
    """Constant-time admin secret check with in-memory, per-IP exponential backoff.

    - After FREE_TRIES failures from one IP, that IP waits 1s, 2s, 4s, ... (capped).
    - For weak (short, user-chosen) PINs a global cap also applies, because behind a
      tunnel every client may share one IP. Strong generated tokens skip the global cap
      so an attacker can't lock the real admin out.
    - Nothing is written to disk; restarting the server clears all counters.
    """

    FREE_TRIES = 5
    GLOBAL_FAILS_PER_MINUTE = 30
    MAX_TRACKED_IPS = 1024

    def __init__(self, secret, clock=time.monotonic):
        self._secret = secret.encode("utf-8")
        self.weak = len(secret) < STRONG_SECRET_LEN
        self._max_delay = 900 if self.weak else 60
        self._clock = clock
        self._lock = threading.Lock()
        self._ips = {}  # ip -> [failures, locked_until, last_failure]
        self._recent = collections.deque()
        self._global_until = 0.0

    def attempt(self, ip, given):
        """Return (ok, retry_after_seconds). retry_after > 0 means the attempt was refused unchecked."""
        now = self._clock()
        with self._lock:
            wait = self._global_until - now
            rec = self._ips.get(ip)
            if rec:
                wait = max(wait, rec[1] - now)
            if wait > 0:
                return False, math.ceil(wait)
        ok = isinstance(given, str) and hmac.compare_digest(given.encode("utf-8"), self._secret)
        with self._lock:
            if ok:
                self._ips.pop(ip, None)
            else:
                self._record_failure(ip, now)
        return ok, 0

    def _record_failure(self, ip, now):
        rec = self._ips.get(ip) or [0, 0.0, 0.0]
        rec[0] += 1
        if rec[0] >= self.FREE_TRIES:
            rec[1] = now + min(2 ** min(rec[0] - self.FREE_TRIES, 20), self._max_delay)
        rec[2] = now
        self._ips[ip] = rec
        if self.weak:
            self._recent.append(now)
            while self._recent and now - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= self.GLOBAL_FAILS_PER_MINUTE:
                self._global_until = now + 60
                self._recent.clear()
        if len(self._ips) > self.MAX_TRACKED_IPS:
            self._prune(now)

    def _prune(self, now):
        for ip in [ip for ip, r in self._ips.items() if r[1] <= now and now - r[2] > 600]:
            del self._ips[ip]
        while len(self._ips) > self.MAX_TRACKED_IPS:
            del self._ips[min(self._ips, key=lambda k: self._ips[k][2])]
