"""Read-only console experiment; executed in Pico RAM."""
import sys
import gc

print('MicroPython:', sys.version)
print('Free memory:', gc.mem_free())
console_probe_value = 42
print('Inspect console_probe_value with the next eval command.')
