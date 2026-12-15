"""Run one explicit Host experiment with the installed, bounded M10 boost lease.

The command stays unprivileged. End the cap at physical capture completion,
before the (potentially long) archive and post-trial audits.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import time

HELPER = Path("/usr/local/sbin/stratadrive-m10-boost-lease")
HELPER_SHA256 = "92238599f138698e9346e6638ccac8b495da9fd50074c3bbbb8c52fd633947ae"
CAP = Path("/sys/devices/system/cpu/intel_pstate/max_perf_pct")
DEFAULT_SECONDS = 650
MAX_SECONDS = 1800  # Upper bound enforced independently by the installed helper.


def events(path):
    raw = path.read_bytes()
    return [json.loads(line) for line in raw.splitlines(keepends=True) if line.endswith(b"\n")]


def check_capture(log, first_ns, last_ns):
    owner, applied, restored = events(log)
    if not (owner["event"] == "OWNER" and applied["event"] == "APPLIED" and
            applied["original"]["max_perf_pct"] == "100" and applied["maximum_percent"] == 70 and
            restored["event"] == "RESTORED" and restored["maximum_percent"] == 100 and
            restored["reason"] == "OWNER_EXIT" and
            owner["wall_ns"] <= applied["wall_ns"] <= first_ns <= last_ns <= restored["wall_ns"]):
        raise ValueError("lease does not cover physical capture")
    return dict(applied=applied, restored=restored, first_ns=first_ns, last_ns=last_ns)


@contextmanager
def boost_limit(log, seconds=DEFAULT_SECONDS):
    if type(seconds) is not int or not 1 <= seconds <= MAX_SECONDS:
        raise ValueError("Host lease duration must be 1..1800 seconds")
    if HELPER.is_symlink() or hashlib.sha256(HELPER.read_bytes()).hexdigest() != HELPER_SHA256:
        raise RuntimeError("unexpected Host lease helper")
    with log.open("xb") as output:
        # Only this process holds the write end. EOF also releases the lease
        # if the launcher dies before its finally block.
        anchor = subprocess.Popen(["cat"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        helper = None
        try:
            helper = subprocess.Popen(["sudo", "-n", "-k", str(HELPER), "--owner-pid",
                                       str(anchor.pid), "--seconds", str(seconds)], stdout=output)
            for _ in range(100):
                if helper.poll() is not None:
                    raise RuntimeError("lease exited before trial")
                if any(e["event"] == "APPLIED" for e in events(log)) and CAP.read_text().strip() == "70":
                    break
                time.sleep(.1)
            else:
                raise TimeoutError("Host lease activation")
            yield
        finally:
            anchor.stdin.close()
            anchor.wait(timeout=5)
            if helper is not None and (helper.wait(timeout=10) or CAP.read_text().strip() != "100"):
                raise RuntimeError("Host lease restoration")


def run(stage, log, command, *, seconds=DEFAULT_SECONDS):
    if stage.exists() or not command:
        raise ValueError("need a new trial folder and a command")
    with boost_limit(log, seconds):
        started = time.monotonic_ns()
        process = subprocess.Popen(command)
        while process.poll() is None:
            # The paired camera exporter writes the summary after joining
            # its workers. A local protective trip does not end capture.
            if (stage / "trial/shadow-transport.json").exists() or (stage / "exits.json").exists():
                break
            time.sleep(.5)
        finished = time.monotonic_ns()
    status = process.wait()
    check_capture(log, started, finished)
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=DEFAULT_SECONDS,
                        help="Host lease including setup and capture, at most 1800 seconds")
    parser.add_argument("stage", type=Path)
    parser.add_argument("log", type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    raise SystemExit(run(args.stage, args.log, args.command, seconds=args.seconds))
