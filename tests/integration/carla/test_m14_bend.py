"""Turn evaluator mutation tests. No simulated drive is inferred from synthetic samples."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from m14_bend import assess_bend
from m8_route_contract import load_route


class TurnEvidence(unittest.TestCase):
    def test_snapshot_loads_without_repository_or_parent_imports(self):
        from m7_1o_run import freeze_route_dependencies
        source = Path(__file__).parent
        definition = source/'scenarios/m14_bend40_v1.json'
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder)
            report = dict(executed_artifact_sha256={}, native_source_snapshots={})
            shutil.copy2(source/'m8_route_contract.py', snapshot)
            shutil.copy2(definition, snapshot)
            freeze_route_dependencies(load_route(definition), snapshot, report)
            approach = snapshot/'scenarios/m8_straight30_v1.json'
            self.assertEqual(report['executed_artifact_sha256'][str(approach)],
                             hashlib.sha256(approach.read_bytes()).hexdigest())
            cmd = [sys.executable, '-I', '-c', "import sys; sys.path.insert(0, '.'); "
                   "from m8_route_contract import load_route; print(len(load_route('m14_bend40_v1.json')['points']))"]
            self.assertEqual(subprocess.check_output(cmd, cwd=snapshot).strip(), b'911')
            approach.write_bytes(approach.read_bytes()+b' ')
            self.assertNotEqual(subprocess.run(cmd, cwd=snapshot, capture_output=True).returncode, 0)

    def test_requires_an_approach_real_turn_motion_and_low_speed_before_entry(self):
        route = load_route(Path(__file__).with_name('scenarios')/'m14_bend40_v1.json')
        tracking = dict(motion_origin_ns=0, requested_stop_ns=70_000_000_000)
        rows = []
        progress = 299.
        for i in range(2666):
            speed = min(11., max(2.7, 11.-.006*(i-100)))
            yaw = max(0., (progress-420.5)/104.)
            rows.append(dict(ns=43_340_000_000+i*10_000_000, progress=progress, cross=0., heading_deg=0.,
                             speed=speed, steer=0., ego_gt=[0., 0., yaw]))
            progress += speed*.01

        def check():
            return assess_bend(route, rows, tracking)['passed']

        self.assertTrue(check())
        end = dict(rows[-1], ns=tracking['requested_stop_ns'], steer=None)
        self.assertTrue(assess_bend(route, rows+[end], tracking)['passed'])
        with patch.dict(rows[-1], steer=None), self.assertRaises(ValueError):
            assess_bend(route, rows+[end], tracking)
        before = next(i for i, row in enumerate(rows) if row['progress'] >= 419.)
        for i, update in [(before, dict(speed=3.01)), (-40, dict(speed=1.)),
                          (-2, dict(cross=.31)), (-3, dict(heading_deg=-3.01)),
                          (-1, dict(ego_gt=[0., 0., 0.]))]:
            with patch.dict(rows[i], update):
                self.assertFalse(check())
        with self.assertRaises(ValueError):
            assess_bend(route, rows[:-1], tracking)
        with patch.dict(rows[-1], progress=450.), self.assertRaises(ValueError):
            check()
        with patch.dict(route['points'][861], lane=-6), self.assertRaises(ValueError):
            check()
