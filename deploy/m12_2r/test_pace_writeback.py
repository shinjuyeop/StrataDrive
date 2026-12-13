import ctypes
import errno
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pace_writeback as wb


class WritebackTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "receipt"
        self.recording = wb.Recording(self.path)

    def test_owner_keeps_partial_page_and_file_contents(self):
        self.assertEqual(self.recording.submit(), 0)
        self.assertFalse(self.path.exists())
        data = b"x" * (wb.PAGE + 1)
        self.path.write_bytes(data)
        self.assertEqual(self.recording.submit(), wb.PAGE)
        self.assertEqual(self.recording.submit(), 0)
        self.assertEqual(self.path.read_bytes(), data)
        with self.path.open("ab") as stream:
            stream.write(data)
        with patch.object(wb, "_sync", return_value=0) as submit:
            self.assertEqual(self.recording.submit(), wb.PAGE)
            self.assertEqual(submit.call_args.args[1:], (wb.PAGE, wb.PAGE, wb.SYNC_FILE_RANGE_WRITE))
        self.assertEqual(self.path.read_bytes(), data * 2)

    def test_io_error_never_advances_offset(self):
        self.path.write_bytes(bytes(wb.PAGE))
        with patch.object(wb, "_sync", return_value=-1):
            ctypes.set_errno(errno.EIO)
            with self.assertRaises(OSError) as raised:
                self.recording.submit()
        self.assertEqual(raised.exception.errno, errno.EIO)
        self.assertEqual(self.recording.offset, 0)

    def test_reject_truncation_and_replacement(self):
        self.path.write_bytes(bytes(wb.PAGE))
        self.recording.submit()
        self.path.write_bytes(b"")
        with self.assertRaises(ValueError):
            self.recording.submit()
        self.path.rename(self.path.with_suffix(".old"))
        with self.assertRaises(FileNotFoundError):
            self.recording.submit()
        self.path.write_bytes(bytes(wb.PAGE))
        with self.assertRaises(ValueError):
            self.recording.submit()

    def test_reject_symlink(self):
        self.path.symlink_to(__file__)
        with self.assertRaises(OSError):
            self.recording.submit()
