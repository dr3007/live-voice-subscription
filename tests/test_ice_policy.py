import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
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


class StunSkipTests(unittest.TestCase):
    def test_loopback_and_tailnet_skip_stun(self):
        import ice_policy
        self.assertFalse(ice_policy.stun_reachable("127.0.0.1"))
        self.assertFalse(ice_policy.stun_reachable("100.72.0.9"))
        self.assertTrue(ice_policy.stun_reachable("192.168.1.4"))
    def test_skip_raises_without_network(self):
        import asyncio, ice_policy
        from types import SimpleNamespace as NS
        proto=NS(local_candidate=NS(host="127.0.0.1"))
        with self.assertRaises(ConnectionError):
            asyncio.run(ice_policy.server_reflexive_candidate(proto,("192.0.2.1",3478)))
    def test_install_patches_aioice(self):
        import aioice.ice, ice_policy
        ice_policy.install()
        self.assertIs(aioice.ice.server_reflexive_candidate, ice_policy.server_reflexive_candidate)
