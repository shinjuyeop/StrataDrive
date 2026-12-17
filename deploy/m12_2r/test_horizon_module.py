import unittest

from profiles.check_horizon_module import capture_frames


class CaptureRecords(unittest.TestCase):
    warning = b"[2026.12.17-14.16.22:557][523]LogVulkanRHI: Warning: Invalid texture in SRT table for shader ''"
    event = b"M12_CAPTURE rgb 522 1 2 3 3 5"

    def test_complete_record_can_interrupt_warning(self):
        text = self.warning+self.event+b"\n\nM12_CAPTURE depth 522 4 5 6 7 8\r\n"
        self.assertEqual(capture_frames(text), {"rgb": {522: True}, "depth": {522: False}})
        self.assertEqual(capture_frames(self.warning+b"\n"+self.event)["rgb"], {522: False})

    def test_log_noise_cannot_fill_a_frame(self):
        self.assertEqual(capture_frames(self.warning+b"\nM12_CAPTURE_FORMAT rgb 522\n")["rgb"], {})
        for log in (b"garbage"+self.event, self.warning+self.event[:-2], self.event+b" 6",
                    self.event+b"\n"+self.warning+self.event, self.event+b" "+self.event,
                    self.event.replace(b"rgb", b"unknown"), self.event.replace(b"2 3", b"9 3"),
                    self.event.replace(b"1 2", b"0 2"), self.event.replace(b" 3 ", b"\n 3 ")):
            with self.subTest(log=log), self.assertRaises(ValueError):
                capture_frames(log)
