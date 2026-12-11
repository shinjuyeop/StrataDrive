"""Exercise the fail-closed behavior that isn't covered by M11 local tests."""
import hashlib
import socket
from threading import Timer
import unittest

from wire import Capture, ClockBounds, MAGIC, PREFIX, Session, fixed_json

RUN = "a" * 32
ALT = "b" * 32


class WireTest(unittest.TestCase):
    def setUp(self):
        self.a, self.b = socket.socketpair()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)

    def test_round_trip_preserves_native_source(self):
        sender = Session(self.a, RUN, "control")
        receiver = Session(self.b, RUN, "control")
        sender.send("input", {"source_ns": 4, "expires_ns": 10, "application": 42}, b"WHEEL")
        header, payload = receiver.receive({"input"})
        self.assertEqual((header["source_ns"], header["expires_ns"], header["application"], payload),
                         (4, 10, 42, b"WHEEL"))

    def test_rejects_mutated_old_epoch_reversed_duplicate_and_truncated(self):
        params = [(ALT, 1, b"a", b"a"), (RUN, 2, b"a", b"a"), (RUN, 0, b"a", b"a"),
                  (RUN, 1, b"a", b"b"), (RUN, 1, b"abc", b"a")]
        for run, sequence, digest, body in params:
            with self.subTest(run=run, sequence=sequence, size=len(digest)):
                a, b = socket.socketpair()
                with a, b:
                    header = fixed_json(dict(lane="control", run=run, seq=sequence, kind="input",
                                             sha256=hashlib.sha256(digest).hexdigest()))
                    a.sendall(PREFIX.pack(MAGIC, len(header), len(digest)) + header + body)
                    a.shutdown(socket.SHUT_WR)
                    rx = Session(b, RUN, "control")
                    with self.assertRaises((EOFError, ValueError)):
                        rx.receive({"input"})
                    self.assertTrue(rx.failed)
                    with self.assertRaises(RuntimeError):
                        rx.receive({"input"})

    def test_duplicate_after_an_accepted_record_is_rejected(self):
        tx = Session(self.a, RUN, "clock")
        rx = Session(self.b, RUN, "clock")
        tx.send("ping", {"a1": 1})
        rx.receive({"ping"})
        tx.sent = 0
        tx.send("ping", {"a1": 1})
        with self.assertRaises(ValueError):
            rx.receive({"ping"})

    def test_vision_idle_deadline_allows_gap_before_a_complete_record(self):
        tx = Session(self.a, RUN, "vision")
        rx = Session(self.b, RUN, "vision", timeout_s=.1)
        send_later = Timer(.2, tx.send, args=("end", {}))
        send_later.start()
        self.addCleanup(send_later.join)
        self.assertEqual(rx.receive({"end"}, idle_timeout_s=2)[0]["kind"], "end")

    def test_partial_vision_record_still_has_a_bounded_transfer_deadline(self):
        rx = Session(self.b, RUN, "vision", timeout_s=.1)
        self.a.sendall(b"S")
        with self.assertRaises(TimeoutError) as failure:
            rx.receive({"end"}, idle_timeout_s=2)
        self.assertNotEqual(str(failure.exception), "record idle deadline")
        self.assertTrue(rx.failed)

    def test_capture_phase_expiry_and_clock_interval(self):
        stamp = Capture(1, 2, 3, 4, 10, 100_000_000, 14, 140_000_000, 200_000_000, 500, 510)
        stamp.validate()
        from dataclasses import replace

        with self.assertRaises(ValueError):
            replace(stamp, barrier_frame=15).validate()
        with self.assertRaises(ValueError):
            replace(stamp, expires_ns=200_001_000).validate()
        offset = ClockBounds.exchange(1000, 2050, 2060, 1100)
        self.assertEqual((offset.lower_ns, offset.upper_ns), (960, 1050))
        self.assertEqual(offset.target_age_interval(1000, 2070), (20, 110))


if __name__ == "__main__":
    unittest.main()
