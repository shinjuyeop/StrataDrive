"""Regression tests for the opt-in sealed spool formatter."""
import json
import tempfile
import unittest
from pathlib import Path

from m13_spool_export import (INDEX, INGRESS_SIZE, SOLVER_HEADER, SOLVER_SIZE, SOLVER_STEP,
                              export, export_lines)


def dump(obj):
    return json.dumps(obj, separators=(",", ":")) + "\n"


def solver(frame, ticket, sleeping):
    data = bytearray(SOLVER_SIZE)
    count = 0 if sleeping else 320
    SOLVER_HEADER.pack_into(data, 0, frame, ticket, 2, 1, 1, int(sleeping), 4, count, 0, 0.0)
    for slot in range(count):
        values = [float(slot + i) / 8 for i in range(24)]
        SOLVER_STEP.pack_into(data, SOLVER_HEADER.size + slot * SOLVER_STEP.size, slot, count, 0, 0.001, *values)
    return bytes(data)


def spool(root, name, rows):
    with (root / name).open("wb") as data, (root / (name + ".idx")).open("wb") as index:
        for row in rows:
            index.write(INDEX.pack(data.tell(), len(row)))
            data.write(row)


class PairedExport(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.frames = range(401, 422)
        self.receipts = [dict(frame=str(f), ticket=str(f - 400), physics=dict(t=f),
                              rear_means_from_solver=True, solver_work={}) for f in self.frames]
        self.write_receipts()
        spool(self.root, "settlement", [dump(dict(f=f)).encode() for f in self.frames])
        spool(self.root, "solver", [solver(f, f - 400, f % 3 == 0) for f in self.frames])
        spool(self.root, "ingress", [bytes(INGRESS_SIZE), bytes(INGRESS_SIZE)])
        self.template = dict(ok=True, trace=dict(steps=[{"sample": 1}]), trace_frame="421", ticket="21")

    def write_receipts(self):
        spool(self.root, "receipt", [dump(r).encode() for r in self.receipts])

    def convert(self, converter, durable=421):
        lines, packets = [], []
        converter(self.root, {"physics": {"t": 400}}, len(self.frames), 2, durable, self.template, {"ok": True},
                  lines.append if converter is export_lines else lambda item: lines.append(dump(item)), packets.append)
        return lines, packets

    def test_identical_bytes_and_order_through_sleep_and_wake(self):
        expected = self.convert(export)
        lines, packets = self.convert(export_lines)
        self.assertEqual((lines, packets), expected)
        self.assertEqual(len(lines), 21)
        self.assertEqual(len(packets), 2)
        for index, line in enumerate(lines):
            row = json.loads(line)
            self.assertEqual((row["index"], row["frame"], row["physics"]["t"]), (index, 400 + index, 400 + index))
            self.assertEqual(len(row["raw_solver"]["trace"]["steps"]), 0 if (401 + index) % 3 == 0 else 320)
            self.assertTrue(row["storage_committed"])
        self.assertEqual(self.template["trace"], {"steps": [{"sample": 1}]})

    def test_missing_ticket_in_next_batch_is_rejected(self):
        self.receipts[11]["ticket"] = "13"
        self.write_receipts()
        with self.assertRaisesRegex(ValueError, "discontinuous physical receipt"):
            self.convert(export_lines)

    def test_worker_checks_last_solver_identity(self):
        with (self.root / "solver").open("r+b") as f:
            f.seek(-SOLVER_SIZE, 2)
            f.write(solver(421, 20, False))
        with self.assertRaisesRegex(ValueError, "invalid raw solver identity"):
            self.convert(export_lines)

    def test_last_frame_must_be_confirmed(self):
        with self.assertRaisesRegex(ValueError, "durable final frame"):
            self.convert(export_lines, durable=420)

    def test_writer_error_is_not_swallowed(self):
        def broken(_):
            raise OSError("write fault")

        with self.assertRaisesRegex(OSError, "write fault"):
            export_lines(self.root, {"physics": {}}, 21, 2, 421, self.template, {}, broken, lambda _: None)

    def test_extra_bytes_in_solver_fail(self):
        with (self.root / "solver").open("ab") as stream:
            stream.write(b"unexpected")
        with self.assertRaisesRegex(ValueError, "unexpected solver tail"):
            self.convert(export_lines)


if __name__ == "__main__":
    unittest.main()
