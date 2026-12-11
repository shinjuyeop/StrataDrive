"""Move append-only SIL evidence to durable Host storage over a separate SSH session."""

import argparse
import ctypes
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import time
import zlib


CHUNK = 4 * 1024 * 1024
HEADER_LIMIT = 16 * 1024
STOP_BYTES = 1536 * 1024 * 1024
SEALED_STOP_BYTES = 2560 * 1024 * 1024
TRANSFER_STALL_NS = 10_000_000_000
LIVE_SEND_BYTES_S = 4 * 1024 * 1024
VERIFIED_STORAGE_FAULT = 2
STREAMED = re.compile(
    r"carla-wire\.bin|traffic\.pcap|(?:central|front|rear|plant)-1(?:-[a-z]+)?\.sdk-api\.csv"
)
CACHED = re.compile(r"(?:central|front|rear|plant)-1(?:-[a-z]+)?\.(?:events|transport|(?:native\.)?watch)\.csv")
AFTER_CLOSE = re.compile(r"(?:watch-(?:central|front|rear|plant)\.bin|(?:front|rear)-1-[a-z]+\.watch)-\d+\.(?:owner|monitor)")
WATCH_INPUT = re.compile(r"(?:central|front|rear|plant)-1(?:-[a-z]+)?(?:\.native)?\.watch-\d+\.(?:owner|monitor)")
POST_RUN = re.compile(r"carla-sensors\.csv|(?:central|front|rear|plant)-1(?:-[a-z]+)?\.(?:leaf-events|carla-input)\.csv")
FUNCTIONAL = re.compile(r"(?:control|vision|telemetry)\.jsonl|(?:central|front|rear)\.someip\.csv|socketcan\.csv")


def append_only(name, closed, cache=False, host_audit=False, functional=False):
    if functional:
        return FUNCTIONAL.fullmatch(name)
    watchdog = name.removesuffix(".idx") if host_audit or closed else name
    return (STREAMED.fullmatch(name) or (cache or closed or host_audit) and CACHED.fullmatch(name)
            or (closed or host_audit) and (AFTER_CLOSE.fullmatch(watchdog) or WATCH_INPUT.fullmatch(watchdog))
            or (closed or host_audit) and POST_RUN.fullmatch(name))


def cache_path(path):
    return path.parent / ".evidence-cache" / path.name


class CachedEvidence(io.RawIOBase):
    """Read the compressed prefix and live tail in original byte order."""

    def __init__(self, path):
        self.lock = cache_path(path).with_suffix(".lock").open("a+b")
        fcntl.flock(self.lock, fcntl.LOCK_SH)
        self.file = path.open("rb")
        self.folder = cache_path(path)
        self.offset = 0
        self.pending = memoryview(b"")

    def readable(self):
        return True

    def readinto(self, target):
        if not self.pending:
            if self.file.tell() != self.offset:
                self.file.seek(self.offset)
            prefix = self.folder / str(self.offset)
            if prefix.is_file():
                self.pending = memoryview(zlib.decompress(prefix.read_bytes()))
                if len(self.pending) != CHUNK:
                    raise ValueError("invalid local evidence cache block")
            else:
                count = self.file.readinto(memoryview(target)[:CHUNK - self.offset % CHUNK])
                self.offset += count
                return count
        size = min(len(target), len(self.pending))
        target[:size] = self.pending[:size]
        self.pending = self.pending[size:]
        self.offset += size
        return size

    def close(self):
        self.file.close()
        self.lock.close()
        super().close()


def open_evidence(path):
    path = Path(path)
    if CACHED.fullmatch(path.name) and (path.parent / ".evidence-local-audit-cache").exists():
        return io.TextIOWrapper(io.BufferedReader(CachedEvidence(path)))
    return path.open()


def store_cache(path, offset, packed):
    folder = cache_path(path)
    folder.mkdir(mode=0o700, exist_ok=True)
    with (folder / str(offset)).open("xb") as stream:
        stream.write(packed)


