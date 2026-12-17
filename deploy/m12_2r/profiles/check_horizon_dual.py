"""Exercise the dual-channel S01 sender with two distinct local exposures."""
import hashlib
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import m12_1b_transport as wire


class IdentityCodec:
    def __init__(self, *args):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def compress(self, mode, raw):
        return raw


class CameraLink(unittest.TestCase):
    def test_token_cannot_be_truncated(self):
        with self.assertRaises(EOFError):
            wire.open_rgb(None, None, io.BytesIO(b"x"*31))

    def test_substitution_fails(self):
        with ExitStack() as stack:
            first, peer = socket.socketpair()
            stack.enter_context(first)
            stack.enter_context(peer)
            listener = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
            link = stack.enter_context(socket.create_connection(listener.getsockname()))
            link.sendall(bytes(32))
            with patch.object(os, "urandom", return_value=b"x"*32), self.assertRaises(ValueError):
                wire.accept_rgb(stack, listener, first, "127.0.0.1")

    def test_second_rgb_arrives_before_first_reply(self):
        def receive(listener):
            with ExitStack() as stack:
                channel = stack.enter_context(listener.accept()[0])
                channel.settimeout(3)
                stream = stack.enter_context(channel.makefile("rb"))
                colors = wire.accept_rgb(stack, listener, channel, "127.0.0.1")

                def read(src, kind, number):
                    stamp = (number, 2*number, 3*number)
                    size, digest = wire.exposure_header(src.read(wire.EXPOSURE.size), kind, 64, stamp)
                    raw = src.read(size)
                    self.assertEqual(hashlib.sha256(raw).digest(), digest)
                    self.assertEqual(raw, bytes([kind, number]))

                read(colors, wire.HORIZON_RGB, 1)
                for n in (1, 2):
                    read(stream, wire.HORIZON_DEPTH, n)
                    self.assertEqual(wire.read_metric_barrier(stream), n)
                    if n == 1:
                        read(colors, wire.HORIZON_RGB, 2)
                    reply = dict(seq=n, frame=n*2, source_ns=n*3)
                    for row in (reply, dict(reply, scene={}, duration_ns=1, nx_end_ns=2)):
                        channel.sendall((json.dumps(row)+"\n").encode())
                    self.assertEqual(json.loads(stream.readline()), [n, 2*n, 3*n, n == 1])
                self.assertEqual(colors.read(1), b"")

        with ExitStack() as stack:
            output = Path(stack.enter_context(TemporaryDirectory()))/"pairs.json"
            server = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
            server.settimeout(3)
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=2))
            receiver = pool.submit(receive, server)
            stack.enter_context(patch.dict(os.environ, STRATADRIVE_M14_DEPTH_CODEC="local",
                                          STRATADRIVE_M13_RGB_HALF_LIBRARY="local"))
            for name in ("Codec", "RGBHalves", "DepthRows"):
                stack.enter_context(patch.object(wire, name, IdentityCodec))
            args = SimpleNamespace(target="127.0.0.1", port=server.getsockname()[1], bind="127.0.0.1",
                                   library=None, width=960, height=576, parallel_compression=True,
                                   live_planner=True, active_metric=True, mode=2, output=output)

            def pair(n):
                raw = [bytes([kind, n]) for kind in (wire.HORIZON_RGB, wire.HORIZON_DEPTH)]
                return wire.PendingCameraPair(raw, pool, lambda *_: None)

            items = [("local", 2*n, 3*n, pair(n), None) for n in (1, 2)]
            barrier = iter((1, 2))
            wire.send_pairs(args, items, lambda msg, *_: msg["seq"] == 1,
                            metric_barrier=barrier.__next__, prefetch_stop=threading.Event())
            receiver.result()
            a, b = json.loads(output.read_text())
            self.assertLess(b["host_first_send_ns"], a["host_first_send_ns"]+a["send_to_verified_ack_ns"])
            self.assertGreater(b["host_depth_send_ns"], a["host_first_send_ns"]+a["send_to_verified_ack_ns"])


if __name__ == "__main__":
    unittest.main()
