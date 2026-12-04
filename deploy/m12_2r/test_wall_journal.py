"""Kill a real WAL producer at three observable boundaries and check its durable prefix."""
import argparse
from pathlib import Path
import json
import sqlite3
import struct
import subprocess
import time


def verify(binary, directory):
    directory.mkdir(mode=0o700, exist_ok=False)
    rows = []
    for mode, receipts, settled, drained in (("header", 0, 0, 0), ("receipt", 1, 0, 0),
                                            ("settled", 1, 1, 0), ("duplicate", 1, 1, 0),
                                            ("locked-writer", 0, 0, 0), ("clean", 1, 1, 1)):
        path = directory / (mode + ".sqlite")
        with subprocess.Popen([binary, mode, path], stdout=subprocess.PIPE) as producer:
            try:
                if mode in ("header", "receipt", "settled"):
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and producer.poll() is None:
                        try:
                            with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as check:
                                if (check.execute("SELECT count(*) FROM receipt").fetchone()[0] == receipts and
                                    check.execute("SELECT count(*) FROM settlement").fetchone()[0] == settled):
                                    break
                        except sqlite3.OperationalError:
                            pass
                        time.sleep(.005)
                    else:
                        raise ValueError("commit observation timeout: " + mode)
                    producer.kill()
                    producer.wait(timeout=3)
                elif producer.wait(timeout=5):
                    raise ValueError("producer rejected fixture: " + mode)
            finally:
                if producer.poll() is None:
                    producer.kill()
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            counts = tuple(db.execute("SELECT (SELECT count(*) FROM receipt),"
                                      "(SELECT count(*) FROM settlement),drained FROM session").fetchone())
            if (counts != (receipts, settled, drained) or db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                    or list(db.execute("PRAGMA foreign_key_check"))):
                raise ValueError("unexpected recovered prefix: " + mode)
            if receipts:
                proof = db.execute("SELECT ticket,coils,means FROM receipt WHERE frame=1").fetchone()
                if proof[:2] != (1, 3) or struct.unpack("=320d", proof[2])[-1] != 1.25:
                    raise ValueError("wrong recovered work")
        rows.append(dict(case=mode, receipts=receipts, settlements=settled, drained=bool(drained)))
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("binary", type=Path)
    p.add_argument("new_directory", type=Path)
    a = p.parse_args()
    print(json.dumps(verify(a.binary.resolve(), a.new_directory.resolve()), indent=2))
