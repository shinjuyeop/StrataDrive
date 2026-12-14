import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import host_boost_trial as trial


class HostBoostTrialTest(unittest.TestCase):
    def test_bound_to_full_capture_and_owner_exit(self):
        entries = [dict(event="OWNER", wall_ns=1),
                   dict(event="APPLIED", maximum_percent=70, original=dict(max_perf_pct="100"), wall_ns=2),
                   dict(event="RESTORED", maximum_percent=100, wall_ns=6, reason="OWNER_EXIT")]
        with TemporaryDirectory() as folder:
            log = Path(folder) / "power.jsonl"
            def save(rows):
                log.write_text("".join(json.dumps(row) + "\n" for row in rows))
            save(entries)
            trial.check_capture(log, 3, 5)
            for start, end in [(1, 5), (3, 7), (4, 3)]:
                with self.assertRaises(ValueError):
                    trial.check_capture(log, start, end)
            for bad in (entries[:-1], entries[:2] + [dict(entries[-1], reason="TIME_LIMIT")],
                        entries[:2] + [dict(entries[-1], maximum_percent=70)]):
                save(bad)
                with self.assertRaises(ValueError):
                    trial.check_capture(log, 3, 5)

    def test_command_status_preserved_and_stage_never_reused(self):
        with TemporaryDirectory() as folder, patch.object(trial, "boost_limit") as lease, \
                patch.object(trial, "check_capture"), patch.object(trial.subprocess, "Popen") as popen:
            root = Path(folder)
            with self.assertRaises(ValueError):
                trial.run(root, root / "log", ["trial"])
            lease.assert_not_called()
            stage = root / "new"
            def complete(*args):
                stage.mkdir()
                (stage / "exits.json").write_text("{}")
                process.poll.return_value = None
                return process
            process = popen.return_value
            process.wait.return_value = 7
            popen.side_effect = complete
            self.assertEqual(trial.run(stage, root / "log", ["trial"]), 7)
            lease.return_value.__exit__.assert_called_once()

    def test_failed_activation_cannot_launch_command(self):
        with TemporaryDirectory() as folder, patch.object(trial, "boost_limit", side_effect=RuntimeError), \
                patch.object(trial.subprocess, "Popen") as popen:
            root = Path(folder)
            with self.assertRaises(RuntimeError):
                trial.run(root / "new", root / "log", ["trial"])
            popen.assert_not_called()
