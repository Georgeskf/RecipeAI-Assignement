"""Per-domain rate limit shared by ALL workers, stored in Redis.

The assignment's rule: with 8 workers and a limit of 1 request per second, the site must still
get at most 1 request per second in total. A sleep inside each worker cannot do that (8 workers
would each send 1/s), so the schedule lives in Redis, which every worker shares.

Algorithm: GCRA ("generic cell rate algorithm", a token bucket written as one timestamp).
Redis keeps, per host, the time at which the next request is allowed (the "theoretical arrival
time", TAT). A worker asks for a slot; one Lua script, run atomically by Redis, gives it the
earliest free slot and moves the TAT one interval forward. Two workers can never get the same
slot, whatever their number, and the clock is Redis' own, so workers' clocks do not matter.

    rate 1/s, burst 1:  worker A -> wait 0 s, B -> 1 s, C -> 2 s, D -> 3 s ... (1 request per second)
    burst 3:            the first 3 go at once, then 1 per second
"""

from __future__ import annotations

import time
from collections.abc import Callable

# KEYS[1] = ratelimit:<host>   ARGV[1] = interval in ms   ARGV[2] = burst
# Returns how many milliseconds the caller must wait before sending its request.
_GCRA_LUA = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local interval = tonumber(ARGV[1])
local tolerance = interval * (tonumber(ARGV[2]) - 1)
local tat = tonumber(redis.call('GET', KEYS[1]) or '0')
local send_at = math.max(now, tat - tolerance)
local new_tat = math.max(tat, now) + interval
redis.call('SET', KEYS[1], new_tat, 'PX', math.ceil(new_tat - now + interval))
return send_at - now
"""


class RateLimiter:
    def __init__(self, redis_client, key_prefix: str = "ratelimit:"):
        self.redis = redis_client
        self.key_prefix = key_prefix
        self._script = redis_client.register_script(_GCRA_LUA)

    @staticmethod
    def interval_ms(rps: float, crawl_delay_s: float | None = None) -> int:
        """Milliseconds between requests: from the configured rate, or robots.txt Crawl-delay if slower."""
        interval = 1000.0 / rps
        if crawl_delay_s:
            interval = max(interval, crawl_delay_s * 1000.0)
        return max(1, round(interval))

    def reserve(self, host: str, rps: float, burst: int = 1, crawl_delay_s: float | None = None) -> float:
        """Book the next free slot for `host`; returns the seconds to wait before sending."""
        wait_ms = self._script(keys=[self.key_prefix + host],
                               args=[self.interval_ms(rps, crawl_delay_s), max(1, burst)])
        return max(0, int(wait_ms)) / 1000.0

    def wait(self, host: str, rps: float, burst: int = 1, crawl_delay_s: float | None = None,
             sleep: Callable[[float], None] = time.sleep) -> float:
        """Block until this worker may send a request to `host`; returns the time waited."""
        delay = self.reserve(host, rps, burst, crawl_delay_s)
        if delay > 0:
            sleep(delay)
        return delay
