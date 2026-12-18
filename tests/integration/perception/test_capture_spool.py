"""Exercise capture path selection without launching the simulator or a host lease."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[3] / "tools"), *sys.path]):
    import m10_quality_shadow_trial as trial


class CaptureSpoolTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        guard = patch.object(trial, "ROOT", self.root)
        guard.start()
        self.addCleanup(guard.stop)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def test_default_in_source_export_and_unconfigured_checkout(self):
        self.assertEqual(trial.capture_spool_root(None), Path("/tmp").resolve())
        self.git("init", "-q")
        self.assertEqual(trial.capture_spool_root(None), Path("/tmp").resolve())

    def test_cli_precedes_repository_setting(self):
        self.git("init", "-q")
        disk = self.root / "other disk"
        disk.mkdir()
        self.git("config", "--local", "stratadrive.captureSpoolRoot", str(disk))
        self.assertEqual(trial.capture_spool_root(None), disk.resolve())
        disk.rmdir()
        with self.assertRaises(ValueError):
            trial.capture_spool_root(None)
        self.assertEqual(trial.capture_spool_root(self.root), self.root.resolve())

    def test_invalid_or_occupied_destinations_leave_no_attempt(self):
        work = self.root / "build" / "test"
        for path in (Path("."), self.root / "missing"):
            with self.assertRaises(ValueError):
                trial.launch(work, spool_root=path)
        occupied = self.root / "stratadrive-test"
        occupied.symlink_to(self.root / "missing")
        with self.assertRaises(FileExistsError):
            trial.launch(work, spool_root=self.root)
        self.assertTrue(occupied.is_symlink())
        self.assertFalse(work.parent.exists())
