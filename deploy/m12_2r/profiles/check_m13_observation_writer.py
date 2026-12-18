"""Run with the isolated CARLA camera modules on PYTHONPATH."""
from contextlib import closing
from io import StringIO
from threading import Event
import unittest
from m12_wall_shadow import ObservationWriter


class ObservationOutput(unittest.TestCase):
    def test_fifo_on_close(self):
        dest = StringIO()
        with closing(ObservationWriter(dest)) as writer:
            for n in range(200):
                writer.write(f"{n}\n")
        self.assertEqual(dest.getvalue(), "".join(f"{n}\n" for n in range(200)))
        self.assertFalse(dest.closed)

    def test_immutable_row_returns_before_io(self):
        started, release = Event(), Event()

        class Delayed(StringIO):
            def write(self, line):
                started.set()
                if not release.wait(2):
                    raise TimeoutError("blocked writer")
                return super().write(line)

        dest = Delayed()
        with closing(ObservationWriter(dest)) as writer:
            try:
                writer.write("frame\n")
                self.assertTrue(started.wait(1))
                self.assertEqual(dest.getvalue(), "")
            finally:
                release.set()
        self.assertEqual(dest.getvalue(), "frame\n")

    def test_previous_error_prevents_successor(self):
        dest = StringIO()
        dest.close()
        writer = ObservationWriter(dest)
        writer.write("first\n")
        with self.assertRaises(ValueError):
            writer.write("second\n")
        with self.assertRaises(ValueError):
            writer.close()

    def test_partial_final_write_is_fatal(self):
        class Short:
            def write(self, line):
                return len(line) - 1

        with self.assertRaisesRegex(OSError, "short camera"):
            with closing(ObservationWriter(Short())) as writer:
                writer.write("last\n")

    def test_final_row_survives_caller_exception(self):
        dest = StringIO()
        with self.assertRaisesRegex(RuntimeError, "caller"):
            with closing(ObservationWriter(dest)) as writer:
                writer.write("last\n")
                raise RuntimeError("caller")
        self.assertEqual(dest.getvalue(), "last\n")


if __name__ == "__main__":
    unittest.main()
