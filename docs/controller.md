# Fermenter controller: development configuration

## Runtime

`application.py` is the update entry point. Its async `main()` runs the controller
tasks from `runner.control_main()` alongside the stable networking console.
Controller task failures disarm outputs and propagate to the update runtime;
application trials then roll back. The root-level `runner.run()` remains a legacy
entry point for a configuration without selected application slots.

The current profile in `src/app_config.py` is for the bare Pico confirmed by the
operator. `DISPLAY_ENABLED` and `BUTTONS_ENABLED` are false. Sensor scanning and
the control tasks run, but absent sensors prevent arming. This is expected:
`dstemp/error` reports `No DS18B20 sensors found`.

## Wiring assumptions

These are the existing project's assignments, not verified wiring for a physical
controller:

| Function | GPIO | Configuration |
| --- | --- | --- |
| Heating relay | GP26 | Active-low; high is off |
| Cooling relay | GP27 | Active-low; high is off |
| DS18B20 OneWire bus | GP22 | Requires correctly powered sensors and pull-up |
| Optional display/buttons | See `common_pins.py` | Disabled in the current profile |

The local, Git-ignored credentials set `safe_output_levels = ((26, 1), (27, 1))`.
The stable startup code applies these levels before starting networking. The
relay drivers also set the off level in the output-pin constructor. The example
credentials leave this list empty until wiring and polarity have been verified.
GPIOs may be inputs during reset; external pull-ups and relay-board behavior must
be checked before connecting loads. Software alone cannot guarantee reset safety.

## Behavior changes from the original application

- Startup is disarmed and automatic control is stopped.
- The default target is 20 C. It does not activate control by itself.
- Arming requires MQTT connectivity, a valid recent `liquid` temperature, and no
  update transfer, pending activation, or trial.
- Control disarms when MQTT reports disconnection or the liquid reading becomes
  missing, invalid, or older than 30 seconds. The safety task checks every 250 ms;
  network failure detection still depends on the MQTT client's timeout behavior.
- Sensor failures clear old readings. Valid readings remain usable during the
  next sensor conversion until replaced or aged out.
- Heating and cooling cannot be on together through the application relay API.
  Switching manual modes stops the opposing mode. Direct relay commands stop
  automatic cycling before applying the requested state.
- Updates, reboots, application failures, and explicit disarming turn both
  outputs off. Automatic rearming after reconnection or reboot is disabled.
- Invalid MQTT command values are reported on `<device>/out/error`, without
  killing the command-processing task. Retained control commands are ignored.
- Heating/cooling on-times must be 1..86400 seconds; off-times must be
  0..86400 seconds. An off-time of zero retains the original continuous-on
  behavior while that mode is active.

The temperature acceptance range is the original application's exclusive
`-5 < temperature < 50` C range. This rejects NaN, infinities, and common DS18B20
error/startup values. It is not a calibrated process limit or independent
overtemperature cutoff. Configure limits for the actual installation before use.

## MQTT commands

Start the host client:

```sh
.venv/bin/python mqtt_client.py --interactive
```

Read-only checks work on the bare board:

```text
request version
request control/status
request dstemp
request r/heating
request r/cooling
```

After real sensors and equipment are validated, normal operation uses:

```text
pub auto_target_temperature 20
pub control/armed 1
pub auto_logic 1
```

Stop and disarm with:

```text
pub control/armed 0
```

On the bare board, the arming command is rejected because the liquid sensor is
absent. Configuration commands currently change RAM values; a reboot restores
the defaults packaged with the application.

Map actual DS18B20 ROM addresses to `liquid` and optionally `air` in
`app_config.SENSOR_ALIASES`. Historical mappings in `sensors.py` remain available.
The default polling interval is 10 seconds. Requested polling intervals must
remain within 1–20 seconds so they fit the 30-second freshness limit.

## Physical validation still required

The available hardware is a bare Pico. GPIO logic levels and simulated sensor
loss have been tested, but the following cannot be verified without equipment:

1. Relay input polarity, voltage compatibility, isolation, contact rating, and
   off behavior during power-up, reset, and loss of Pico power.
2. DS18B20 wiring, real ROM identification, accuracy, placement, disconnects,
   intermittent readings, and any separate overtemperature sensor.
3. Heater cutoff hardware and independent temperature protection.
4. Cooling equipment's required minimum off-time and compressor anti-short-cycle
   protection. The inherited control timing is not validated for a compressor.
5. Real load switching, sustained thermal behavior, watchdog reset behavior,
   mains interruption, and power loss during filesystem writes.

Test initially with loads disconnected, then use an appropriately protected
installation. This software has not been validated for unattended heating.

## Open development console

The console intentionally allows arbitrary Python, including direct GPIO access.
Such code can bypass these application interlocks, write files, or hang the event
loop. Normal accepted boots have no watchdog; trial boots enable the 8-second
watchdog. A software safety task cannot act while the interpreter is blocked.
Keep external reset access and independent hardware protection when experimenting.
