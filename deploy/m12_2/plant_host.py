"""Own the sole actuator/electrical model on the CARLA machine."""
import argparse
import os
from pathlib import Path
import signal
import socket
import subprocess

from wire import ENDURANCE_TICKS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int)
    parser.add_argument("native", type=Path)
    args = parser.parse_args()

    def stop(_signal, _frame):
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, stop)
    with socket.create_server(("127.0.0.1", args.port), backlog=1) as listener:
        listener.settimeout(int(os.environ.get("STRATADRIVE_M12_STARTUP_SECONDS", "600")) + 60)
        print("ready", flush=True)
        connection, _ = listener.accept()
        with connection:
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            process = subprocess.Popen([str(args.native), str(connection.fileno())],
                                       pass_fds=(connection.fileno(),))
            connection.close()
            try:
                ticks = int(os.environ.get("STRATADRIVE_M12_ENDURANCE_TICKS", "0"))
                if ticks and ticks not in ENDURANCE_TICKS.values():
                    raise ValueError("unknown endurance Plant horizon")
                limit = ticks * 3 // 5 if ticks else 1600
                return process.wait(timeout=limit)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)


if __name__ == "__main__":
    raise SystemExit(main())
