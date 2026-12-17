"""Linux Host ABI and failure behaviour of the --range TCP observer."""
import socket
import unittest
from unittest.mock import Mock

from m12_1b_transport import image_link_info


class LinkObserver(unittest.TestCase):
    def test_truncated_struct_is_not_zero_delay(self):
        conn = Mock()
        conn.getsockopt.return_value = bytes(215)
        with self.assertRaisesRegex(ValueError, "short Linux TCP_INFO"):
            image_link_info(conn)

    def test_sent_counter_tracks_application_payload(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with socket.create_connection(listener.getsockname(), timeout=2) as sender, listener.accept()[0] as peer:
                peer.settimeout(2)
                before = image_link_info(sender)
                sender.sendall(b"test")
                self.assertEqual(peer.recv(4, socket.MSG_WAITALL), b"test")
                after = image_link_info(sender)
                self.assertGreater(after["at_ns"], before["at_ns"])
                self.assertEqual(after["sent"]-before["sent"], 4)


if __name__ == "__main__":
    unittest.main()
