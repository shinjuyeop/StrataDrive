"""Run against a private M13 --native-tap tree via PYTHONPATH, on Linux."""
from collections import OrderedDict
from contextlib import closing
import os
import select
import socket
import time
import unittest
from unittest.mock import patch

from live_planning import FRAME, LEARNED_RELEASE, TapInbox, read_tap


class TapTest(unittest.TestCase):
    def inbox(self):
        a, b = socket.socketpair(type=socket.SOCK_DGRAM)
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        tap = TapInbox(b)
        self.assertEqual(tap.native_reader is not None, bool(os.environ.get("STRATADRIVE_M13_TAP_LIBRARY")))
        return a, tap

    def ready(self, inbox):
        self.assertTrue(select.select([inbox], [], [], 2)[0])

    def test_no_lookahead_or_retimestamp(self):
        tx, tap = self.inbox()
        with closing(tap):
            frames = OrderedDict()
            before = time.monotonic_ns()
            tx.send(FRAME.pack(1, 7, 7, 41, 90, 120, b"r"*36))
            self.ready(tap)
            slot = time.monotonic_ns()
            tx.send(LEARNED_RELEASE.pack(2, 7, slot, 0, 0, 0, 0, 0, 0., 0., 0., 0., 1, 4302, slot+40))
            tx.send(FRAME.pack(1, 7, 7, 41, 91, 130, b"r"*36))
            release = None
            while release is None:
                self.ready(tap)
                _, release = read_tap(tap, frames, None, batch=False, through_release=True)
            self.assertEqual(list(frames), [90])
            self.assertEqual(release[2], slot)
            self.assertTrue(before <= frames[90][5] <= slot <= tap.release_times[0])
            self.ready(tap)
            read_tap(tap, frames, None, batch=False, through_release=True)
            self.assertEqual(list(frames), [90, 91])
            self.assertGreaterEqual(frames[91][5], tap.release_times[0])
            self.assertGreater(frames[91][5], slot)
            self.assertEqual([f[0] for f in frames.values()], [120, 130])

    def test_fifo_and_size_limits(self):
        tx, tap = self.inbox()
        with closing(tap):
            for size in (8, 128):
                message = bytes(range(size))
                tx.send(message)
                self.ready(tap)
                self.assertEqual(tap.receive()[0], message)
        for size in (0, 7, 129, 4096):
            tx, tap = self.inbox()
            tx.send(bytes(size))
            self.ready(tap)
            with self.assertRaises(RuntimeError):
                tap.receive()
            with self.assertRaises(RuntimeError):
                tap.close()

    def test_shutdown_while_idle(self):
        _, tap = self.inbox()
        tap.close()
        self.assertFalse(tap.thread.is_alive())

    def test_no_unpinned_library_search(self):
        with patch.dict(os.environ, STRATADRIVE_M13_TAP_LIBRARY="lib.so"):
            with self.assertRaises(ValueError):
                self.inbox()


if __name__ == "__main__":
    unittest.main()
