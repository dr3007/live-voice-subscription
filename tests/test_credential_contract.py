import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import unittest
from credential_contract import resolve_read_only


class CredentialContractTests(unittest.TestCase):
    def test_current_hermes_signature(self):
        calls = []
        def resolver(*, force_refresh=False, refresh_if_expiring=True,
                     refresh_skew_seconds=60, read_only=False):
            calls.append((force_refresh, refresh_if_expiring, read_only))
            return {"fixture": True}
        self.assertEqual(resolve_read_only(resolver), {"fixture": True})
        self.assertEqual(calls, [(False, False, True)])

    def test_older_strict_signature_preserves_strict_mode(self):
        calls = []
        def resolver(*, strict_read_only=False, read_only=False, refresh_if_expiring=True):
            calls.append((strict_read_only, read_only, refresh_if_expiring))
            return {}
        resolve_read_only(resolver)
        self.assertEqual(calls, [(True, True, False)])

    def test_generic_kwargs_are_not_a_read_only_contract(self):
        def resolver(**kwargs):
            self.fail("unsupported resolver was invoked")
        with self.assertRaisesRegex(ValueError, "credential_contract_incompatible"):
            resolve_read_only(resolver)

    def test_missing_refresh_control_fails_before_call(self):
        def resolver(*, read_only=False):
            self.fail("unsupported resolver was invoked")
        with self.assertRaisesRegex(ValueError, "credential_contract_incompatible"):
            resolve_read_only(resolver)

    def test_positional_only_contract_fails_before_call(self):
        def resolver(read_only, /, refresh_if_expiring=True):
            self.fail("unsupported resolver was invoked")
        with self.assertRaisesRegex(ValueError, "credential_contract_incompatible"):
            resolve_read_only(resolver)

    def test_internal_type_error_does_not_retry(self):
        calls = []
        def resolver(*, read_only=False, refresh_if_expiring=True):
            calls.append(1)
            raise TypeError("synthetic internal resolver failure")
        with self.assertRaises(TypeError):
            resolve_read_only(resolver)
        self.assertEqual(calls, [1])

    def test_additional_required_parameter_fails_before_call(self):
        def resolver(*, read_only=False, refresh_if_expiring=True, new_requirement):
            self.fail("unsupported resolver was invoked")
        with self.assertRaisesRegex(ValueError, "credential_contract_incompatible"):
            resolve_read_only(resolver)
