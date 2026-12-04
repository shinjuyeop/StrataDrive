"""Paired 2K transport timing, with byte-exact ARM64 restoration and optional perception."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes as c
import gzip
import hashlib
import json
from pathlib import Path
import socket
import struct
import time

BYTES = 2560 * 1536 * 4
HEADER = struct.Struct("!IQQQII32s32s")
MAX_WIRE = BYTES + 100_000


def now():
    return time.monotonic_ns()


class Codec:
    def __init__(self, library):
        self.lib = c.CDLL(str(library.resolve()))
        self.lib.strata_zstd_create.restype = c.c_void_p
        self.lib.strata_zstd_destroy.argtypes = [c.c_void_p]
        self.lib.strata_zstd_bound.restype = c.c_size_t
        self.lib.strata_zstd_compress.argtypes = [
            c.c_void_p, c.c_int, c.c_int, c.c_void_p, c.c_size_t, c.c_void_p, c.c_size_t,
        ]
        self.lib.strata_zstd_compress.restype = c.c_size_t
        self.lib.strata_zstd_decompress.argtypes = [
            c.c_void_p, c.c_int, c.c_void_p, c.c_size_t, c.c_void_p, c.c_size_t,
        ]
        self.context = self.lib.strata_zstd_create()
        if not self.context:
            raise RuntimeError("codec context allocation")
        self.output = c.create_string_buffer(BYTES)
        self.packed = c.create_string_buffer(self.lib.strata_zstd_bound())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.lib.strata_zstd_destroy(self.context)

    def compress(self, mode, data):
        used = self.lib.strata_zstd_compress(self.context, mode, 1, data, len(data),
                                             self.packed, len(self.packed))
        if not used:
            raise ValueError("compression failed")
        return self.packed[:used]

    def decompress(self, mode, source, length, sha):
        a = now()
        code = self.lib.strata_zstd_decompress(self.context, mode, source, length, self.output, BYTES)
        b = now()
        data = memoryview(self.output)
        if code or hashlib.sha256(data).digest() != sha:
            raise ValueError("lossless restoration failed")
        return b - a


def archive(trials, count):
    for path in trials:
        with (path / "metric-pairs.jsonl").open() as stream:
            valid = [row for line in stream if "rgb" in (row := json.loads(line)) and "depth" in row]
        if len(valid) < count:
            raise ValueError(f"not enough archived pairs: {path}")
        for i in range(count):
            row = valid[i * (len(valid)-1) // (count-1)] if count > 1 else valid[len(valid)//2]
            pair = []
            for kind in ("rgb", "depth"):
                entry = row[kind]
                path_to_raw = path / entry["path"]
                raw = gzip.decompress(path_to_raw.read_bytes())
                sha = bytes.fromhex(entry["sha256"])
                if len(raw) != BYTES or hashlib.sha256(raw).digest() != sha:
                    raise ValueError(f"bad archived {kind}: {path_to_raw}")
                pair.append((raw, sha))
            yield path.parent.name, row["rgb"]["frame"], row["rgb"]["source_ns"], pair


def send(args):
    if args.frames <= 0:
        raise ValueError("at least one archived pair per trial is required")
    rows = []
    with Codec(args.library) as codec, socket.create_connection(
            (args.target, args.port), source_address=(args.bind, 0), timeout=15) as conn, conn.makefile("rb") as reply:
        for seq, (trial, frame, source_ns, pair) in enumerate(archive(args.trials, args.frames), 1):
            start = now()
            rgb = codec.compress(args.mode, pair[0][0])
            rgb_done = now()
            depth = codec.compress(min(args.mode, 1), pair[1][0])
            ready = now()
            conn.sendall(HEADER.pack(args.mode, seq, frame, source_ns, len(rgb), len(depth), pair[0][1], pair[1][1]))
            conn.sendall(rgb)
            conn.sendall(depth)
            sent = now()
            msg = json.loads(reply.readline())
            ack = now()
            if (msg["seq"], msg["frame"], msg["source_ns"]) != (seq, frame, source_ns):
                raise ValueError("ack identity")
            rows.append(dict(trial=trial, mode=args.mode, rgb_bytes=len(rgb),
                             depth_bytes=len(depth), compress_ns=[rgb_done-start, ready-rgb_done],
                             send_ns=sent-ready, send_to_verified_ack_ns=ack-ready,
                             start_to_ack_ns=ack-start, **msg))
        conn.shutdown(socket.SHUT_WR)
    args.output.write_text(json.dumps(rows, indent=2) + "\n")


def receive(args):
    if args.model and (args.manifest is None or args.resize is None):
        raise ValueError("paired inference requires the manifest and pinned resize library")
    detector = prepare = None
    with ExitStack() as stack:
        rgb = stack.enter_context(Codec(args.library))
        depth = stack.enter_context(Codec(args.library))
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=2))
        if args.model:
            from m12_1b_perception import infer
            from physical_ai.perception.async_native_2k_v1 import BgraPacket, PinnedNativeBackend
            from physical_ai.perception.contract import FrameIdentity, sha256_file
            from physical_ai.perception.nx_dfine import ResizeFeed, TensorRtDfine

            prepare = ResizeFeed("cuda", args.resize, sha256_file(args.resize))
            stack.callback(prepare.close)
            if args.engine:
                detector = stack.enter_context(TensorRtDfine(args.engine, sha256_file(args.engine)))
            else:
                detector = PinnedNativeBackend(args.model, args.manifest, ort_version="1.32.0").detector
        rgb_wire = bytearray(MAX_WIRE)
        depth_wire = bytearray(MAX_WIRE)
        rgb_ptr = (c.c_ubyte * MAX_WIRE).from_buffer(rgb_wire)
        depth_ptr = (c.c_ubyte * MAX_WIRE).from_buffer(depth_wire)
        server = stack.enter_context(socket.create_server((args.bind, args.port), backlog=1))
        server.settimeout(10)
        print("ready", flush=True)
        conn, peer = server.accept()
        with conn, conn.makefile("rb") as stream:
            if peer[0] != args.target:
                raise ValueError("unexpected test peer")
            conn.settimeout(15)
            expected = 1
            while header := stream.read(HEADER.size):
                mode, seq, frame, source_ns, rgb_size, depth_size, rgb_sha, depth_sha = HEADER.unpack(header)
                if not (seq == expected and mode in (0, 1, 2) and
                        0 < rgb_size <= MAX_WIRE and 0 < depth_size <= MAX_WIRE):
                    raise ValueError("invalid transport frame")
                expected += 1
                start = now()
                if stream.readinto(memoryview(rgb_wire)[:rgb_size]) != rgb_size:
                    raise EOFError("partial RGB")
                rgb_received = now()
                first = pool.submit(rgb.decompress, mode, rgb_ptr, rgb_size, rgb_sha)
                if stream.readinto(memoryview(depth_wire)[:depth_size]) != depth_size:
                    raise EOFError("partial Depth")
                depth_received = now()
                second = pool.submit(depth.decompress, min(mode, 1), depth_ptr, depth_size, depth_sha)
                codec_ns = [first.result(), second.result()]
                ready = now()
                result = dict(seq=seq, frame=frame, source_ns=source_ns, rx_ns=[rgb_received-start, depth_received-rgb_received],
                              restore_ns=codec_ns, rx_to_pair_ns=ready-start)
                if detector is not None:
                    packet = BgraPacket(FrameIdentity(42, 1, frame, source_ns), bytes(rgb.output), ready)
                    result["inference_stages_ns"] = infer(prepare, detector, packet)
                conn.sendall((json.dumps(result)+"\n").encode())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(required=True)
    for name, action in (("send", send), ("receive", receive)):
        p = modes.add_parser(name)
        p.add_argument("library", type=Path)
        p.add_argument("bind")
        p.add_argument("target")
        p.add_argument("port", type=int)
        if name == "send":
            p.add_argument("output", type=Path)
            p.add_argument("trials", nargs="+", type=Path)
            p.add_argument("--mode", type=int, choices=(0, 1, 2), default=1)
            p.add_argument("--frames", type=int, default=3)
        else:
            for item in ("model", "manifest", "engine", "resize"):
                p.add_argument(f"--{item}", type=Path)
        p.set_defaults(action=action)
    args = cli.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
