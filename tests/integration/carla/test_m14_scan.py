"""A shorter, empty or different scan must not qualify as faster."""
import json
from pathlib import Path
import tempfile
import unittest

from audit_m14_scan import summarize


class ScanTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = [Path(temp.name)/f'{i}.jsonl' for i in range(4)]
        rows = [dict(accepted=False), dict(accepted=True, frame=11,
                corridor=dict(first_obstacle_m=110., total_cells=1062))]
        for i, path in enumerate(self.paths):
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            n = 1000000*(i+1)
            path.with_suffix('.timing').write_text(f'{n}\n{n}\n')

    def test_group_by_run_order(self):
        report = summarize(self.paths, [1, 11], 120)
        self.assertEqual(report['ingest_ms']['A']['maximum'], 4.)
        self.assertEqual(report['ingest_ms']['B']['maximum'], 3.)
        self.assertEqual(report['ingest_ms']['B']['n'], 4)
        self.assertEqual(report['obstacles'], 1)

    def test_mismatch(self):
        for frames, distance in [([1], 120), ([1, 11], 80), ([1, 10], 120), ([11, 11], 120)]:
            with self.assertRaises(ValueError):
                summarize(self.paths, frames, distance)
        self.paths[-1].write_text('{}\n')
        with self.assertRaises(ValueError):
            summarize(self.paths, [1, 11], 120)

    def test_times(self):
        for invalid in ('1\n', 'nan\n1\n', '1\n-1\n', '1\n0\n'):
            self.paths[-1].with_suffix('.timing').write_text(invalid)
            with self.assertRaises(ValueError):
                summarize(self.paths, [1, 11], 120)
