import base64
import contextlib
import io
import json
from pathlib import Path
import sys
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch


class GrokCredentialTests(unittest.TestCase):
    def run_helper(self, check, expired=False):
        helper = Path(__file__).resolve().parents[1] / 'credential_ipc.py'
        source = helper.read_text()
        token = 'fixture.' + base64.urlsafe_b64encode(json.dumps({'exp': time.time() + (-60 if expired else 3600)}).encode()).decode().rstrip('=') + '.signature'
        calls = []
        def resolve(**kwargs):
            calls.append(kwargs)
            return {'provider': 'xai-oauth', 'api_key': token}
        auth = ModuleType('hermes_cli.auth')
        auth.resolve_xai_oauth_runtime_credentials = resolve
        modules = {'hermes_cli': ModuleType('hermes_cli'), 'hermes_cli.auth': auth,
                   'tools': SimpleNamespace(voice_live=object()),
                   'native_contract': SimpleNamespace(verify_native_contract=lambda *_: None)}
        output = io.StringIO()
        with patch.dict(sys.modules, modules), patch.object(sys, 'argv', ['credential_ipc.py', '--grok'] + (['--check'] if check else [])), \
                patch.object(Path, 'read_text', return_value='{}'), contextlib.redirect_stdout(output):
            exec(compile(source, str(helper), 'exec'), {'__file__': str(helper), '__name__': '__main__'})
        return json.loads(output.getvalue()), calls, token

    def test_diagnostic_never_refreshes_or_emits_token(self):
        result, calls, token = self.run_helper(True)
        self.assertTrue(result['ok'])
        self.assertEqual(calls, [{'force_refresh': False, 'refresh_if_expiring': False}])
        self.assertNotIn(token, json.dumps(result))

    def test_explicit_call_uses_native_renewal(self):
        result, calls, token = self.run_helper(False)
        self.assertEqual(calls, [{'force_refresh': False, 'refresh_if_expiring': True}])
        self.assertEqual(result, {'token': token, 'provider': 'xai-oauth'})

    def test_expired_result_refused_without_secret_error(self):
        result, _, token = self.run_helper(False, expired=True)
        self.assertFalse(result['ok'])
        self.assertNotIn(token, json.dumps(result))
