import asyncio
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


class IndicatorTests(unittest.TestCase):
    def setUp(self):
        self.wifi = True
        self.mqtt = True
        self.temps = {'input': 35, 'output': 35}
        self.control = types.SimpleNamespace(logic_enabled=True)
        modules = patch.dict(sys.modules, {
            'things': types.SimpleNamespace(),
            'wlan': types.SimpleNamespace(wlan=object(), check_link=lambda: self.wifi),
            'mqtt': types.SimpleNamespace(is_connected=lambda: self.mqtt),
            'sensors': types.SimpleNamespace(get_temperature=self.temps.get),
            'heating_logic': self.control,
        })
        modules.start()
        self.addCleanup(modules.stop)
        spec = importlib.util.spec_from_file_location('indicator_test_module', Path(__file__).resolve().parents[1] / 'src/heartbeat.py')
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_codes_and_priority(self):
        self.assertEqual(self.module.indicator_code(), 1)
        self.control.logic_enabled = False
        self.assertEqual(self.module.indicator_code(), 5)
        self.temps['input'] = None
        self.assertEqual(self.module.indicator_code(), 4)
        self.mqtt = False
        self.assertEqual(self.module.indicator_code(), 3)
        self.wifi = False
        self.assertEqual(self.module.indicator_code(), 2)

    def test_all_patterns_take_five_seconds(self):
        for count in range(1, 6):
            elapsed = [0]
            edges = []
            led = types.SimpleNamespace(state=0, output=types.SimpleNamespace(value=lambda value: edges.append((elapsed[0], value))))
            async def wait(ms):
                elapsed[0] += ms
            with patch.object(asyncio, 'sleep_ms', wait, create=True):
                asyncio.run(self.module.indicator_cycle(led, count))
            self.assertEqual(elapsed[0], 5000)
            self.assertEqual([t for t, value in edges if value], [500 * i for i in range(count)])
            self.assertEqual([t for t, value in edges[:-1] if not value], [500 * i + 100 for i in range(count)])
            self.assertEqual(led.state, 0)

    def test_cancellation_turns_led_off(self):
        levels = []
        led = types.SimpleNamespace(state=0, output=types.SimpleNamespace(value=levels.append))
        async def cancel(ms):
            raise asyncio.CancelledError()
        with patch.object(asyncio, 'sleep_ms', cancel, create=True):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(self.module.indicator_cycle(led, 5))
        self.assertEqual(levels, [1, 0])
        self.assertEqual(led.state, 0)
