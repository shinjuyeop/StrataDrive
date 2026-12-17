"""Native monitor snapshot formats and private watch-channel discovery."""
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest

import capture_owner_schedule as schedule

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests/integration/someip'))
try:
    import front_run
finally:
    sys.path.pop(0)


class WatchSnapshotTest(unittest.TestCase):
    header = struct.pack('<QQQQIIQQ', 17, 19, 23, 29, 31, 37, 41, 43)
    shared = header + bytes(160000)
    bounded = shared + struct.pack('<4Q', 47, 53, 59, 61)

    def test_classic_header_stays_unchanged(self):
        self.assertEqual(front_run.decode_watch_channel(self.shared), dict(
            generation=17, enable=19, stop=23, quiesced=29, epoch=31,
            fault_epoch=37, fault_ns=41, fault_deadline=43))

    def test_bounded_keeps_the_original_fault_and_both_progress_records(self):
        self.assertEqual(front_run.decode_watch_channel(self.bounded), dict(
            front_run.decode_watch_channel(self.shared),
            owner_completed_ns=47, owner_gap_deadline_ns=53,
            monitor_completed_ns=59, monitor_gap_deadline_ns=61))

    def test_unknown_lengths_do_not_supply_evidence(self):
        for buf in (b'', self.header, self.shared[:-1], self.shared+b'\x00',
                    self.bounded[:-1], self.bounded+b'\x00'):
            with self.subTest(length=len(buf)):
                self.assertIsNone(front_run.decode_watch_channel(buf))

    def test_scheduler_can_find_both_private_layouts(self):
        with tempfile.TemporaryDirectory() as root:
            run = Path(root).resolve()
            (run/'sil-io').mkdir()
            (run/'front-1.signals.runtime.json').write_text(json.dumps({'tid': os.getpid()}))
            (run/'rear-1-power.pid.json').write_text(json.dumps({'pid': os.getpid()}))
            (run/'sil-io/watch-front.bin').write_bytes(self.shared)
            leaf = run/'sil-io/rear-1-power.watch'
            leaf.write_bytes(self.bounded)
            owners = schedule.wait_for_owners(run, time.monotonic()+1)
            self.assertEqual(set(owners), {'front', 'power'})
            for pid, path in owners.values():
                self.assertEqual(pid, os.getpid())
                with path.open('rb') as f:
                    self.assertEqual(schedule.read_header(f)['deadline'], 43)
            leaf.write_bytes(self.bounded[:-1])
            with self.assertRaises(TimeoutError):
                schedule.wait_for_owners(run, time.monotonic()+.01)


if __name__ == '__main__':
    unittest.main()
