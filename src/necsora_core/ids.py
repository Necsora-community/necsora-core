"""Monotonic ULID generation (time-sortable identifiers), without external dependencies.

Within the same millisecond the random part is incremented instead of regenerated, so ids
created by one process are strictly increasing: ordering by id equals creation order.
"""

import os
import threading
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32
_RANDOM_MAX = (1 << 80) - 1

_lock = threading.Lock()
_last_ms = -1
_last_random = 0


def new_ulid() -> str:
    """Return a new 26-character ULID: 48-bit millisecond timestamp + 80 random bits."""
    global _last_ms, _last_random
    with _lock:
        now_ms = time.time_ns() // 1_000_000
        if now_ms <= _last_ms:
            # Same (or earlier, if the clock went back) millisecond: keep the last
            # timestamp and increment the random part.
            now_ms = _last_ms
            if _last_random >= _RANDOM_MAX:
                now_ms += 1  # overflow: move to the next millisecond
                _last_random = int.from_bytes(os.urandom(10), "big") >> 1
            else:
                _last_random += 1
        else:
            # Keep headroom so increments within this millisecond cannot overflow.
            _last_random = int.from_bytes(os.urandom(10), "big") >> 1
        _last_ms = now_ms
        value = now_ms << 80 | _last_random

    chars = []
    for _ in range(26):
        value, remainder = divmod(value, 32)
        chars.append(_ALPHABET[remainder])
    return "".join(reversed(chars))
