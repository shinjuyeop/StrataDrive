"""Integer four-stamp bridge. An instance is one session, including terminal closure."""
from bisect import bisect_right
from dataclasses import dataclass

SECOND = 1_000_000_000
LIMIT = 4_000_000
PPM = 1200
MAX = 2**63 - 1


def spread(delta):
    return (abs(delta) * PPM + 999_999) // 1_000_000


class ClockError(ValueError):
    pass


@dataclass(frozen=True)
class Generation:
    number: int
    at: int
    low: int
    high: int
    upper_floor: int

    def bounds(self, host):
        if host < self.at or host >= self.at + SECOND or host > MAX:
            raise ClockError("freshness")
        drift = spread(host - self.at)
        lower = host + self.low - drift
        upper = max(self.upper_floor, host + self.high + drift)
        if not 0 < lower <= upper <= MAX:
            raise ClockError("range")
        if upper - lower > LIMIT:
            raise ClockError("uncertainty")
        return lower, upper


class Bridge:
    def __init__(self):
        self.history = []
        self.starts = []
        self.state = None
        self.count = 0
        self.last_receive = 0
        self.closed = None

    def observe(self, a, b, c, d):
        if self.closed:
            raise ClockError(self.closed)
        try:
            return self._observe(a, b, c, d)
        except ClockError as exc:
            self.closed = str(exc)
            raise

    def _observe(self, a, b, c, d):
        if not (0 < a <= d <= MAX and 0 < b <= c <= MAX and
                a >= self.last_receive and c-b <= d-a+spread(d-a)):
            raise ClockError("exchange")
        self.last_receive = d
        floor = 0
        if self.history:
            published_lower, floor = self.history[-1].bounds(d)
        upper_a = b-a
        lower_d = c-d
        if self.state is None:
            upper_d = upper_a + spread(d-a)
        else:
            at, low, high = self.state
            if low-spread(a-at) > upper_a:
                raise ClockError("causality at send")
            upper_d = min(high+spread(d-at), upper_a+spread(d-a),
                          high+spread(a-at)+spread(d-a))
            lower_d = max(lower_d, low-spread(d-at))
        if self.history:
            lower_d = max(lower_d, published_lower-d)
        if lower_d > upper_d:
            raise ClockError("causality at receive")
        self.count += 1
        self.state = d, lower_d, upper_d
        if self.count < 8:
            return False
        # First calibration requires an informative intersection. Later renewals
        # also require an informative independent exchange, even when predicted
        # and measured intervals overlap.
        if ((not self.history and upper_d-lower_d > 2_000_000) or
                (self.history and b-a+spread(d-a)-(c-d) > LIMIT)):
            return False
        new = Generation(len(self.history)+1, d, lower_d, upper_d, floor)
        if max(floor-d, upper_d)-lower_d > LIMIT:
            return False
        new.bounds(d)
        self.history.append(new)
        self.starts.append(d)
        return True

    def generation_at(self, host):
        i = bisect_right(self.starts, host)-1
        if i < 0 or (self.closed and host >= self.last_receive):
            raise ClockError("unavailable")
        return self.history[i]

    def bounds(self, host):
        return self.generation_at(host).bounds(host)

    def interval(self, begin, end):
        if end < begin:
            raise ClockError("reversed interval")
        # Check the two sides of each publication boundary in this span.
        for index in range(bisect_right(self.starts, begin), bisect_right(self.starts, end)):
            self.bounds(self.starts[index]-1)
            self.bounds(self.starts[index])
        return self.bounds(begin)[0], self.bounds(end)[1]

    def inverse(self, nx, begin, end, earliest):
        """First upper >= nx or last lower <= nx within a certified Host interval."""
        low, high = self.interval(begin, end)
        if not low <= nx <= high:
            raise ClockError("inverse outside certified range")
        while begin < end:
            mid = (begin+end+(not earliest))//2
            lower, upper = self.bounds(mid)
            if earliest:
                if upper >= nx:
                    end = mid
                else:
                    begin = mid+1
            elif lower <= nx:
                begin = mid
            else:
                end = mid-1
        return begin


@dataclass(frozen=True)
class Source:
    host: int
    generation: int
    nx: int

    @classmethod
    def capture(cls, bridge, host):
        generation = bridge.generation_at(host)
        return cls(host, generation.number, generation.bounds(host)[0])


@dataclass(frozen=True)
class Deadline:
    nx: int
    host: int

    def tighten(self, bridge, begin, end):
        if self.host <= begin or self.nx <= bridge.bounds(begin)[1]:
            return Deadline(self.nx, min(self.host, begin))
        if self.nx > bridge.interval(begin, end)[1]:
            return self
        return Deadline(self.nx, min(self.host, bridge.inverse(self.nx, begin, end, True)))
