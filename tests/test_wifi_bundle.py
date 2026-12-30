import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class WifiBundleTests(unittest.TestCase):
    def test_explicit_private_config_and_default_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            (source / 'application.py').write_text('async def main():\n    pass\n')
            config = source / 'wifi_config.json'
            secret = 'test-password-not-logged'
            config.write_text(json.dumps({'ssid': 'test-network', 'password': secret}))
            command = [sys.executable, str(ROOT / 'tools/prepare_update.py'), str(source)]
            plain = root / 'plain'
            result = subprocess.run(command + [str(plain), '--version', 'test'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((plain / 'wifi_config.json').exists())
            private = root / 'private'
            result = subprocess.run(command + [str(private), '--version', 'test', '--wifi-config', str(config)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(secret, result.stdout + result.stderr)
            self.assertEqual(json.loads((private / 'wifi_config.json').read_text())['password'], secret)
            self.assertEqual(private.stat().st_mode & 0o777, 0o700)
            self.assertEqual((private / 'wifi_config.json').stat().st_mode & 0o777, 0o600)
            manifest = json.loads((private / 'manifest.json').read_text())
            self.assertIn('wifi_config.json', [item['path'] for item in manifest['files']])
            self.assertNotIn(secret, json.dumps(manifest))
            result = subprocess.run(command + [str(root / 'unsafe'), '--version', 'test', '--wifi-config', str(config), '--base-url', 'https://example.invalid'], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_wlan_uses_selected_slot_and_discards_previous_connection(self):
        events = []
        network = types.SimpleNamespace(
            active=lambda enabled: events.append(('active', enabled)),
            config=lambda key: b'\x01\x02\x03\x04\x05\x06')
        settings = {'ssid': 'test-new-network', 'password': 'test-new-password'}
        def read(slot):
            self.assertEqual(slot, 'b')
            return settings
        with patch.dict(sys.modules, {
            'network': types.SimpleNamespace(WLAN=lambda _: network, STA_IF=0),
            'credentials': types.SimpleNamespace(),
            'app_update': types.SimpleNamespace(_slot='b'),
            'slot_wifi': types.SimpleNamespace(read=read),
        }):
            spec = importlib.util.spec_from_file_location('test_wlan', ROOT / 'src/wlan.py')
            wlan = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(wlan)
            wlan.init()
            self.assertEqual(wlan._wifi, settings)
            self.assertEqual(events, [('active', False), ('active', True)])
