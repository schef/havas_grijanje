"""Application hardware profile. Current development target is a bare Pico."""
DISPLAY_ENABLED = False
BUTTONS_ENABLED = False
MAX_TEMPERATURE_AGE_MS = 30000

# Add actual DS18B20 ROM addresses here when attaching sensors.
# Example: {'0123456789abcdef': 'liquid'}
SENSOR_ALIASES = {}
