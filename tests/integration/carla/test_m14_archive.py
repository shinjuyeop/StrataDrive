"""M14 camera evidence and timing failures must be visible to the caller."""
import gzip
from pathlib import Path
import tempfile
import unittest

from m11_metric_camera import PairArchive


class ArchiveTest(unittest.TestCase):
    def test_drain_before_next_pair_and_shutdown(self):
        archive = PairArchive()
        with tempfile.TemporaryDirectory() as root:
            def pair(i):
                return [(Path(root)/f'{i}-{kind}.gz', (str(i)+kind).encode()) for kind in ('rgb', 'depth')]
            try:
                archive.submit(pair(1))
                archive.submit(pair(2))
                for path, data in pair(1):
                    with gzip.open(path) as saved:
                        self.assertEqual(saved.read(), data)
            finally:
                archive.close()
            for path, data in pair(2):
                with gzip.open(path) as saved:
                    self.assertEqual(saved.read(), data)

    def test_final_error_is_propagated_and_original_kept(self):
        with tempfile.TemporaryDirectory() as root:
            original = Path(root)/'rgb.gz'
            original.write_bytes(b'old')
            archive = PairArchive()
            archive.submit([(original, b'new'), (Path(root)/'depth.gz', b'depth')])
            with self.assertRaises(FileExistsError):
                archive.close()
            self.assertEqual(original.read_bytes(), b'old')

    def test_rejects_mutable_buffer(self):
        archive = PairArchive()
        try:
            with self.assertRaises(ValueError):
                archive.submit([(None, bytearray(1)), (None, bytes(1))])
        finally:
            archive.close()


if __name__ == '__main__':
    unittest.main()
