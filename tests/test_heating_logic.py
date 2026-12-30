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


class HeatingTests(unittest.TestCase):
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
            'credentials': types.SimpleNamespace(pump_active_low=False),
            'onewire': types.SimpleNamespace(OneWire=lambda pin: None),
            'ds18x20': types.SimpleNamespace(DS18X20=lambda bus: None),
            'mqtt': types.SimpleNamespace(is_connected=lambda: True),
            'app_update': types.SimpleNamespace(_trial=False, _load=lambda: {}, upload_status=lambda: None),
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
        self.logic = self.load('heating_logic')
        self.phy = self.load('phy_interface')
        self.leds.init()
        self.reader = types.SimpleNamespace(last_success=self.now,
                                            data={'input': 35.0, 'output': 35.0, 'return': 25.0})
        self.sensors.environment_sensors.append(self.reader)

    def automatic(self):
        self.logic.set_enabled(True)

    def test_startup_enables_logic_and_waits_for_sensors(self):
        self.logic.init()
        self.assertEqual(len(self.leds.relays), 1)
        self.assertEqual(self.leds.relays[0].output.number, 26)
        self.assertEqual(self.leds.relays[0].output.initial, 0)
        self.assertTrue(self.logic.logic_enabled)
        self.reader.data = {}
        self.logic.check()
        self.assertFalse(self.logic.get_pump())
        with self.assertRaises(ValueError):
            self.leds.relays[0].set_state(1)
        self.reader.data = {'input': 35, 'output': 35}
        self.logic.check()
        self.assertTrue(self.logic.get_pump())

    def test_linux_address_conversion_and_all_three_roles(self):
        # Synthetic ROM fixtures: the final byte is irrelevant to ID conversion.
        fixtures = [('28ff8b3084160500', '28-051684308bff', 'input'),
                    ('28ff303384160500', '28-0516843330ff', 'output'),
                    ('28ff4c3484160500', '28-051684344cff', 'return')]
        for raw, address, role in fixtures:
            self.assertEqual(self.sensors.linux_address(bytes.fromhex(raw)), address)
            self.assertEqual(self.sensors.alias[address], role)
        with self.assertRaises(ValueError):
            self.sensors.linux_address(b'bad')

    def test_original_thresholds_and_boundaries(self):
        self.automatic()
        for inlet, outlet, expected in ((28.9, 38, False), (29, 38, True),
                                         (70, 37, True), (70, 38.1, False),
                                         (85, 38, True)):
            self.reader.data.update(input=inlet, output=outlet)
            self.logic.check()
            self.assertEqual(self.logic.get_pump(), expected, (inlet, outlet))
            self.assertTrue(self.logic.logic_enabled)

    def test_return_is_informational(self):
        del self.reader.data['return']
        self.automatic()
        self.assertTrue(self.logic.get_pump())

    def test_pump_has_no_heating_duty_cycle(self):
        self.automatic()
        for seconds in (3, 10, 57, 60, 300):
            self.now += seconds * 1000
            self.reader.last_success = self.now
            self.logic.check()
            self.assertTrue(self.logic.get_pump())

    def test_manual_mode_ignores_sensors_and_thresholds(self):
        self.automatic()
        with self.assertRaises(ValueError):
            self.logic.set_pump(False)
        self.logic.set_enabled(False)
        self.assertFalse(self.logic.get_pump())
        self.reader.data['input'] = 10
        self.logic.set_pump(True)
        self.assertTrue(self.logic.get_pump())
        self.reader.data['output'] = 39
        self.logic.check()
        self.assertTrue(self.logic.get_pump())
        self.reader.data['output'] = None
        self.logic.check()
        self.assertTrue(self.logic.get_pump())
        self.reader.data['output'] = 35
        self.logic.check()
        self.assertTrue(self.logic.get_pump())
        self.logic.set_pump(False)
        self.assertFalse(self.logic.get_pump())

    def test_manual_mode_never_reads_sensors(self):
        self.logic.set_enabled(False)
        def unexpected_read(name):
            raise AssertionError('Manual control must not read sensors')
        self.sensors.get_temperature = unexpected_read
        self.logic.set_pump(True)
        self.logic.check()
        self.assertTrue(self.logic.get_pump())
        self.logic.set_pump(False)
        self.assertFalse(self.logic.get_pump())

    def test_switching_manual_to_logic_applies_sensor_checks(self):
        self.reader.data = {}
        self.logic.set_enabled(False)
        self.logic.set_pump(True)
        self.assertTrue(self.logic.get_pump())
        self.logic.set_enabled(True)
        self.assertFalse(self.logic.get_pump())

    def test_manual_update_pause_still_applies(self):
        self.logic.set_enabled(False)
        self.logic.set_pump(True)
        sys.modules['app_update']._trial = True
        self.logic.check()
        self.assertFalse(self.logic.get_pump())
        with self.assertRaises(ValueError):
            self.logic.set_pump(True)

    def test_missing_stale_and_invalid_critical_sensors(self):
        self.logic.set_enabled(True)
        for name in ('input', 'output'):
            for value in (None, float('nan'), float('inf'), -127, 126):
                self.reader.data = {'input': 35, 'output': 35, name: value}
                self.logic.check()
                self.assertFalse(self.logic.get_pump())
        self.reader.data = {'input': 35, 'output': 35}
        self.automatic()
        self.now += 31000
        self.logic.check()
        self.assertTrue(self.logic.logic_enabled)
        self.assertFalse(self.logic.get_pump())
        self.reader.last_success = self.now
        self.logic.check()
        self.assertTrue(self.logic.get_pump())

    def test_mqtt_disconnect_does_not_stop_local_control(self):
        self.automatic()
        sys.modules['mqtt'].is_connected = lambda: False
        self.logic.check()
        self.assertTrue(self.logic.logic_enabled)
        self.assertTrue(self.logic.get_pump())
        sys.modules['mqtt'].is_connected = lambda: True
        self.logic.check()
        self.assertTrue(self.logic.get_pump())

    def test_trial_and_upload_pause_control(self):
        sys.modules['app_update']._trial = True
        self.logic.set_enabled(True)
        self.assertFalse(self.logic.get_pump())
        self.assertTrue(self.logic.logic_enabled)
        sys.modules['app_update']._trial = False
        sys.modules['app_update'].upload_status = lambda: {'id': 'test'}
        self.logic.check()
        self.assertFalse(self.logic.get_pump())
        sys.modules['app_update'].upload_status = lambda: None
        self.logic.check()
        self.assertTrue(self.logic.get_pump())

    def test_update_stop_switches_output_off(self):
        self.automatic()
        self.logic.stop('Update requested')
        self.assertFalse(self.logic.logic_enabled)
        self.assertEqual(self.leds.relays[0].output.value(), 0)

    def test_invalid_limits_and_commands_rejected(self):
        for value in (float('nan'), float('inf'), -100, 200):
            with self.assertRaises(ValueError):
                self.logic.set_output_limit(value)
        self.assertEqual(self.logic.output_limit, 38.0)
        for path, data in (('pump', '2'), ('heating_logic', '-1'),
                           ('temperature_input_limit', 'bad')):
            with self.assertRaises(ValueError):
                self.phy.on_data_received(types.SimpleNamespace(path=path, data=data))
        self.logic.set_enabled(False)
        self.phy.on_data_received(types.SimpleNamespace(path='pump', data='1'))
        self.assertTrue(self.logic.get_pump())
        self.phy.on_data_received(types.SimpleNamespace(path='heating_logic', data='0'))
        self.assertFalse(self.logic.get_pump())

    def test_logic_switch_is_independent_of_actual_pump_state(self):
        messages = {}
        self.logic.register_advertise_state_callback(lambda path, value: messages.update({path: value}))
        self.reader.data['input'] = 20
        self.phy.on_data_received(types.SimpleNamespace(path='heating_logic', data='1'))
        self.assertTrue(self.logic.logic_enabled)
        self.assertFalse(self.logic.get_pump())
        self.assertEqual(messages['heating_logic'], '1')
        self.assertEqual(messages['pump'], '0')
        with self.assertRaises(ValueError):
            self.phy.on_data_received(types.SimpleNamespace(path='pump', data='1'))
        self.phy.on_data_received(types.SimpleNamespace(path='heating_logic', data='0'))
        self.phy.on_data_received(types.SimpleNamespace(path='pump', data='1'))
        self.assertFalse(self.logic.logic_enabled)
        self.assertTrue(self.logic.get_pump())
        self.assertEqual(messages['heating_logic'], '0')
        self.assertEqual(messages['pump'], '1')
        self.assertNotIn('armed', self.logic.get_status())
        for old in ('control/armed', 'auto_logic', 'automatic', 'r/heating', 'temperature_return_limit'):
            self.assertNotIn(old, messages)
            for value in ('0', '1', 'request'):
                with self.assertRaises(ValueError):
                    self.phy.on_data_received(types.SimpleNamespace(path=old, data=value))

    def test_return_read_error_does_not_invalidate_input_output(self):
        reader = self.sensors.DsTempReader(22, 'DSTEMP')
        roms = [bytes.fromhex(raw) for raw in ('28ff8b3084160500', '28ff303384160500', '28ff4c3484160500')]
        def read(rom):
            if rom == roms[2]:
                raise OSError('return probe failure')
            return 35.0
        reader.ds_sensor = types.SimpleNamespace(scan=lambda: roms,
                                                 convert_temp=lambda: None,
                                                 read_temp=read)
        self.sensors.environment_sensors[:] = [reader]
        async def conversion_wait(milliseconds):
            pass
        with patch.object(asyncio, 'sleep_ms', conversion_wait, create=True):
            asyncio.run(reader.action())
        self.assertEqual(self.sensors.get_temperature('input'), 35)
        self.assertEqual(self.sensors.get_temperature('output'), 35)
        self.assertIsNone(self.sensors.get_temperature('return'))
        self.assertIn('return probe failure', reader.error_msg)
        self.automatic()
        self.assertTrue(self.logic.get_pump())

    def test_previous_readings_remain_valid_during_conversion(self):
        reader = self.sensors.DsTempReader(22, 'DSTEMP')
        reader.data = {'input': 35, 'output': 35}
        reader.last_success = self.now
        rom = bytes.fromhex('28ff8b3084160500')
        reader.ds_sensor = types.SimpleNamespace(scan=lambda: [rom],
                                                 convert_temp=lambda: None,
                                                 read_temp=lambda rom: 36.0)
        self.sensors.environment_sensors[:] = [reader]
        async def conversion_wait(milliseconds):
            self.assertEqual(self.sensors.get_temperature('input'), 35.0)
        with patch.object(asyncio, 'sleep_ms', conversion_wait, create=True):
            asyncio.run(reader.action())
        self.assertEqual(self.sensors.get_temperature('input'), 36)
        self.assertIsNone(self.sensors.get_temperature('output'))


if __name__ == '__main__':
    unittest.main()
