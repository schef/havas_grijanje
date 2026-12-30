"""Control interlocks; unrestricted development code can bypass these checks."""
import asyncio
import json

armed = False
reason = 'Startup: explicit arming required'


def _check_conditions():
    import mqtt
    import sensors
    import app_update
    if not mqtt.is_connected():
        raise ValueError('MQTT disconnected')
    if app_update._trial or app_update._load().get('pending') or app_update.upload_status():
        raise ValueError('Update transfer or trial in progress')
    if sensors.get_temperature('liquid') is None:
        raise ValueError('Liquid temperature missing, invalid, or stale')


def require_on():
    if not armed:
        raise ValueError('Control is disarmed: ' + reason)
    _check_conditions()


def _advertise():
    import things
    for path, data in (('control/armed', str(int(armed))),
                       ('control/status', json.dumps({'armed': armed, 'reason': reason}))):
        thing = things.get_thing_from_path(path)
        if thing:
            thing.data = data
            thing.dirty_out = True


def arm():
    global armed, reason
    _check_conditions()
    armed = True
    reason = 'Armed by operator'
    _advertise()


def disarm(message='Disarmed by operator'):
    global armed, reason
    armed = False
    reason = message
    import auto_logic
    import leds
    auto_logic.stop()
    for relay in leds.relays:
        relay.set_state(0)
    _advertise()


def on_request(thing):
    if thing.data != 'request':
        if thing.path != 'control/armed' or thing.data not in ('0', '1'):
            raise ValueError('Use control/armed 0 or 1')
        if thing.data == '1':
            arm()
        else:
            disarm()
    _advertise()


def check():
    if armed:
        try:
            _check_conditions()
        except Exception as exc:
            disarm(str(exc))


async def loop():
    while True:
        check()
        await asyncio.sleep_ms(250)