def write_header(stream, value):
    stream.write(json.dumps(value, separators=(",", ":")).encode() + b"\n")
    stream.flush()


def read_header(stream):
    data = stream.readline(HEADER_LIMIT)
    if not data.endswith(b"\n"):
        raise ValueError("missing or oversized evidence header")
    return json.loads(data)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def send_payload(stream, data, *, live):
    if not live:
        stream.write(data)
        stream.flush()
        return
    due = time.monotonic()
    block_size = 64 * 1024
    for start in range(0, len(data), block_size):
        block = data[start:start + block_size]
        stream.write(block)
        stream.flush()
        due += len(block) / LIVE_SEND_BYTES_S
        delay = due - time.monotonic()
        if delay > 0:
            time.sleep(delay)


def request_stop(folder, reason):
    marker = folder / "evidence-storage-failed"
    try:
        with marker.open("x") as failure:
            failure.write(reason + "\n")
    except FileExistsError:
        pass
    (folder / "stop-plant").touch()


def local_used(folder):
    volume = os.statvfs(folder)
    return (volume.f_blocks - volume.f_bfree) * volume.f_frsize


def plant_ended(folder):
    # The Plant writes this marker only after it has flushed the validated EndAck.
    return (folder / "carla-plant-ended").exists()


def guard(folder):
    """Run independently of the transfer, including when the channel is blocked."""
    last_sample = 0
    last_progress = None
    last_update = time.monotonic_ns()
    heartbeat = folder / ".evidence-heartbeat"
    with (folder / "evidence-volume.csv").open("x", buffering=1) as samples:
        samples.write("nx_monotonic_ns,allocated_bytes\n")
        while not (folder / ".evidence-closed").exists():
            now, used = time.monotonic_ns(), local_used(folder)
            limit = SEALED_STOP_BYTES if plant_ended(folder) else STOP_BYTES
            if now - last_sample >= 1_000_000_000 or used >= limit:
                samples.write(f"{now},{used}\n")
                last_sample = now
            if used >= limit:
                request_stop(folder, "NX evidence volume crossed its stop limit")
                return 1
            if heartbeat.exists():
                progress = heartbeat.stat().st_mtime_ns
                if progress != last_progress:
                    last_progress, last_update = progress, now
            if now - last_update >= TRANSFER_STALL_NS:
                request_stop(folder, "NX evidence transfer stopped making progress")
                return 1
            time.sleep(.20)
    return 0


