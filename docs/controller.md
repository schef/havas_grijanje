# Heating pump controller

The `grijanje` application uses the existing MicroPython structure, networking,
console, and recoverable updater. `heating_logic.py` contains all pump decisions
and fault handling. `sensors.py` acquires temperatures; `leds.py` operates GPIO;
`phy_interface.py` and `things.py` handle commands; `runner.py` starts the tasks.

## Sensors and output

| Role | Linux OneWire identifier |
| --- | --- |
| Input, before mixing | `28-051684308bff` |
| Output, mixed supply upstairs | `28-0516843330ff` |
| Return, informational | `28-051684344cff` |

The OneWire bus uses GP22. `sensors.linux_address()` converts scanned ROMs to
these identifiers by reversing the six serial bytes and omitting the CRC byte.
Roles are independent of discovery order. Physical probe identities remain to
be verified on the installation.

Polling is every 10 seconds, with a 30-second freshness limit. Finite readings
within the DS18B20 range (-55..125 C) are accepted. Failed reads clear the affected
reading; a failed return probe does not prevent pump operation. A shared bus
failure can invalidate all readings. Previous valid readings remain available
during conversion until replaced or stale.

The pump uses GP26, active-high; GP27 is unused. Local `credentials.py` contains:

```python
pump_active_low = False
safe_output_levels = ((26, 0),)
```

Verify relay polarity and 3.3 V compatibility before connection. If polarity
changes, update both settings. External circuitry must make reset/input pin
states safe. The bare Pico has no pump or relay connected.

## Operation from grijanje-dev-5

There is no `control/armed` topic, arming state, or manual arming step.
Startup enables `heating_logic`, initially holding the pump off until required
sensor readings are valid. In sensor-driven mode the pump runs when:

```text
input >= temperature_input_limit   (default 29 C)
AND
output <= temperature_output_limit (default 38 C)
```

There is no hysteresis or duty cycle. Return temperature does not control demand.
With `heating_logic=0`, `pump` accepts manual commands. Manual operation ignores
sensor readings, sensor faults, and both temperature thresholds. Switching
to manual mode first turns the pump off; send `pump 1` to start it manually.

In sensor-driven mode, missing, invalid, or stale required readings turn the pump off. Sensor-driven
mode remains selected and automatically recovers when valid readings return.
In manual mode, sensor failures do not stop the pump or clear manual demand.
Wi-Fi and MQTT availability do not gate pump operation. Local control continues
during connection failures.

Updates and trial boots still pause operation: upload, pending activation, and
trial state prevent pump-on. Trials now accept automatically when Wi-Fi and MQTT
connect, then reboot to clear the trial watchdog. Sensors and application errors
do not gate acceptance. Update/shutdown hooks stop demand. An accepted reboot
starts sensor-driven control again. Application-task failure stops demand.
There is no retained manual-on state across reboot; limits reset to packaged
defaults.

## MQTT

Prefixes remain `<device>/in/` and `<device>/out/`.

```text
request control/status
request heating_logic
request pump
request temperature_input
request temperature_output
request temperature_return
pub temperature_input_limit 29
pub temperature_output_limit 38
pub heating_logic 1
```

Manual control:

```text
pub heating_logic 0
pub pump 1
pub pump 0
```

The bare board accepts manual `pump 1` even without sensors. Temperature
topics are read-only; the unrestricted console remains available for experiments.
There are no compatibility aliases: `control/armed`, `automatic`, `auto_logic`,
`r/heating`, and `temperature_return_limit` are absent. `control/status` reports
mode, pump state, limits, and reason. `dstemp`, `dstemp/error`, and the minute
`heartbeat` remain available.

## LED indicator

Each five-second cycle contains the selected number of blinks, each 100 ms on
and 400 ms off, followed by darkness for the remainder. Status is sampled once
per cycle. Priority is Wi-Fi, MQTT, required sensors, manual mode, healthy logic.

| Blinks | Meaning |
| --- | --- |
| 1 | Connections and required sensors healthy; sensor-driven mode selected |
| 2 | Wi-Fi disconnected |
| 3 | MQTT disconnected |
| 4 | Input/output sensor missing, invalid, or stale |
| 5 | Manual mode selected |

Connectivity codes report connection health without stopping local pump control.
Sensor-fault LED codes remain diagnostic in manual mode and do not stop the pump.
The return sensor is informational. One blink does not imply the pump must run;
waiting for warm input is normal. Five blinks can mean manual pump on or off.
`test/led` is removed to avoid conflicting control. Blinks do not publish MQTT
messages. Cooperative scheduling can delay timing; this is not a hardware
watchdog.

## Validation and limitations

Host tests cover sensor identity conversion, exact temperature boundaries,
startup, automatic recovery, sensor-independent manual operation, operation without MQTT,
update pauses, LED priority, and blink timing. Hardware testing so far uses the
bare Pico with temporary simulated temperatures and GPIO checks. Real sensor
accuracy, relay wiring, power interruptions, and the heating installation still
need verification. Software range checks are not independent overtemperature
protection.

The console permits arbitrary code and direct GPIO access, including bypassing
normal checks and blocking the event loop. Accepted boots have no watchdog;
trial boots use the existing eight-second watchdog. Keep independent hardware
protection and reset access while experimenting.

Verified deployment: `grijanje-dev-6` accepted in slot `a`, with `grijanje-dev-5`
in slot `b` for rollback. Live tests verified automatic trial acceptance without
sensors or manual confirmation, the subsequent watchdog-clearing reboot, manual
pump commands without sensors, and sensor checks when switching back to logic.
The stable updater and MQTT module were updated over USB. A startup race in the
first trial caused rollback; the MQTT connection check now handles an
uninitialized client, and the repeated trial succeeded. Final state: heating
logic enabled, pump off, GP26 low, four LED blinks because probes are absent.

The subsequent `grijanje-dev-7` release supports per-slot Wi-Fi configuration
through the stable runtime. Control behavior is unchanged. See
[Wi-Fi updates](wifi-updates.md) for credential changes and rollback.
