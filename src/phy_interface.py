"""MQTT command adapter; all pump decisions live in heating_logic."""
import heating_logic

advertise_state_callback = None


def register_advertise_state_callback(callback):
    global advertise_state_callback
    advertise_state_callback = callback


def advertise_state(path, value):
    if advertise_state_callback is not None:
        advertise_state_callback(path, value)


def on_data_received(thing):
    setters = {
        'control/armed': heating_logic.set_armed,
        'pump': heating_logic.set_pump,
        'heating_logic': heating_logic.set_enabled,
    }
    limits = {
        'temperature_input_limit': heating_logic.set_input_limit,
        'temperature_output_limit': heating_logic.set_output_limit,
    }
    if thing.path not in setters and thing.path not in limits and thing.path != 'control/status':
        raise ValueError('Unknown control topic')
    if thing.data == 'request':
        heating_logic.advertise(force=True)
        return
    if thing.path in setters:
        if thing.data not in ('0', '1'):
            raise ValueError('Expected 0 or 1')
        setters[thing.path](thing.data == '1')
    elif thing.path in limits:
        limits[thing.path](float(thing.data))
    else:
        raise ValueError('This topic is read-only')


def init():
    heating_logic.register_advertise_state_callback(advertise_state)
