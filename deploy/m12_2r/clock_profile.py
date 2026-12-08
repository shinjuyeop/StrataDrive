"""Reconstruct original-runtime clock contracts from ordered peer observations."""
import csv
from bisect import bisect_right
from functools import lru_cache

from bounded_clock import Bridge, ClockError, LIMIT, SECOND, spread


def exchanges(path):
    with path.open() as stream:
        return [tuple(int(r[k]) for k in ('a1','b2','b3','a4')) for r in csv.DictReader(stream)]


class Profile:
    def __init__(self, run, *, allow_unconfirmed_tail=False):
        rows = exchanges(run/'trial/native-clock.csv')
        if (len(rows)<8 or any(not (0<a<=d and 0<b<=c) or c-b>d-a for a,b,c,d in rows)
                or any(y[0]<x[3] for x,y in zip(rows,rows[1:]))):
            raise ValueError('invalid four-stamp clock evidence')
        peer = run/'nx/carla-clock.csv'
        self.dynamic = peer.is_file()
        self.unconfirmed_exchanges = 0
        self.confirmed_through = None
        self.bridge = Bridge()
        if self.dynamic:
            confirmed = exchanges(peer)
            if rows != confirmed:
                if not allow_unconfirmed_tail or len(confirmed) < 8 or rows[:len(confirmed)] != confirmed:
                    raise ValueError('Host/NX four-stamp records disagree')
                self.unconfirmed_exchanges = len(rows) - len(confirmed)
                self.confirmed_through = confirmed[-1][3]
                rows = confirmed
            for row in rows:
                self.bridge.observe(*row)
        else:
            self.low = max(c-d for a,b,c,d in rows[:8])-1_000_000
            self.high = min(b-a for a,b,c,d in rows[:8])+1_000_000

    def count(self, t):
        return bisect_right(self.bridge.starts,t)

    def bounds(self, host, n=None):
        if self.confirmed_through is not None and host > self.confirmed_through:
            raise ClockError('beyond mutually recorded clock prefix')
        if not self.dynamic:
            return host+self.low, host+self.high
        gs = self.bridge.history
        i = self.count(host) if n is None else min(self.count(host),n)
        if not i:
            if n==0 or not gs:
                raise ClockError('no initial anchor')
            g = gs[0]
            dt = g.at-host
            if dt >= SECOND or g.high-g.low+2*spread(dt)>LIMIT:
                raise ClockError('before certified interval')
            return host+g.low-spread(dt), host+g.high+spread(dt)
        return gs[i-1].bounds(host)

    def source(self,t):
        return self.bounds(t)[0]

    @lru_cache(maxsize=4096)
    def first(self,nx,n):
        if not self.dynamic:
            return nx-self.high
        gs = self.bridge.history
        if not n or not nx:
            return 0
        # Monotone upper map. Search a bounded certified interval on each
        # side of the first anchor whose published upper reaches the target.
        left,right=0,n
        while left<right:
            m=(left+right)//2
            if gs[m].bounds(gs[m].at)[1]>=nx:
                right=m
            else:
                left=m+1
        if left:
            g=gs[left-1]
            lo=g.at
            hi=gs[left].at-1 if left<n else g.at+SECOND-1
        else:
            g=gs[0]
            lo=max(1,g.at-SECOND+1)
            hi=g.at
            if g.at+g.high-nx>=SECOND:
                return 0
        def upper(t):
            return max(g.upper_floor, t+g.high+spread(t-g.at)) if t>=g.at else t+g.high+spread(g.at-t)
        if not left and upper(lo)>nx:
            return 0
        if upper(hi)<nx:
            return gs[left].at if left<n else 0
        while lo<hi:
            m=(lo+hi)//2
            if upper(m)>=nx:
                hi=m
            else:
                lo=m+1
        try:
            lower, upper_bound=self.bounds(lo,n)
        except ClockError:
            return 0
        return lo if nx<=upper_bound and (lo>1) else 0

    @lru_cache(maxsize=4096)
    def deadline(self,nx,n):
        if not self.dynamic:
            return self.first(nx,n)
        cap=self.first(nx,n)
        for earlier in range(n-1,0,-1):
            at=self.bridge.starts[earlier-1]
            if at+2*SECOND<=cap:
                break
            if at<cap:
                prior=self.first(nx,earlier)
                if prior:
                    cap=min(cap,prior)
        return cap
