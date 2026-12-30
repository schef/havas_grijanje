"""One circulation pump: automatic/manual control and fault handling."""
import asyncio
import json
import common_pins
import leds
import sensors
import app_config

armed = False
logic_enabled = False
manual_request = False
input_limit = app_config.INPUT_LIMIT
output_limit = app_config.OUTPUT_LIMIT
reason = 'Startup: explicit arming required'
_callback = None
_last_state = None


def get_pump():
    return bool(leds.get_state_by_name(common_pins.HEATING.name))


def _write_pump(enabled):
    relay = leds.get_led_by_name(common_pins.HEATING.name)
    if relay is not None and bool(relay.state) != bool(enabled):
        relay.set_state(int(enabled))


def _conditions():
    import mqtt
    import app_update
    if not mqtt.is_connected():
        raise ValueError('MQTT disconnected')
    if app_update._trial or app_update._load().get('pending') or app_update.upload_status():
        raise ValueError('Update transfer or trial in progress')
    inlet = sensors.get_temperature('input')
    outlet = sensors.get_temperature('output')
    if inlet is None or outlet is None:
        raise ValueError('Input/output temperature missing, invalid, or stale')
    return inlet, outlet


def require_on():
    """Guard the low-level relay API as well as normal control commands."""
    if not armed:
        raise ValueError('Control is disarmed: ' + reason)
    _, outlet = _conditions()
    if outlet > output_limit:
        raise ValueError('Output temperature above limit')


def get_status():
    return {'armed': armed, 'heating_logic': logic_enabled, 'pump': get_pump(),
            'input_limit': input_limit, 'output_limit': output_limit,
            'reason': reason}


def register_advertise_state_callback(callback):
    global _callback
    _callback = callback


def advertise(force=False):
    global _last_state
    state = get_status()
    if not force and state == _last_state:
        return
    _last_state = state
    if _callback is not None:
        values = {
            'control/armed': int(armed), 'control/status': json.dumps(state),
            'pump': int(state['pump']),
            'heating_logic': int(logic_enabled),
            'temperature_input_limit': input_limit,
            'temperature_output_limit': output_limit,
        }
        for path, value in values.items():
            _callback(path, str(value))


def stop(message='Disarmed by operator'):
    global armed, logic_enabled, manual_request, reason
    armed = logic_enabled = manual_request = False
    reason = message
    _write_pump(False)
    advertise()


def set_armed(enabled):
    global armed
    if not enabled:
        stop()
        return
    _conditions()
    armed = True
    check()


def set_enabled(enabled):
    global logic_enabled, manual_request
    if enabled:
        if not armed:
            raise ValueError('Arm control before enabling heating_logic')
        _conditions()
    logic_enabled = bool(enabled)
    manual_request = False
    check()


def set_pump(enabled):
    global manual_request
    if logic_enabled:
        raise ValueError('Set heating_logic to 0 before a manual pump command')
    if enabled:
        require_on()
    manual_request = bool(enabled)
    check()


def _validate_limit(value):
    if not isinstance(value, (int, float)) or not -55.0 <= value <= 125.0:
        raise ValueError('Temperature limit must be finite and within -55..125 C')
    return float(value)


def set_input_limit(value):
    global input_limit
    input_limit = _validate_limit(value)
    check()


def set_output_limit(value):
    global output_limit
    output_limit = _validate_limit(value)
    check()


def check():
    global reason, manual_request
    if not armed:
        _write_pump(False)
        advertise()
        return
    try:
        inlet, outlet = _conditions()
    except Exception as exc:
        stop(str(exc))
        return
    if outlet > output_limit:
        desired = False
        manual_request = False
        reason = 'Output temperature above limit'
    elif logic_enabled:
        desired = inlet >= input_limit
        reason = 'Automatic: pump on' if desired else 'Waiting for warm input'
    else:
        desired = manual_request
        reason = 'Manual: pump on' if desired else 'Manual: pump off'
    _write_pump(desired)
    advertise()


def init():
    stop('Startup: explicit arming required')


async def loop():
    while True:
        check()
        await asyncio.sleep_ms(250)
