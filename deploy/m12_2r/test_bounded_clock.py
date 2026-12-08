"""Known-clock qualification independent of CARLA, socket delay and OS scheduling."""
import random
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from tempfile import TemporaryDirectory

from bounded_clock import Bridge, ClockError, Deadline, Generation, LIMIT, MAX, PPM, SECOND, Source
from clock_profile import Profile

H = 8_000_000_000_000_000_000
N = 700_000_000_000_000_000


def truth(rate_sequence):
    def measure(host):
        i, rem = divmod(host-H, SECOND)
        cycles, index = divmod(i, len(rate_sequence))
        ticks = (cycles*sum(rate_sequence)+sum(rate_sequence[:index]))*SECOND
        return N+host-H+(ticks+rate_sequence[index]*rem)//1_000_000
    return measure


def stamp(t, fn, outbound=100_000, inbound=170_000):
    return t, fn(t+outbound), fn(t+outbound+4000), t+outbound+4000+inbound


def seed(fn):
    bridge = Bridge()
    for i in range(8):
        bridge.observe(*stamp(H+i*1_000_000, fn))
    return bridge


class KnownClock(unittest.TestCase):
    def verify_path(self, rates):
        fn = truth(rates)
        bridge = seed(fn)
        rng = random.Random(6315)
        last_host = bridge.starts[-1]
        last = bridge.bounds(last_host)
        for i in range(1, 161):
            row = stamp(H+i*250_000_000, fn, rng.randrange(100, 900_000), rng.randrange(100, 800_000))
            for t in (row[0], row[3]-1, row[3]):
                bounds = bridge.bounds(t)
                self.assertTrue(bounds[0] <= fn(t) <= bounds[1])
            source = Source.capture(bridge, last_host)
            bridge.observe(*row)
            t = row[3]
            l, u = bridge.bounds(t)
            self.assertTrue(last[0] <= l <= fn(t) <= u and u >= last[1])
            self.assertTrue(all(x <= y for x,y in zip(bridge.bounds(t-1), (l,u))))
            self.assertEqual(source, Source.capture(bridge, last_host))
            end = t+12_000_000
            start_n, end_n = bridge.interval(t, end)
            self.assertLessEqual(start_n, fn(t))
            self.assertGreaterEqual(end_n, fn(end))
            earliest = bridge.inverse(fn(end), t, end, True)
            latest = bridge.inverse(fn(end), t, end, False)
            self.assertLessEqual(earliest, end)
            self.assertEqual(latest, end)
            self.assertGreaterEqual(bridge.bounds(earliest)[1], fn(end))
            if earliest > t:
                self.assertLess(bridge.bounds(earliest-1)[1], fn(end))
            last_host, last = t, (l,u)

    def test_constant_offset(self):
        self.verify_path([0])

    def test_constant_rate_exact_limits(self):
        for rate in [-PPM, PPM]:
            self.verify_path([rate])

    def test_rate_reversal_and_asymmetry(self):
        self.verify_path([-1000, 1199, -700, 405])

    def test_rtt_outlier_then_gap(self):
        fn = truth([230])
        bridge = seed(fn)
        previous = bridge.starts[-1]
        self.assertFalse(bridge.observe(*stamp(previous+100_000, fn, 5_000_000, 8_000_000)))
        self.assertEqual(bridge.starts[-1], previous)
        with self.assertRaisesRegex(ClockError, 'freshness'):
            bridge.observe(*stamp(previous+SECOND, fn))
        with self.assertRaises(ClockError):
            bridge.observe(*stamp(previous+SECOND+2_000_000, fn))

    def test_exclusive_freshness_and_inclusive_width(self):
        gen = Generation(1, H, N-H, N-H, N)
        gen.bounds(H+SECOND-1)
        with self.assertRaises(ClockError):
            gen.bounds(H+SECOND)
        Generation(1,H,N-H,N-H+LIMIT,0).bounds(H)
        with self.assertRaises(ClockError):
            Generation(1,H,N-H,N-H+LIMIT+1,0).bounds(H)
        with self.assertRaises(ClockError):
            Generation(1,MAX,0,1,0).bounds(MAX)

    def test_original_expiry_and_held_identity(self):
        fn = truth([300,-100])
        clock = seed(fn)
        t = clock.starts[-1]
        hold = Source.capture(clock,t)
        end = t+50_000_000
        expiry_nx = fn(end)
        deadline = Deadline(expiry_nx, clock.inverse(expiry_nx,t,end,True))
        clock.observe(*stamp(t+10_000_000,fn,100,200))
        tightened = deadline.tighten(clock,t+11_000_000,end)
        self.assertEqual(expiry_nx,tightened.nx)
        self.assertLessEqual(tightened.host,deadline.host)
        self.assertEqual(hold,Source.capture(clock,t))
        with self.assertRaises(FrozenInstanceError):
            hold.nx = 2
        with self.assertRaises(ClockError):
            Source.capture(clock,H-1)

    def test_contradiction_closes(self):
        fn = truth([0])
        bridge = seed(fn)
        a,b,c,d = stamp(H+100_000_000,fn)
        with self.assertRaisesRegex(ClockError,'causality'):
            bridge.observe(a,b+8_000_000,c+8_000_000,d)
        with self.assertRaises(ClockError):
            bridge.bounds(d)
        with self.assertRaises(ClockError):
            bridge.observe(*stamp(d+1,fn))

    def test_invalid_order(self):
        bridge = seed(truth([0]))
        with self.assertRaisesRegex(ClockError,'exchange'):
            bridge.observe(H,N,N,H+1000)

    def test_diagnostic_clock_prefix_has_a_conservative_cutoff(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / 'trial').mkdir()
            (run / 'nx').mkdir()
            host = run / 'trial/native-clock.csv'
            peer = run / 'nx/carla-clock.csv'
            fn = truth([0])
            exchanges = [stamp(H+i*1_000_000, fn) for i in range(9)]

            def write(path, rows):
                path.write_text('a1,b2,b3,a4\n' + ''.join(','.join(map(str, row)) + '\n' for row in rows))

            write(host, exchanges)
            write(peer, exchanges[:8])
            with self.assertRaisesRegex(ValueError, 'disagree'):
                Profile(run)
            profile = Profile(run, allow_unconfirmed_tail=True)
            self.assertEqual(profile.unconfirmed_exchanges, 1)
            cutoff = exchanges[7][3]
            low, high = profile.bounds(cutoff)
            self.assertLessEqual(low, fn(cutoff))
            self.assertGreaterEqual(high, fn(cutoff))
            with self.assertRaisesRegex(ClockError, 'prefix'):
                profile.bounds(cutoff+1)
            write(peer, exchanges[1:])
            with self.assertRaisesRegex(ValueError, 'disagree'):
                Profile(run, allow_unconfirmed_tail=True)


if __name__ == '__main__':
    unittest.main()
