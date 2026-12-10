"""Regression checks for the archival protocol's acknowledgement boundary."""

from io import BytesIO
from pathlib import Path
import tempfile
import unittest
import zlib

from evidence_stream import digest, receive, write_header


class EvidenceStreamTest(unittest.TestCase):
    def collect(self, chunks, sizes):
        channel = BytesIO()
        write_header(channel, {"state": "ready"})
        for name, offset, raw, checksum in chunks:
            packed = zlib.compress(raw)
            write_header(channel, dict(name=name, offset=offset, size=len(raw),
                                       packed=len(packed), sha256=checksum))
            channel.write(packed)
        write_header(channel, dict(state="closed", sizes=sizes, peak_bytes=10, storage_fault=False))
        channel.seek(0)
        return receive(self.root / "nx", channel, self.acks, self.root)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.acks = BytesIO()

    def test_verified_prefix_and_tail_are_contiguous(self):
        chunks = [("carla-wire.bin", 0, b"one", digest(b"one")),
                  ("carla-wire.bin", 3, b"two", digest(b"two")),
                  ("traffic.pcap", 0, b"raw", digest(b"raw"))]
        self.assertEqual(self.collect(chunks, {"carla-wire.bin": 6, "traffic.pcap": 3}), 0)
        self.assertEqual((self.root / "nx/carla-wire.bin").read_bytes(), b"onetwo")
        self.assertEqual((self.root / "nx/traffic.pcap").read_bytes(), b"raw")
        self.assertEqual(len(self.acks.getvalue().splitlines()), 3)

    def test_corrupt_chunk_is_never_acknowledged(self):
        with self.assertRaisesRegex(ValueError, "evidence hash"):
            self.collect([("carla-wire.bin", 0, b"corrupt", digest(b"expected"))], {})
        self.assertEqual(self.acks.getvalue(), b"")
        self.assertFalse((self.root / "evidence-storage.json").exists())

    def test_skipped_range_is_never_acknowledged(self):
        with self.assertRaisesRegex(ValueError, "chunk identity"):
            self.collect([("traffic.pcap", 6, b"tail", digest(b"tail"))], {})
        self.assertEqual(self.acks.getvalue(), b"")

    def test_missing_final_range_fails_entire_storage_audit(self):
        with self.assertRaisesRegex(ValueError, "evidence lengths"):
            self.collect([("traffic.pcap", 0, b"prefix", digest(b"prefix"))], {"traffic.pcap": 12})
        self.assertFalse((self.root / "evidence-storage.json").exists())

    def test_terminal_manifest_can_list_all_nx_actors(self):
        raw = b"sample"
        names = [f"front-1-{actor}.watch-{index}.monitor"
                 for actor in ("brake", "steering") for index in range(30)]
        chunks = [(name, 0, raw, digest(raw)) for name in names]
        self.assertEqual(self.collect(chunks, dict.fromkeys(names, len(raw))), 0)


if __name__ == "__main__":
    unittest.main()
