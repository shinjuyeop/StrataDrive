"""Issue incremental Linux writeback for completed pages of the live SIL recordings.

The producers retain exclusive append access, all original durability barriers,
and error handling. This helper never reads a control input or advances an index.
"""
import argparse
import csv
import ctypes
import os
from pathlib import Path
import stat
import time

PAGE = os.sysconf("SC_PAGE_SIZE")
SYNC_FILE_RANGE_WRITE = 2  # Submit only. The owner still performs the final fdatasync.
_sync = ctypes.CDLL(None, use_errno=True).sync_file_range
_sync.argtypes = [ctypes.c_int, ctypes.c_int64, ctypes.c_int64, ctypes.c_uint]
_sync.restype = ctypes.c_int


class Recording:
    def __init__(self, path):
        self.path = path
        self.identity = None
        self.offset = 0

    def submit(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            if self.identity is not None:
                raise
            return 0  # Only the owner may create a recording.
        try:
            info = os.fstat(fd)
            identity = info.st_dev, info.st_ino
            if not stat.S_ISREG(info.st_mode) or self.identity not in (None, identity):
                raise ValueError(f"unexpected recording identity: {self.path}")
            self.identity = identity
            end = info.st_size - info.st_size % PAGE
            if end < self.offset:
                raise ValueError(f"recording truncated: {self.path}")
            length = end - self.offset
            # Zero length means through EOF, including the page being appended.
            if not length:
                return 0
            if _sync(fd, self.offset, length, SYNC_FILE_RANGE_WRITE):
                err = ctypes.get_errno()
                raise OSError(err, os.strerror(err), self.path)
            self.offset = end
            return length
        finally:
            os.close(fd)


def pace(folder, wire, owner):
    spool = folder / "engine-spool"
    targets = [Recording(spool / name) for name in ("solver", "receipt", "ingress", "settlement")]
    if wire is not None:
        targets.append(Recording(wire / "native-wire.bin"))
    with (folder / "writeback.csv").open("x", newline="", buffering=1) as stream:
        writer = csv.writer(stream)
        writer.writerow(("begin_ns", "end_ns", "recording", "offset", "bytes"))
        while os.getppid() == owner and not (folder / "exits.json").exists():
            for target in targets:
                begin = time.monotonic_ns()
                size = target.submit()
                if size:
                    writer.writerow((begin, time.monotonic_ns(), target.path.name, target.offset, size))
            time.sleep(.25)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("owner", type=int)
    parser.add_argument("--wire", type=Path)
    args = parser.parse_args()
    pace(args.folder, args.wire, args.owner)
