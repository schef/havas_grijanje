import asyncio
import common
import common_pins
import machine, onewire, ds18x20
import app_config

environment_sensors = []
realtime_sensors = []
on_state_change_cb = None

alias = app_config.SENSOR_ALIASES


def linux_address(rom):
    """Convert family + little-endian serial + CRC to Linux's family-serial ID."""
    if len(rom) != 8:
        raise ValueError('Expected an eight-byte OneWire ROM')
    return '%02x-%s' % (rom[0], ''.join('%02x' % byte for byte in reversed(rom[1:7])))

class DsTempReader:
    def __init__(self, ds_pin, alias):
        self.ds_pin = ds_pin
        self.alias = alias
        self.ds_sensor = ds18x20.DS18X20(onewire.OneWire(machine.Pin(self.ds_pin)))
        self.dirty = False
        self.data = {}
        self.error_msg = None
        self.timestamp = None
        self.timeout = 10 * 1000
        self.last_success = None

    def get_name(self, rom):
        return linux_address(rom)

    async def action(self):
        self.dirty = True
        try:
            roms = self.ds_sensor.scan()
            if not roms:
                self.data = {}
                self.last_success = None
                self.error_msg = 'No DS18B20 sensors found'
                return
            self.ds_sensor.convert_temp()
            await asyncio.sleep_ms(750)
            readings = {}
            errors = []
            for rom in roms:
                name = self.get_name(rom)
                try:
                    temp = self.ds_sensor.read_temp(rom)
                    if not isinstance(temp, (int, float)) or not -55.0 <= temp <= 125.0:
                        raise ValueError('Reading outside DS18B20 range')
                    readings[alias.get(name, name)] = temp
                except Exception as exc:
                    errors.append('%s: %s' % (name, exc))
            self.data = readings
            self.last_success = common.get_millis() if readings else None
            self.error_msg = '; '.join(errors) if errors else None
        except Exception as e:
            self.data = {}
            self.last_success = None
            print("[SENSORS]: ERROR @ %s read with %s" % (self.alias, e))
            self.error_msg = str(e)

    def get_temperature(self):
        return self.data

def register_on_state_change_callback(cb):
    global on_state_change_cb
    print("[SENSORS]: register on state change cb")
    on_state_change_cb = cb

def init():
    print("[SENSORS]: init")
    global environment_sensors, realtime_sensors
    environment_sensors.clear()
    realtime_sensors.clear()
    environment_sensors.append(DsTempReader(common_pins.ONEWIRE.id, alias="DSTEMP"))


def get_temperature(name):
    for sensor in environment_sensors:
        if sensor.last_success is None or common.millis_passed(sensor.last_success) > app_config.MAX_TEMPERATURE_AGE_MS:
            continue
        value = sensor.data.get(name)
        if isinstance(value, (int, float)) and -55.0 <= value <= 125.0:
            return value
    return None

async def environment_sensors_action():
    print("[SENSORS]: environment_sensors_action")
    while True:
        for sensor in environment_sensors:
            if sensor.timestamp is None or common.millis_passed(sensor.timestamp) >= sensor.timeout:
                sensor.timestamp = common.get_millis()
                await sensor.action()
                if sensor.dirty:
                    sensor.dirty = False
                    if on_state_change_cb is not None:
                        if sensor.alias == "DSTEMP":
                            for name in ('input', 'output', 'return'):
                                on_state_change_cb('temperature_' + name, sensor.data.get(name))
                            on_state_change_cb(sensor.alias, sensor.data)
                        else:
                            on_state_change_cb(sensor.alias, sensor.data)

            if sensor.error_msg is not None:
                if on_state_change_cb is not None:
                    on_state_change_cb(f"{sensor.alias}_ERROR", sensor.error_msg)
                sensor.error_msg = None
            await asyncio.sleep_ms(50)

async def realtime_sensors_action():
    print("[SENSORS]: realtime_sensors_action")
    while True:
        for sensor in realtime_sensors:
            sensor.action()
            if sensor.dirty:
                sensor.dirty = False
                if on_state_change_cb is not None:
                    on_state_change_cb(sensor.alias, sensor.data)
        await asyncio.sleep_ms(0)

def on_data_request(thing):
    print("[SENSORS]: on_data_request[%s][%s]" % (thing.alias, thing.data))
    for sensor in environment_sensors:
        if sensor.alias == thing.alias or thing.path in ('temperature_input', 'temperature_output', 'temperature_return', 'dstemp/error'):
            if thing.data == "request":
                print(f"[SENSORS]: request {sensor.alias} data")
                sensor.timestamp = None
            elif thing.path == 'dstemp' and thing.data.startswith('timeout '):
                timeout = int(thing.data.split(' ')[1])
                if not 1000 <= timeout <= 20000:
                    raise ValueError('Sensor interval must be 1000..20000 ms')
                sensor.timeout = timeout
            else:
                raise ValueError('Temperature topics are read-only; use the development console for simulation')

def test_print(alias, data):
    print("[SENSORS]: CB -- alias[%s], data[%s]" % (alias, data))

async def test_add_tasks():
    print("[SENSORS]: test_add_tasks")
    tasks = []
    tasks.append(asyncio.create_task(realtime_sensors_action()))
    tasks.append(asyncio.create_task(environment_sensors_action()))
    for task in tasks:
        await task
        print("[SENSORS]: Error: loop task finished!")

def test_start():
    print("[SENSORS]: test_start")
    init()
    register_on_state_change_callback(test_print)
    asyncio.run(test_add_tasks())
