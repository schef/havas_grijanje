import asyncio
import importlib.util
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import patch


class FakePin:
    OUT, IN, PULL_UP, PULL_DOWN = range(4)
    def __init__(self, number, mode=None, pull=None, value=0):
        self.number = number
        self.initial = self.level = value
    def value(self, level=None):
        if level is not None:
            self.level = level
        return self.level


class SafetyTests(unittest.TestCase):
    def load(self, name):
        path = Path(__file__).resolve().parents[1] / 'src' / (name + '.py')
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    def setUp(self):
        modules = patch.dict(sys.modules, {
            'machine': types.SimpleNamespace(Pin=FakePin),
            'onewire': types.SimpleNamespace(OneWire=lambda pin: None),
            'ds18x20': types.SimpleNamespace(DS18X20=lambda bus: None),
            'mqtt': types.SimpleNamespace(is_connected=lambda: True),
            'app_update': types.SimpleNamespace(_trial=False, _load=lambda: {}, upload_status=lambda: None),
            'things': types.SimpleNamespace(get_thing_from_path=lambda path: None),
        })
        modules.start()
        self.addCleanup(modules.stop)
        self.now = 100000
        clock = patch.object(time, 'ticks_ms', lambda: self.now, create=True)
        clock.start()
        self.addCleanup(clock.stop)
        for name in ('common', 'common_pins', 'app_config'):
            self.load(name)
        self.sensors = self.load('sensors')
        self.leds = self.load('leds')
        self.heating = self.load('heating_logic')
        self.cooling = self.load('cooling_logic')
        self.auto = self.load('auto_logic')
        self.safety = self.load('control_safety')
        self.leds.init()
        self.reader = types.SimpleNamespace(last_success=self.now, data={'liquid': 20.0})
        self.sensors.environment_sensors.append(self.reader)

    def test_boot_is_disarmed_and_outputs_initially_high(self):
        self.auto.init()
        self.assertFalse(self.auto.in_progress())
        self.assertFalse(self.safety.armed)
        self.assertTrue(all(pin.output.initial == 1 for pin in self.leds.relays))
        with self.assertRaises(ValueError):
            self.leds.relays[0].set_state(1)

    def test_mutual_exclusion_and_disarm(self):
        self.safety.arm()
        self.leds.relays[0].set_state(1)
        with self.assertRaises(ValueError):
            self.leds.relays[1].set_state(1)
        self.safety.disarm()
        self.assertTrue(all(pin.output.value() == 1 for pin in self.leds.relays))

    def test_stale_sensor_and_mqtt_disconnect_stop_outputs(self):
        self.safety.arm()
        self.leds.relays[0].set_state(1)
        self.now += 31000
        self.safety.check()
        self.assertFalse(self.safety.armed)
        self.assertTrue(all(pin.state == 0 for pin in self.leds.relays))
        self.reader.last_success = self.now
        self.safety.arm()
        self.leds.relays[1].set_state(1)
        sys.modules['mqtt'].is_connected = lambda: False
        self.safety.check()
        self.assertFalse(self.safety.armed)
        self.assertTrue(all(pin.state == 0 for pin in self.leds.relays))

    def test_invalid_sensor_and_trial_cannot_arm(self):
        for value in (None, float('nan'), float('inf'), -127, 85):
            self.reader.data['liquid'] = value
            with self.assertRaises(ValueError):
                self.safety.arm()
        self.reader.data['liquid'] = 20
        sys.modules['app_update']._trial = True
        with self.assertRaises(ValueError):
            self.safety.arm()

    def test_sensor_failure_clears_previous_readings(self):
        reader = self.sensors.DsTempReader(22, 'DSTEMP')
        reader.data = {'liquid': 20}
        reader.last_success = self.now
        reader.ds_sensor = types.SimpleNamespace(scan=lambda: [])
        asyncio.run(reader.action())
        self.assertEqual(reader.data, {})
        self.assertIsNone(reader.last_success)

    def test_reading_remains_valid_during_next_conversion(self):
        reader = self.sensors.DsTempReader(22, 'DSTEMP')
        reader.data = {'liquid': 20.0}
        reader.last_success = self.now
        rom = b'12345678'
        self.sensors.alias[reader.get_name(rom)] = 'liquid'
        reader.ds_sensor = types.SimpleNamespace(scan=lambda: [rom],
                                                 convert_temp=lambda: None,
                                                 read_temp=lambda rom: 21.0)
        self.sensors.environment_sensors[:] = [reader]
        async def conversion_wait(milliseconds):
            self.assertEqual(self.sensors.get_temperature('liquid'), 20.0)
        with patch.object(asyncio, 'sleep_ms', conversion_wait, create=True):
            asyncio.run(reader.action())
        self.assertEqual(self.sensors.get_temperature('liquid'), 21.0)

    def test_invalid_configuration_values_rejected(self):
        for value in (-100, float('nan'), 100):
            with self.assertRaises(ValueError):
                self.auto.set_target_temperature(value)
        with self.assertRaises(ValueError):
            self.heating.set_heating_on_timeout_s(-1)
        with self.assertRaises(ValueError):
            self.cooling.set_cooling_off_timeout_s(-1)


if __name__ == '__main__':
    unittest.main()
