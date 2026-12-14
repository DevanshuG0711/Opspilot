"""Rate limiting (R3b): at most `limit` calls per `window` per key (an IP, a user).

Kept in memory: right for one API process. With several copies of the API (R4) the counts must
live in a shared place instead (Postgres or Redis), or each copy would allow `limit` on its own.
"""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class RateLimiter:
    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.calls: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()  # requests run in several threads at once

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self.lock:
            calls = self.calls[key]
            while calls and calls[0] <= now - self.window:
                calls.popleft()  # forget calls older than the window
            if len(calls) >= self.limit:
                return False
            calls.append(now)
            return True
