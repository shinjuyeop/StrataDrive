"""Regression tests for offline M9 diagnostics auditors."""
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/integration/diagnostics"))

import audit_clock_recovery
import audit_continuity_review
import audit_control_diagnostics
import audit_someip_diagnostics
import audit_speed_recovery


def seal(raw):
    return raw + struct.pack("<I", zlib.crc32(raw))


def make_pcap_record(src_ip, dst_ip, src_port, dst_port, seq, flags, payload=b""):
    eth = b"\x00" * 12 + b"\x08\x00"
    tcp = struct.pack("!HHIIBBHHH", src_port, dst_port, seq & 0xFFFFFFFF, 0, 0x50, flags, 65535, 0, 0) + payload
    total_len = 20 + len(tcp)
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total_len, 0, 0, 64, 6, 0, src_ip, dst_ip)
    frame = eth + ip + tcp
    return struct.pack("<IIII", 0, 0, len(frame), len(frame)) + frame


class DiagnosticsAuditRegressionTest(unittest.TestCase):
    def test_journal_rejects_pending_marker_even_without_uncommitted_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "store"
            store.mkdir()
            payload = b"\x00\x01\x00"
            frame = seal(b"SDDEVT\x01\x00" + struct.pack("<QI", 1, len(payload)) + payload)
            (store / "manifest").write_bytes(seal(b"SDDMAN\x01\x00" + struct.pack("<QIIIII", 1, 16, 4, 8, 4, 4)))
            (store / "commit").write_bytes(seal(b"SDDCMT\x01\x00" + struct.pack("<QQ", 1, len(frame))))
            (store / "journal").write_bytes(frame)
            self.assertEqual(audit_control_diagnostics.journal(store, decoder=bytes), [payload])
            (store / "pending").write_bytes(b"intent")
            with self.assertRaisesRegex(ValueError, "incomplete store"):
                audit_control_diagnostics.journal(store, decoder=bytes)

    def test_empty_transaction_payload_raises_value_error_not_index_error(self):
        with self.assertRaisesRegex(ValueError, "empty transaction"):
            audit_speed_recovery.transaction(b"")
        with self.assertRaisesRegex(ValueError, "empty transaction"):
            audit_continuity_review.transaction(b"")

    def test_pcap_reassembles_tcp_stream_across_32bit_sequence_wrap(self):
        with tempfile.TemporaryDirectory() as tmp:
            pcap_path = Path(tmp) / "wrap.pcap"
            body = b"hello-wrap-payload"
            someip = struct.pack("!HHIHHBBBB", 0x5D11, 0x0101, 8 + len(body), 0x2211, 1, 1, 1, 1, 0) + body
            src_ip, dst_ip = b"\x0a\x59\x00\x01", b"\x0a\x59\x00\x02"
            isn = 0xFFFFFFFA
            part1 = someip[:10]
            part2 = someip[10:]
            header = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
            records = (
                make_pcap_record(src_ip, dst_ip, 50000, 40510, isn, 0x02)
                + make_pcap_record(src_ip, dst_ip, 50000, 40510, (isn + 1) & 0xFFFFFFFF, 0x10, part1)
                + make_pcap_record(src_ip, dst_ip, 50000, 40510, (isn + 1 + len(part1)) & 0xFFFFFFFF, 0x10, part2)
            )
            pcap_path.write_bytes(header + records)
            messages, syns = audit_someip_diagnostics.pcap(pcap_path)
            self.assertEqual(syns, 1)
            self.assertEqual(len(messages), 1)
            self.assertEqual(messages[0]["payload"], body)

    def test_someip_judge_rejects_empty_sdk_or_receipts(self):
        base = dict(
            case="normal",
            runtime=dict(pass_=True, **{"pass": True}, forced_cleanup=False, sanitizer_errors=0),
            native=dict(passed=True),
            source=[b"x"] * 12,
            replica=[b"x"] * 12,
            contexts=[(7001, 3), (7001, 3)],
            namespaces=["a", "b"],
            summary={"pass": True, "events": 12, "acknowledged": 12, "live_commits": 1, "on_off_identical": True},
            sdk=[],
            receipts=[],
        )
        with self.assertRaisesRegex(ValueError, "bounded SDK ingress"):
            audit_someip_diagnostics.judge(base)

    def test_clock_recovery_rejects_60ms_observation_gap_from_previous_source(self):
        enable_ns = 20_000_000_000
        begin = enable_ns + 10_000_000
        end = begin + 100_000_000
        fault = dict(
            _id=(9701, 7, 2), _run=9701, _unmapped=False, _occurrence=(9701, 7, 1, 1, 1),
            _enable=dict(ns=1_000_000_000), _times=[{}, {}, dict(trusted=False, ns=10_998_000_000)],
            event_sequence=2, kind=1, code=0x4001, epoch=1, monitor=11, component=10, subject=6,
            detected_ns=10_998_000_000, received_roles=0,
        )
        s1 = dict(
            _id=(9701, 7, 1), _run=9701, _unmapped=False, _enable=dict(ns=1_000_000_000),
            event_sequence=1, kind=6, code=0, epoch=1, received_roles=255,
        )
        s2 = dict(
            _id=(9701, 7, 3), _run=9701, _unmapped=False, _enable=dict(ns=enable_ns),
            event_sequence=3, kind=6, code=0, epoch=2, received_roles=255,
        )
        proof = dict(
            _id=(9701, 7, 4), _run=9701, _unmapped=False, _occurrence=fault["_occurrence"],
            _proof=2, _times=[{}, dict(ns=begin)], event_sequence=4, kind=0, code=0x4001, epoch=2,
        )
        passed = dict(
            _id=(9701, 7, 5), _run=9701, _unmapped=False, _occurrence=fault["_occurrence"],
            _proof=2, _proof_event=proof["_id"], _before=1, related_sequence=2,
            event_sequence=5, kind=5, code=0x4001, epoch=2,
            measured=end - begin, source_ns=end, observed_ns=end + 30_000_000,
        )
        # Step 1: source=begin, observed=begin
        # Step 2: source=begin+30ms, observed=begin+60ms -> now-source=30ms, source-prev=30ms,
        #         but now-prev=60ms > 30ms (must be rejected!).
        samples = [
            dict(epoch="2", release_mask="255", gate="1", healthy="1", requested_ns=str(enable_ns),
                 enable_ns=str(enable_ns), source_ns=str(begin), observed_ns=str(begin)),
            dict(epoch="2", release_mask="255", gate="1", healthy="1", requested_ns=str(enable_ns),
                 enable_ns=str(enable_ns), source_ns=str(begin + 30_000_000), observed_ns=str(begin + 60_000_000)),
            dict(epoch="2", release_mask="255", gate="1", healthy="1", requested_ns=str(enable_ns),
                 enable_ns=str(enable_ns), source_ns=str(end), observed_ns=str(end + 30_000_000)),
        ]
        data = dict(
            recipe=dict(physical_ok=True, revalidated=True, trust=True, injection_ns=11_000_000_000,
                        rollback_ns=2_000_000, checked_ns=enable_ns, revision=1),
            events=[s1, fault, s2, proof, passed],
            original=[dict(reason="1", observed_ns="10998000000", previous_ns="11000000000")],
            records=[dict(count="1", cleared="0", condition="2")],
            samples=samples,
            physical=[],
        )
        with self.assertRaisesRegex(ValueError, "trusted fresh unbroken"):
            audit_clock_recovery.judge(data)


if __name__ == "__main__":
    unittest.main()
