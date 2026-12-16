"""The matched replay must account for each planner and gate invocation."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_m14_planner_latency import checked_rows, compare

HEADER = b'release_ns,inputs,candidate,reason,plan_ns,gate_ns\n'
INPUT = b'10 15 data\n'
OUTPUT = b'{"release_ns":10,"candidate":{"sequence":1},"reason":0}\n'
ROW = b'10,15,1,0,3100,1700\n'


class PlannerTiming(unittest.TestCase):
    def test_no_gate_for_missing_candidate(self):
        output = b'{"release_ns":11,"candidate":null,"reason":4}\n'
        times = checked_rows(INPUT+b'11 15 data\n', OUTPUT+output, HEADER+ROW+b'11,15,0,4,1000,0\n')
        self.assertEqual(times.tolist(), [[3.1, 1.7, 4.8], [1., 0., 1.]])

    def test_invalid_sample(self):
        for bad in (b'', ROW+ROW, b'11,15,1,0,1,1', b'10,7,1,0,1,1', b'10,15,0,0,1,0',
                    b'10,15,1,1,1,1', b'10,15,1,0,-1,1', b'10,15,1,0,1,0',
                    b'10,15,1,0,1,1,0', b'10,15,1,0,1'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                checked_rows(INPUT, OUTPUT, HEADER+bad)

    def test_empty_repeated_or_incomplete_input(self):
        for args in ((b'', b'', HEADER), (INPUT*2, OUTPUT*2, HEADER+ROW*2),
                     (b'10 7 data', OUTPUT, HEADER+ROW.replace(b',15,', b',7,')),
                     (INPUT, OUTPUT.replace(b'{"sequence":1}', b'[]'), HEADER+ROW)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                checked_rows(*args)

    @patch('audit_m14_planner_latency.subprocess.run')
    def test_abba_and_any_result_change(self, run):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'input'
            path.write_bytes(INPUT)
            good = subprocess.CompletedProcess([], 0, OUTPUT, HEADER+ROW)
            changed = subprocess.CompletedProcess([], 0, OUTPUT.replace(b':1}', b':2}'), HEADER+ROW)
            run.return_value = good
            stats = compare(path, path, 60, path, path)
            self.assertEqual(run.call_count, 4)
            self.assertEqual(stats['after_us']['total']['n'], 2)
            self.assertEqual(stats['before_us']['total']['p95'], 4.8)
            run.side_effect = [good, good, good, changed]
            with self.assertRaisesRegex(ValueError, 'changed plan'):
                compare(path, path, 60, path, path)
