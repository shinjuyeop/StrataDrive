"""Counterexamples for the read-only stream. No Plant access required."""
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from s01_power_witness import receive

MS = 1_000_000
ROOT = Path(__file__).resolve().parent


def samples():
    run = "F65BF870-6DA7-4A6C-8B54-3495C3E41654"
    for i, phase in enumerate([8, 8, 9, 10, 1], 1):
        t = (100 + 10 * i) * MS
        values = [i + 10, t - MS, t - 2 * MS]
        power = [1.0, 29 if phase == 1 else 378, int(phase in (8, 9))]
        yield [run, 1, 2, 3, 4, 2*i-1, 0, *values, 0, 0, *power, 0, t, "M"]
        yield [run, 1, 2, 3, 4, 2*i, t, *values, phase, 0, *power, 0, t+MS, "D"]
    yield [run, 1, 2, 3, 4, 11, 0, 15, 0, 0, -1, -1, -1, -1, -1, 15, t+MS, "F"]


def encode(row):
    return (",".join(map(str, row)) + "\n").encode("ascii")


class PowerWitnessTest(unittest.TestCase):
    def setUp(self):
        self.rows = list(samples())

    def test_read_only_completion(self):
        replies = io.StringIO()
        result = receive(map(encode, self.rows), replies)
        self.assertEqual(result["durable"], 15)
        self.assertFalse(result["original_end_ack"])
        self.assertEqual(json.loads(replies.getvalue().splitlines()[-1])["digest"], result["sha256"])

    def test_corrupt_stream(self):
        for i, key, value in [
            (1, 0, "no-run"), (1, 1, 2), (1, 2, 9), (1, 3, 2), (1, 4, 5),
            (1, 5, 1), (3, 6, 119 * MS), (2, 7, 11), (2, 8, 122 * MS),
            (2, 8, 109 * MS), (2, 9, 10 * MS), (3, 10, 10), (3, 11, 1),
            (1, 12, 6), (3, 12, -6), (4, 12, "nan"), (6, 14, 2),
            (8, 13, 30.01), (8, 13, "inf"), (8, 14, 1), (10, 7, 16),
            (10, 15, 14), (8, 15, 15), (4, 16, 1), (2, 17, "D"), (8, 17, "F"),
        ]:
            with self.subTest(row=i, key=key, value=value), self.assertRaises(ValueError):
                rows = list(samples())
                rows[i][key] = value
                receive(map(encode, rows), io.StringIO())

    def test_missing_duplicate_and_trailing(self):
        for rows in [[], self.rows[:-1], self.rows[1:], self.rows[:1] + self.rows[2:],
                     self.rows[:1] + self.rows, self.rows + self.rows[-1:]]:
            with self.subTest(n=len(rows)), self.assertRaises(ValueError):
                receive(map(encode, rows), io.StringIO())

    def test_sensors_independent_of_held_decision(self):
        # Two decisions read sensor 11, then measurements 12 and 13 arrive
        # before the next decision. Dwell is based on source time.
        rows = self.rows
        rows[2], rows[3] = rows[1].copy(), rows[2]
        rows[2][5], rows[2][6], rows[2][16] = 3, 120*MS, 120*MS
        rows[3][5], rows[3][8], rows[3][16] = 4, 121*MS, 122*MS
        self.assertEqual(receive(map(encode, rows), io.StringIO())["held_decisions"], 1)
        for idx, key, value in [(2, 12, 2.), (2, 10, 9), (3, 12, 7.), (3, 7, 11)]:
            bad = [r.copy() for r in rows]
            bad[idx][key] = value
            with self.subTest(idx=idx, field=key), self.assertRaises(ValueError):
                receive(map(encode, bad), io.StringIO())

    def test_missing_sensor_without_sequence_gap(self):
        rows = self.rows[:2] + self.rows[3:]
        for i, row in enumerate(rows, 1):
            row[5] = i
        with self.assertRaises(ValueError):
            receive(map(encode, rows), io.StringIO())

    def test_lower_current_and_feedback_are_required(self):
        for idx, key, value in [(0, 12, 5.1), (2, 12, -6), (6, 14, 1), (8, 13, 30.1)]:
            rows = list(samples())
            rows[idx][key] = rows[idx+1][key] = value
            with self.subTest(idx=idx, field=key), self.assertRaises(ValueError):
                receive(map(encode, rows), io.StringIO())

    def test_empty_early_decisions_only(self):
        first = self.rows[1].copy()
        first[5:10] = [1, 100*MS, 0, 0, 0]
        first[12:15] = [-1, -1, -1]
        first[16] = 101*MS
        for i, row in enumerate(self.rows, 2):
            row[5] = i
        rows = [first] + self.rows
        self.assertEqual(receive(map(encode, rows), io.StringIO())["measurements"], 5)
        rows[2][7:10], rows[2][12:15] = first[7:10], first[12:15]
        with self.assertRaises(ValueError):
            receive(map(encode, rows), io.StringIO())

    def test_datagram_to_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            address, log, summary = (Path(tmp) / name for name in ("socket", "echo", "result"))
            cmd = [sys.executable, ROOT / "s01_power_relay.py", address, log, "5",
                   sys.executable, ROOT / "s01_power_witness.py", summary]
            with subprocess.Popen(cmd) as child, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as tap:
                deadline = time.monotonic() + 3
                while not address.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                for row in self.rows:
                    tap.sendto(encode(row), str(address))
                self.assertEqual(child.wait(timeout=6), 0)
            self.assertEqual(len(log.read_text().splitlines()), 11)
            self.assertEqual(json.loads(summary.read_bytes())["frame"], 15)
            self.assertFalse(address.exists())


if __name__ == "__main__":
    unittest.main()