def punch(file, offset, size):
    libc = ctypes.CDLL(None, use_errno=True)
    fallocate = libc.fallocate
    fallocate.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_int64, ctypes.c_int64)
    # KEEP_SIZE | PUNCH_HOLE. The writer keeps its current file offset.
    if fallocate(file.fileno(), 3, offset, size):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def send(folder, source, sink):
    deadline = time.monotonic() + 15
    while not (folder / ".evidence-stream").exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("NX evidence volume not ready")
        time.sleep(.05)
    if not folder.is_mount():
        raise ValueError("evidence requires a dedicated NX volume")
    next_offset = {}
    identities = {}
    peak = 0
    heartbeat = folder / ".evidence-heartbeat"
    cache = (folder / ".evidence-local-audit-cache").exists()
    host_audit = (folder / ".evidence-host-audit").exists()
    functional = (folder / ".evidence-functional").exists()
    if cache and (host_audit or functional) or functional and host_audit:
        raise ValueError("incompatible evidence profiles")
    if cache:
        (folder / ".evidence-cache").mkdir(mode=0o755, exist_ok=True)
    write_header(sink, {"state": "ready"})
    try:
        while True:
            closed = (folder / ".evidence-closed").exists()
            live = not closed and not plant_ended(folder)
            peak = max(peak, local_used(folder))
            heartbeat.touch()
            for path in sorted(folder.iterdir()):
                if not append_only(path.name, closed, cache, host_audit, functional):
                    continue
                fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "r+b", buffering=0) as file:
                    metadata = os.fstat(file.fileno())
                    identity = (metadata.st_dev, metadata.st_ino)
                    if not stat.S_ISREG(metadata.st_mode) or identities.setdefault(path.name, identity) != identity:
                        raise ValueError(f"replaced evidence file: {path.name}")
                    offset = next_offset.get(path.name, 0)
                    remaining = metadata.st_size - offset
                    if remaining < 0:
                        raise ValueError(f"truncated evidence file: {path.name}")
                    while remaining >= CHUNK or (closed and remaining):
                        size = min(remaining, CHUNK)
                        raw = os.pread(file.fileno(), size, offset)
                        if len(raw) != size:
                            raise ValueError(f"short evidence read: {path.name}")
                        packed = zlib.compress(raw, level=1)
                        entry = dict(name=path.name, offset=offset, size=size,
                                     packed=len(packed), sha256=digest(raw))
                        write_header(sink, entry)
                        send_payload(sink, packed, live=live)
                        if read_header(source) != entry:
                            raise ValueError("Host evidence acknowledgement differs")
                        heartbeat.touch()
                        if size == CHUNK:
                            if cache and not closed and CACHED.fullmatch(path.name):
                                with cache_path(path).with_suffix(".lock").open("ab") as lock:
                                    try:
                                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                    except BlockingIOError:
                                        # A shutdown audit may already be reading. Keep its remaining tail.
                                        pass
                                    else:
                                        store_cache(path, offset, packed)
                                        punch(file, offset, size)
                            else:
                                punch(file, offset, size)
                        offset += size
                        remaining -= size
                        next_offset[path.name] = offset
            if closed:
                if not all((folder / name).stat().st_size == offset for name, offset in next_offset.items()):
                    raise ValueError("NX evidence changed after writer shutdown")
                write_header(sink, dict(state="closed", sizes=next_offset, peak_bytes=peak,
                                        storage_fault=(folder / "evidence-storage-failed").exists()))
                return
            time.sleep(.20)
    except (OSError, ValueError) as failure:
        request_stop(folder, str(failure))
        raise


def receive(folder, source, sink, report, *, functional=False):
    if read_header(source) != {"state": "ready"}:
        raise ValueError("incorrect evidence startup")
    folder.mkdir(mode=0o700, exist_ok=False)
    next_offset = {}
    hashes = {}
    journal_path = report / "evidence-chunks.jsonl"
    (report / "evidence-stream.ready").touch(exist_ok=False)
    with journal_path.open("x") as journal:
        sync_directory(report)
        while True:
            header = read_header(source)
            observed = time.monotonic_ns()
            if header.get("state") == "closed":
                if header["sizes"] != next_offset:
                    raise ValueError("Host and NX evidence lengths differ")
                break
            name, offset, size, packed = (header[k] for k in ("name", "offset", "size", "packed"))
            if (not append_only(name, closed=True, functional=functional) or offset != next_offset.get(name, 0)
                    or not 0 < size <= CHUNK or not 0 < packed <= CHUNK + 8192):
                raise ValueError("invalid evidence chunk identity or size")
            data = source.read(packed)
            decoder = zlib.decompressobj()
            raw = decoder.decompress(data, size + 1)
            if (len(data) != packed or len(raw) != size or not decoder.eof or decoder.unused_data
                    or digest(raw) != header["sha256"]):
                raise ValueError(f"evidence hash or compressed length differs: {name}@{offset}")
            with (folder / name).open("x+b" if offset == 0 else "r+b") as file:
                if file.seek(0, os.SEEK_END) != offset:
                    raise ValueError(f"unexpected Host evidence file length: {name}")
                file.write(raw)
                file.flush()
                os.fsync(file.fileno())
            if name not in hashes:
                hashes[name] = hashlib.sha256()
                sync_directory(folder)
            hashes[name].update(raw)
            journal_row = dict(header, host_received_header_ns=observed, host_synced_payload_ns=time.monotonic_ns())
            journal.write(json.dumps(journal_row, separators=(",", ":")) + "\n")
            journal.flush()
            os.fsync(journal.fileno())
            next_offset[name] = offset + size
            write_header(sink, header)
    for name, expected in hashes.items():
        actual = hashlib.sha256()
        with (folder / name).open("rb") as file:
            for chunk in iter(lambda: file.read(CHUNK), b""):
                actual.update(chunk)
        if actual.digest() != expected.digest():
            raise ValueError(f"durable Host evidence differs: {name}")
    (report / "evidence-excludes.txt").write_text("".join(f"/{name}\n" for name in sorted(next_offset)))
    header["sha256"] = {name: value.hexdigest() for name, value in hashes.items()}
    with (report / "evidence-storage.json").open("x") as manifest:
        json.dump(header, manifest, indent=2)
        manifest.write("\n")
        manifest.flush()
        os.fsync(manifest.fileno())
    sync_directory(report)
    return int(header["storage_fault"])


