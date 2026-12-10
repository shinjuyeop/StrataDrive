import struct
import tempfile
import unittest
from pathlib import Path

from m13_spool_export import INDEX, INGRESS_SIZE, PACKET, decode_ingress, records


class SealedSpoolTest(unittest.TestCase):
    def test_original_ingress_packet_order(self):
        raw = struct.pack("=3Q", 100, 200, 80)
        raw += b"".join(PACKET.pack(len(data), data) for data in (b"first", b"", b"third", b"grant"))
        raw += b"\x01" + bytes(7)
        self.assertEqual(len(raw), INGRESS_SIZE)
        self.assertEqual(decode_ingress(raw), dict(at_ns="100", observed_ns="200", enable_ns="80", accepted=True,
                                                   actual=[b"first".hex(), None, b"third".hex()],
                                                   permission=b"grant".hex()))

    def test_rejects_noncontiguous_index(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "receipt").write_bytes(b"firstsecond")
            (folder / "receipt.idx").write_bytes(INDEX.pack(0, 5) + INDEX.pack(6, 6))
            with self.assertRaisesRegex(ValueError, "invalid receipt index"):
                list(records(folder, "receipt", 2))

    def test_rejects_unreported_tail(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "receipt").write_bytes(b"firstsecond")
            (folder / "receipt.idx").write_bytes(INDEX.pack(0, 5) + INDEX.pack(5, 6))
            with self.assertRaisesRegex(ValueError, "unexpected receipt tail"):
                list(records(folder, "receipt", 1))


if __name__ == "__main__":
    unittest.main()
