import unittest
from unittest.mock import patch
from ice_policy import addresses, gather_scope


class IcePolicyTests(unittest.TestCase):
    def test_client_direct_keeps_lan_and_global_v6_and_filters_private_v6(self):
        source = ["127.0.0.1", "192.168.1.4", "169.254.2.7", "100.72.0.9", "2001:4860::1", "fe80::1"]
        with patch("ice_policy._original", return_value=source):
            with gather_scope("client", mode="direct"):
                self.assertEqual(addresses(True, True), ["127.0.0.1", "192.168.1.4", "100.72.0.9", "2001:4860::1"])

    def test_client_tailnet_stays_loopback_plus_tailnet(self):
        source = ["127.0.0.1", "192.168.1.4", "100.72.0.9", "2001:4860::1"]
        with patch("ice_policy._original", return_value=source):
            with gather_scope("client", mode="tailnet"):
                self.assertEqual(addresses(True, True), ["127.0.0.1", "100.72.0.9"])

    def test_default_client_mode_is_direct(self):
        source = ["127.0.0.1", "192.168.1.4", "2001:4860::1"]
        with patch("ice_policy._original", return_value=source):
            with gather_scope("client"):
                self.assertEqual(addresses(True, True), source)

    def test_invalid_mode_fails_closed(self):
        with self.assertRaises(ValueError):
            with gather_scope("client", mode="public"):
                pass


if __name__ == "__main__":
    unittest.main()