def sync_directory(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def recover(folder, prefix, journal, *, functional=False):
    """Restore acknowledged ranges into a separate copy of a closed NX volume."""
    if not (folder / ".evidence-closed").is_file():
        raise ValueError("recovery requires a copy of a closed NX volume")
    next_offset = {}
    with journal.open("rb") as entries:
        for line in entries:
            if not line.endswith(b"\n"):
                # A producer cannot acknowledge a partially written journal entry.
                break
            entry = json.loads(line)
            name, offset, size = (entry[k] for k in ("name", "offset", "size"))
            if (not append_only(name, closed=True, functional=functional)
                    or offset != next_offset.get(name, 0) or not 0 < size <= CHUNK):
                raise ValueError("invalid prior evidence journal range")
            with (prefix / name).open("rb") as source:
                source.seek(offset)
                raw = source.read(size)
            if len(raw) != size or digest(raw) != entry["sha256"]:
                raise ValueError(f"lost or corrupt prior evidence: {name}@{offset}")
            fd = os.open(folder / name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "r+b") as file:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or offset + size > info.st_size:
                    raise ValueError(f"unavailable NX recovery range: {name}@{offset}")
                file.seek(offset)
                file.write(raw)
                file.flush()
                os.fsync(fd)
            next_offset[name] = offset + size
    return next_offset


def collect(folder, report, peer, remote_script, remote_folder, *, functional=False):
    os.nice(15)
    remote = shlex.join(["sudo", "-n", "nice", "-n", "15", "python3", remote_script, "send", remote_folder])
    command = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ControlPath=none",
               "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=3",
               "-o", "Ciphers=aes128-gcm@openssh.com", "--", peer, remote]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            status = receive(folder, child.stdout, child.stdin, report, functional=functional)
        finally:
            child.stdin.close()
            child.stdout.close()
        if child.wait():
            raise OSError("NX evidence sender did not exit cleanly")
        return VERIFIED_STORAGE_FAULT if status else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("send", "receive", "collect", "guard", "recover"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--peer")
    parser.add_argument("--remote-script")
    parser.add_argument("--remote-folder")
    parser.add_argument("--prefix", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--functional", action="store_true")
    args = parser.parse_args()
    if args.mode == "guard":
        return guard(args.folder)
    if args.mode == "send":
        send(args.folder, sys.stdin.buffer, sys.stdout.buffer)
        return 0
    if args.mode == "recover":
        if args.prefix is None or args.journal is None:
            parser.error("recover requires --prefix and --journal")
        print(json.dumps(dict(recovered_ranges=recover(args.folder, args.prefix, args.journal,
                                                       functional=args.functional)), indent=2))
        return 0
    if args.report is None:
        parser.error("receive requires --report")
    if args.mode == "collect":
        if not all((args.peer, args.remote_script, args.remote_folder)):
            parser.error("collect requires --peer, --remote-script and --remote-folder")
        return collect(args.folder, args.report, args.peer, args.remote_script, args.remote_folder,
                       functional=args.functional)
    return receive(args.folder, sys.stdin.buffer, sys.stdout.buffer, args.report,
                   functional=args.functional)


if __name__ == "__main__":
    raise SystemExit(main())
