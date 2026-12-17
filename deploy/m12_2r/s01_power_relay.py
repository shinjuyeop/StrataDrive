"""Forward a private terminal-power datagram tap to a separate observer process.

Only the evidence receiver sees the replies. No descriptor for a command or
a Plant connection is inherited by the observer.
"""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import threading
import time


def relay(address, log, command, timeout):
    if not command or not 1 <= timeout <= 600:
        raise ValueError("observer command or timeout")
    expires = time.monotonic() + timeout
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as tap, log.open("xb") as stream:
        tap.bind(str(address))
        try:
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
                def terminate():
                    child.kill()

                limit = threading.Timer(timeout, terminate)
                limit.daemon = True
                limit.start()
                try:
                    receipt = hashlib.sha256()
                    sequence = 0
                    while True:
                        if time.monotonic() >= expires or child.poll() is not None:
                            raise RuntimeError("observer unavailable")
                        tap.settimeout(.5)
                        try:
                            data = tap.recv(513)
                        except socket.timeout:
                            continue
                        read = time.monotonic_ns()
                        sequence += 1
                        if len(data) > 512 or data.count(b"\n") != 1 or not data.endswith(b"\n"):
                            raise ValueError("datagram boundary")
                        receipt.update(data)
                        child.stdin.write(data)
                        child.stdin.flush()
                        line = child.stdout.readline(512)
                        echo = time.monotonic_ns()
                        if not line:
                            raise RuntimeError("power stream closed before acknowledgement")
                        row = json.loads(line)
                        if (row["digest"] != receipt.hexdigest() or row["sequence"] != sequence or
                                row["checked"] < row["received"]):
                            raise ValueError("observer echo")
                        stream.write(json.dumps(dict(data=data.decode("ascii"), read=read, echo=echo,
                                                     **row), separators=(",", ":")).encode() + b"\n")
                        if data.endswith(b",F\n"):
                            child.stdin.close()
                            if child.wait(timeout=5) != 0:
                                raise RuntimeError("observer exit")
                            break
                finally:
                    limit.cancel()
                    if child.poll() is None:
                        child.kill()
        finally:
            address.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("socket", type=Path)
    parser.add_argument("log", type=Path)
    parser.add_argument("timeout", type=int)
    parser.add_argument("observer", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    relay(args.socket, args.log, args.observer, args.timeout)
