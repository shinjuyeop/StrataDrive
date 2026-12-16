"""The current native handoff is serialized with the accepted control reply."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from control import depth_channel, write_depth


class DepthHandoff(unittest.TestCase):
    def test_two_full_frames_replace_each_other_without_truncating(self):
        size = 2560*1536*4
        with TemporaryDirectory() as root:
            path = Path(root)/'depth.bgra'
            with path.open('xb', buffering=0) as stream:
                for value in (255, 0):
                    image = bytes([value])*size
                    write_depth(stream, image)
                    self.assertTrue(path.read_bytes() == image)

    def test_partial_or_oversized_frame_cannot_reach_the_native_command(self):
        stream = Mock()
        size = 2560*1536*4
        for bad in (0, size-1, size+1):
            with self.assertRaises(ValueError):
                write_depth(stream, bytes(bad))
        stream.write.assert_not_called()
        stream.write.return_value = size-1
        with self.assertRaises(OSError):
            write_depth(stream, bytes(size))

    def test_child_has_only_a_fixed_size_read_descriptor(self):
        import os
        size = 2560*1536*4
        with depth_channel(None, mapped=True) as (writer, source, inherited):
            fd, = inherited
            self.assertNotEqual(writer.fileno(), fd)
            self.assertEqual(source.stat().st_size, size)
            for length in (size-1, size+1):
                with self.assertRaises(OSError):
                    writer.truncate(length)
            with self.assertRaises(OSError):
                os.write(fd, b'x')
            for value in (255, 0):
                write_depth(writer, bytes([value])*size)
                self.assertEqual(os.pread(fd, 1, size-1), bytes([value]))
