import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import types
import base64
import asyncio
import time


class UpdateTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'src/app_update.py'
        spec = importlib.util.spec_from_file_location('app_update', path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.module.ROOT = self.temp.name + '/applications'
        self.machine = types.SimpleNamespace(WDT=lambda **kwargs: object())
        self.wifi = True
        self.mqtt = True
        modules = patch.dict('sys.modules', {
            'wlan': types.SimpleNamespace(wlan=object(), check_link=lambda: self.wifi),
            'mqtt': types.SimpleNamespace(is_connected=lambda: self.mqtt),
        })
        modules.start()
        self.addCleanup(modules.stop)

    def stage(self, source=b'async def main():\n    pass\n', name='application.py'):
        manifest = json.dumps({'version': 'unit-test', 'files': [
            {'path': name, 'size': len(source), 'sha256': hashlib.sha256(source).hexdigest(),
             'url': 'https://test/app.py'}]}).encode()
        def download(url, limit, destination=None):
            data = source if destination else manifest
            if destination:
                Path(destination).write_bytes(data)
            return (b'' if destination else data), hashlib.sha256(data).hexdigest(), len(data)
        with patch.object(self.module, '_download', download):
            return self.module.stage('https://test/manifest.json', hashlib.sha256(manifest).hexdigest())

    def test_stage_does_not_activate(self):
        result = self.stage()
        self.assertEqual(result['staged'], 'a')
        self.assertIsNone(self.module.status()['active'])

    def test_reject_protected_file_and_syntax_error(self):
        with self.assertRaises(ValueError):
            self.stage(name='main.py')
        with self.assertRaises(SyntaxError):
            self.stage(source=b'async def main(\n')
        self.assertIsNone(self.module.status().get('staged'))

    def test_reject_traversal_and_pending_trial(self):
        with self.assertRaises(ValueError):
            self.stage(name='../application.py')
        self.module._load()
        self.module._save({'active': 'a', 'previous': None, 'pending': 'b', 'started': False})
        with self.assertRaises(ValueError):
            self.stage()

    def test_download_hash_mismatch_never_marks_staged(self):
        source = b'async def main():\n    pass\n'
        manifest = json.dumps({'version': 'bad-hash', 'files': [
            {'path': 'application.py', 'size': len(source), 'sha256': '0' * 64,
             'url': 'https://test/app.py'}]}).encode()
        def download(url, limit, destination=None):
            data = source if destination else manifest
            if destination:
                Path(destination).write_bytes(data)
            return (b'' if destination else data), hashlib.sha256(data).hexdigest(), len(data)
        with patch.object(self.module, '_download', download):
            with self.assertRaises(ValueError):
                self.module.stage('https://test/manifest.json', hashlib.sha256(manifest).hexdigest())
        self.assertIsNone(self.module.status().get('staged'))

    def test_trial_reset_rolls_back(self):
        self.module._load()
        self.module._save({'active': 'a', 'previous': None, 'pending': 'b', 'started': False})
        with patch.dict('sys.modules', machine=self.machine):
            self.module.prepare_boot()
        self.assertTrue(self.module._trial)
        self.assertTrue(self.module._state['started'])
        self.module._state = None
        self.module._generation = -1
        self.module.prepare_boot()
        self.assertEqual(self.module._slot, 'a')
        self.assertFalse(self.module._trial)

    def test_confirm_keeps_previous(self):
        self.module._load()
        self.module._save({'active': 'a', 'previous': None, 'pending': 'b', 'started': True})
        self.module._slot = 'b'
        self.module._trial = True
        self.module.confirm()
        self.assertEqual(self.module.status()['active'], 'b')
        self.assertEqual(self.module.status()['previous'], 'a')
        self.assertIsNone(self.module.status()['pending'])

    def test_corrupt_latest_journal_uses_previous(self):
        self.module._load()
        first = {'active': 'a', 'previous': None, 'pending': None, 'started': False}
        self.module._save(first)
        self.module._save(dict(first, pending='b'))
        Path(self.module.ROOT, 'state1.json').write_text('interrupted write')
        self.module._state = None
        self.module._generation = -1
        self.assertEqual(self.module._load(), first)

    def test_trial_acceptance_only_requires_connectivity(self):
        self.module._load()
        self.module._save({'active': 'a', 'pending': 'b', 'started': True})
        self.module._slot = 'b'
        self.module._trial = True
        self.module._app_error = 'Broken application: remotely repairable'
        self.wifi = False
        with self.assertRaises(ValueError):
            self.module.confirm()
        self.wifi = True
        self.mqtt = False
        with self.assertRaises(ValueError):
            self.module.confirm()
        self.mqtt = True
        self.module.confirm()
        self.assertEqual(self.module._state['active'], 'b')

    def test_guard_accepts_connected_trial_and_reboots(self):
        self.module._load()
        self.module._save({'active': 'a', 'pending': 'b', 'started': True})
        self.module._slot = 'b'
        self.module._trial = True
        class Reboot(Exception):
            pass
        async def restart():
            raise Reboot()
        with patch.object(time, 'ticks_ms', lambda: 0, create=True), patch.object(self.module, '_restart', restart):
            with self.assertRaises(Reboot):
                asyncio.run(self.module.guard())
        self.assertFalse(self.module._trial)
        self.assertEqual(self.module._state['active'], 'b')

    def test_application_failure_keeps_trial_reachable(self):
        self.module._slot = 'b'
        self.module._trial = True
        async def failed_app():
            raise ValueError('repair me')
        import sys
        old_path = sys.path[:]
        try:
            with patch.dict('sys.modules', application=types.SimpleNamespace(main=failed_app)):
                asyncio.run(self.module.run_application())
        finally:
            sys.path[:] = old_path
        self.assertTrue(self.module._trial)
        self.assertIn('repair me', self.module._app_error)

    def test_trial_connectivity_before_mqtt_initialization(self):
        path = Path(__file__).resolve().parents[1] / 'src/mqtt.py'
        spec = importlib.util.spec_from_file_location('mqtt', path)
        mqtt = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', lib_mqtt_as=types.SimpleNamespace(MQTTClient=object)):
            spec.loader.exec_module(mqtt)
        with patch.dict('sys.modules', mqtt=mqtt):
            self.assertFalse(self.module._connected())
            mqtt.client = types.SimpleNamespace(is_connected=lambda: True)
            self.assertTrue(self.module._connected())

    def begin_upload(self):
        source = b'async def main():\n    pass\n'
        manifest = json.dumps({'version': 'mqtt-test', 'files': [
            {'path': 'application.py', 'size': len(source),
             'sha256': hashlib.sha256(source).hexdigest()}]})
        digest = hashlib.sha256(manifest.encode()).hexdigest()
        self.module.upload_begin('transfer', manifest, digest)
        return source, manifest, digest

    def test_mqtt_upload_duplicate_resume_and_commit(self):
        source, manifest, digest = self.begin_upload()
        block = base64.b64encode(source[:10]).decode()
        self.module.upload_chunk('transfer', 'application.py', 0, block)
        self.module.upload_chunk('transfer', 'application.py', 0, block)
        resumed = self.module.upload_begin('transfer', manifest, digest)
        self.assertEqual(resumed['offsets']['application.py'], 10)
        with self.assertRaises(ValueError):
            self.module.upload_finish('transfer')
        self.module.upload_chunk('transfer', 'application.py', 10, base64.b64encode(source[10:]).decode())
        result = self.module.upload_finish('transfer')
        self.assertEqual(result['staged'], 'a')
        self.assertIsNone(self.module.status()['active'])
        self.assertIsNone(self.module.upload_status())

    def test_mqtt_upload_rejects_reordering_wrong_data_and_abort(self):
        source, _, _ = self.begin_upload()
        with self.assertRaises(ValueError):
            self.module.upload_chunk('transfer', 'application.py', 3, base64.b64encode(b'wrong').decode())
        self.module.upload_chunk('transfer', 'application.py', 0, base64.b64encode(b'x' * len(source)).decode())
        with self.assertRaises(ValueError):
            self.module.upload_finish('transfer')
        self.module.upload_abort()
        self.assertIsNone(self.module.upload_status())
        self.assertIsNone(self.module.status().get('staged'))


if __name__ == '__main__':
    unittest.main()
