from __future__ import annotations

import unittest
from unittest.mock import patch

from backend import run


class LocalIpsTest(unittest.TestCase):
    def test_default_route_address_is_the_only_advertised_address(self):
        class FakeSocket:
            def connect(self, address):
                self.address = address

            def getsockname(self):
                return ("203.0.113.38", 53530)

            def close(self):
                pass

        with patch.object(run.socket, "socket", return_value=FakeSocket()), \
                patch.object(run.socket, "getaddrinfo", return_value=[
                    (2, 2, 17, "", ("203.0.113.38", 0)),
                    (2, 2, 17, "", ("198.51.100.1", 0)),
                    (2, 2, 17, "", ("192.0.2.1", 0)),
                ]):
            self.assertEqual(["203.0.113.38"], run.local_ips())

    def test_no_ipv4_route_does_not_advertise_virtual_adapters(self):
        class FakeSocket:
            def connect(self, address):
                raise OSError("network unavailable")

            def close(self):
                pass

        with patch.object(run.socket, "socket", return_value=FakeSocket()):
            self.assertEqual(["127.0.0.1"], run.local_ips())


if __name__ == "__main__":
    unittest.main()
