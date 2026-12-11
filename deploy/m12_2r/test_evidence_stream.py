"""Regression checks for the archival protocol's acknowledgement boundary."""

from io import BytesIO
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
import zlib

from audit_host_fixture import INDEX, JOB, rolling_rows
from evidence_stream import (CHUNK, SEALED_STOP_BYTES, STOP_BYTES, TRANSFER_STALL_NS, VERIFIED_STORAGE_FAULT, append_only, collect,
                             digest, guard, open_evidence, receive, recover, store_cache, write_header)


class EvidenceStreamTest(unittest.TestCase):
    def collect(self, chunks, sizes, storage_fault=False, *, functional=False):
        channel = BytesIO()
        write_header(channel, {"state": "ready"})
        for name, offset, raw, checksum in chunks:
            packed = zlib.compress(raw)
            write_header(channel, dict(name=name, offset=offset, size=len(raw),
                                       packed=len(packed), sha256=checksum))
            channel.write(packed)
        write_header(channel, dict(state="closed", sizes=sizes, peak_bytes=10, storage_fault=storage_fault))
        channel.seek(0)
        return receive(self.root / "nx", channel, self.acks, self.root, functional=functional)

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

    def test_functional_evidence_archives_original_control_and_transport(self):
        files = {"control.jsonl": b'{"frame":355}\n', "front.someip.csv": b"original sender\n"}
        chunks = [(name, 0, raw, digest(raw)) for name, raw in files.items()]
        self.assertEqual(self.collect(chunks, {name: len(raw) for name, raw in files.items()},
                                      functional=True), 0)
        for name, raw in files.items():
            self.assertEqual((self.root / "nx" / name).read_bytes(), raw)
        self.assertFalse(append_only("front.someip.csv", closed=True))
        self.assertFalse(append_only("carla-wire.bin", closed=True, functional=True))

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

    def test_only_deferred_audit_reclaims_watchdog_and_event_prefixes_while_live(self):
        for name in ('watch-central.bin-17.owner', 'rear-1-drive.watch-17.monitor.idx',
                     'central-1.events.csv', 'rear-1-drive.leaf-events.csv', 'carla-sensors.csv'):
            self.assertFalse(append_only(name, closed=False))
            self.assertTrue(append_only(name, closed=False, host_audit=True))
        self.assertFalse(append_only('sil-io/watch-central.bin', closed=False, host_audit=True))

    def test_watchdog_replay_retains_original_sample_and_missing_slot(self):
        raw, index = self.root / 'watch.owner', self.root / 'watch.owner.idx'
        original = (7, 1, 12_000_000, 16_000_000, 12_000_300, 12_000_700, 400, 0, 12_000_000)
        raw.write_bytes(JOB.pack(*original))
        index.write_bytes(INDEX.pack(0, JOB.size))
        parameters = (raw, index, 1, 7, 10_000_000, 14_000_000, 14_000_000, 15_000_000)
        self.assertEqual(list(rolling_rows(*parameters)), [
            (7, 0, 10_000_000, 14_000_000, 0, 0, 0, 15_000_000, 0), original,
        ])
        index.write_bytes(INDEX.pack(1, JOB.size))
        with self.assertRaisesRegex(ValueError, 'index differs'):
            list(rolling_rows(*parameters))
        index.write_bytes(b'')
        with self.assertRaisesRegex(ValueError, 'extent differs'):
            list(rolling_rows(*parameters))

    def test_storage_fault_writes_verified_manifest(self):
        raw = b"original fault evidence"
        chunks = [("traffic.pcap", 0, raw, digest(raw))]
        self.assertEqual(self.collect(chunks, {"traffic.pcap": len(raw)}, storage_fault=True), 1)
        manifest = json.loads((self.root / "evidence-storage.json").read_text())
        self.assertTrue(manifest["storage_fault"])
        self.assertEqual(manifest["sha256"], {"traffic.pcap": digest(raw)})

    def test_volume_at_driving_limit_requests_protection(self):
        with patch("evidence_stream.local_used", return_value=STOP_BYTES):
            self.assertEqual(guard(self.root), 1)
        self.assertTrue((self.root / "stop-plant").exists())

    def test_independent_guard_reports_a_stalled_host_transfer(self):
        with patch("evidence_stream.local_used", return_value=0), \
                patch("evidence_stream.time.monotonic_ns", side_effect=[0, TRANSFER_STALL_NS]):
            self.assertEqual(guard(self.root), 1)
        self.assertIn("transfer stopped", (self.root / "evidence-storage-failed").read_text())

    def test_sealed_drain_has_bounded_headroom(self):
        (self.root / "carla-plant-ended").touch()
        with patch("evidence_stream.local_used", side_effect=[STOP_BYTES, SEALED_STOP_BYTES]), \
                patch("evidence_stream.time.sleep") as sleep:
            self.assertEqual(guard(self.root), 1)
        sleep.assert_called_once()
        samples = (self.root / "evidence-volume.csv").read_text().splitlines()
        self.assertEqual(int(samples[-1].split(",")[1]), SEALED_STOP_BYTES)
        self.assertTrue((self.root / "stop-plant").exists())

    @patch("evidence_stream.os.nice")
    @patch("evidence_stream.subprocess.Popen")
    @patch("evidence_stream.receive", return_value=1)
    def test_collector_only_marks_fault_archive_verified_after_sender_exit(self, receive, start, nice):
        sender = start.return_value.__enter__.return_value
        sender.wait.return_value = 1
        argv = (self.root / "nx", self.root, "orin", "/nx/evidence_stream.py", "/nx/results")
        with self.assertRaisesRegex(OSError, "sender did not exit cleanly"):
            collect(*argv)
        sender.wait.return_value = 0
        self.assertEqual(collect(*argv), VERIFIED_STORAGE_FAULT)

    def test_local_audit_reads_compressed_blocks_and_unexported_ranges(self):
        path = self.root / "front-1.transport.csv"
        (self.root / ".evidence-local-audit-cache").touch()
        (self.root / ".evidence-cache").mkdir()
        first, middle, last = b"a" * CHUNK, b"b" * CHUNK, b"c" * CHUNK
        path.write_bytes(bytes(CHUNK) + middle + bytes(CHUNK) + b"\ntail\n")
        store_cache(path, 0, zlib.compress(first))
        store_cache(path, 2 * CHUNK, zlib.compress(last))
        with open_evidence(path) as stream:
            self.assertEqual(stream.readline().encode(), first + middle + last + b"\n")
            self.assertEqual(stream.read(), "tail\n")

    def test_recovery_keeps_unacknowledged_tail(self):
        prefix, recovered = self.root / "prefix", self.root / "recovered"
        prefix.mkdir()
        recovered.mkdir()
        (recovered / ".evidence-closed").touch()
        (prefix / "traffic.pcap").write_bytes(b"past")
        (recovered / "traffic.pcap").write_bytes(bytes(4) + b"tail")
        entry = dict(name="traffic.pcap", offset=0, size=4, sha256=digest(b"past"))
        journal = self.root / "journal"
        journal.write_text(json.dumps(entry) + "\n{")
        self.assertEqual(recover(recovered, prefix, journal), {"traffic.pcap": 4})
        self.assertEqual((recovered / "traffic.pcap").read_bytes(), b"pasttail")


if __name__ == "__main__":
    unittest.main()
