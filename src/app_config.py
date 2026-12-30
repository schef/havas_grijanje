"""Heating-pump profile. Current development target is a bare Pico."""
DISPLAY_ENABLED = False
BUTTONS_ENABLED = False
MAX_TEMPERATURE_AGE_MS = 30000

INPUT_LIMIT = 29.0
OUTPUT_LIMIT = 38.0

# Linux OneWire identifiers from rpi_remote_mqtt/rpi_peripherals_grijanje.py.
# sensors.py converts scanned ROM bytes to this format; no CRC is guessed.
SENSOR_ALIASES = {
    '28-051684308bff': 'input',
    '28-0516843330ff': 'output',
    '28-051684344cff': 'return',
}
