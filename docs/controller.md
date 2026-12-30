# Heating pump controller

This is the `grijanje` logic from `rpi_remote_mqtt`, adapted within the existing
MicroPython project structure. The development board has no external sensors,
relay module, or pump connected.

## Structure

- `sensors.py`: OneWire acquisition, sensor identities, validity, and freshness.
- `heating_logic.py`: automatic/manual mode, limits, arming, fault handling,
  pump demand, status, and a single 250 ms control loop.
- `leds.py`: GPIO access. Normal pump-on operations also invoke the guard in
  `heating_logic.py`.
- `phy_interface.py`: translates MQTT commands to heating functions.
- `things.py`: topic definitions and message dispatch.
- `runner.py`: starts sensors, heating, heartbeat, and command processing.
- `application.py`: update entry point; shutdown/update hooks call
  `heating_logic.stop()`.

`auto_logic.py`, `control_safety.py`, and `cooling_logic.py` have been removed.
The old heating pulse cycle is gone: pump demand is continuous until the control
conditions change. Networking, the Python console, and the updater are unchanged.

## Sensors

The configured Linux OneWire identifiers come from the original heating project:

| Role | Address | Purpose |
| --- | --- | --- |
| Input | `28-051684308bff` | Main hot-water supply before mixing |
| Output | `28-0516843330ff` | Mixed supply going upstairs |
| Return | `28-051684344cff` | Informational return-water temperature |

`sensors.linux_address()` converts a scanned eight-byte ROM to the Linux
family/serial representation. The six serial bytes are reversed for Linux's
printed identifier; the ROM's CRC is omitted from that identifier. No CRC byte
is invented, and discovery order does not select sensor roles.

The bus remains on GP22. Polling is every 10 seconds, with a 30-second freshness
limit. Valid readings remain usable during the next conversion. A failed probe
loses its previous reading; a failed return probe leaves valid input/output
readings usable. A shared bus failure can still invalidate all three.

Temperature values must be finite and within the DS18B20 range of -55..125 C.
The old fermenter 50 C ceiling has been removed. This range checks data validity;
the output-temperature limit separately controls the pump.

## Pump wiring

The existing heating GPIO, GP26, now controls one pump. The old Linux heating
project specified an active-high relay, so the development configuration is:

```python
pump_active_low = False
safe_output_levels = ((26, 0),)
```

These settings live in the Git-ignored `credentials.py`. GP26 low is off and
high is on. The stable startup applies the off level before networking, and the
application initializes the output with that same level. GP27 is unused.

Verify the actual relay board's polarity and 3.3 V compatibility before attaching
it. If polarity changes, update both `pump_active_low` and `safe_output_levels`.
Pins can be inputs during reset; external pull resistors and relay-board behavior
must make that state safe. The prior two-relay fermenter builds use different
polarity and must not be used as rollback images for installed heating hardware.

## Automatic and manual behavior

When armed and in automatic mode, the pump runs when:

```text
input >= temperature_input_limit   (default 29 C)
AND
output <= temperature_output_limit (default 38 C)
```

These preserve the original comparison boundaries. No new hysteresis has been
added. The pump can restart automatically when the temperatures return within
those conditions. Return temperature is reported but does not affect demand.
There is no return-temperature limit setting.

Manual pump commands require automatic mode to be disabled. Manual operation can
run below the input start threshold, but still requires valid input/output
readings and respects the output-temperature limit. If the output becomes too
hot during manual operation, the pump turns off and the manual request clears.
Cooling afterward does not restart that manual request.

For this first port, the development startup and network-failure policy remain:

- Start disarmed, automatic mode disabled, pump off.
- Require explicit arming after startup or a latched fault.
- Disarm on missing, stale, or invalid input/output readings, or when MQTT
  reports a disconnection. Return temperature is noncritical.
- Reject arming during an update transfer, pending activation, or trial.
- Stop/disarm for updates, reboot requests, and application task failures.

The video does not establish whether stopping this pump could compromise required
circulation through the heat source. The retained pump-off fault action and the
MQTT-loss policy need installation-specific review before unattended operation.
The original Linux application's automatic-at-boot behavior is not enabled yet.

## MQTT commands

Transport prefixes remain `<mac>/in/` and `<mac>/out/`; this port does not switch
to the Linux application's `<name>/input/` and `<name>/output/` prefixes.

```text
request version
request control/status
request temperature_input
request temperature_output
request temperature_return
request pump
pub temperature_input_limit 29
pub temperature_output_limit 38
pub control/armed 1
pub heating_logic 1
```

The bare board rejects arming because the required sensors are absent. After
hardware validation, manual operation uses:

```text
pub heating_logic 0
pub pump 1
pub pump 0
pub control/armed 0
```

`heating_logic` is the mode switch: `1` enables sensor-driven pump control and
`0` selects manual control. `pump` reports the actual output state and accepts
manual on/off commands only while `heating_logic` is `0`. Disabling the logic
first switches the pump off; a subsequent `pump 1` requests manual operation.
Arming, sensor-validity checks, and output-temperature protection remain active.

There are no compatibility aliases. `automatic`, `auto_logic`, `r/heating`,
`temperature_return_limit`, cooling topics, heating cycle timeouts, the single
fermenter target temperature, `air`, and `liquid` have been removed. `dstemp`,
`dstemp/error` and `heartbeat` remain available. `control/status`
contains `heating_logic` and `pump` as separate booleans.

Invalid commands are reported on `error`. Temperature topics are read-only;
experiments can use the unrestricted Python console. Settings currently live in
RAM and reset to the packaged defaults after reboot. Restart an already-running
desktop client to refresh topic completion after this port.

## Validation boundaries

Unit tests cover the three identifier mappings, exact threshold boundaries,
continuous pump demand, manual limits, invalid/stale readings, noncritical return
failure, MQTT loss, and update interlocks. Bare-board tests use simulated readings
and GPIO-level checks. Real sensor identity, sensor accuracy, pump/relay wiring,
heat-source circulation requirements, power interruptions, and independent
overtemperature protection require the physical installation.

The Python console deliberately allows arbitrary code and direct GPIO access.
It can bypass these checks or block the event loop. Normal accepted boots have
no watchdog; trial boots use the existing 8-second watchdog. Keep independent
hardware protection and external reset access while experimenting.

## Verified development deployment

On December 30, 2026, `grijanje-dev-1` was uploaded over MQTT, trial-booted,
confirmed, and rebooted. Both application slots contain this same tested heating
build so rollback cannot select the prior two-output fermenter controller.

All 28 host unit tests passed. Live bare-board tests verified:

- Disarmed startup with one active-high output held low/off.
- Exact 29 C input and 38 C output boundaries, including input readings above
  50 C and an absent return reading, using temporary simulated temperatures.
- Rejection of manual commands in automatic mode, manual output-temperature
  protection, and critical-sensor fault shutdown.
- Malformed MQTT value rejection with command processing still running.
- OneWire identifier conversion on MicroPython using synthetic ROM fixtures.
- Matching hashes for the stable runtime/configuration and all 20 application
  files in both slots.

Simulation was removed by reboot. Final state: active slot `a`, rollback slot
`b`, both `grijanje-dev-1`; disarmed, automatic disabled, pump off, GP26 low,
no pending trial or transfer, and no active watchdog. Real probes are not attached.

The subsequent `grijanje-dev-2` cleanup removes compatibility topics and makes
`heating_logic` the sensor-control switch. Both slots and the root application
copies now contain that version. Live bare-board tests verified sensor-driven
operation, manual pump on/off with logic disabled, and separate mode/output
status. Simulation was cleared and the real sensor reader restored. Final state
is disarmed, `heating_logic=0`, `pump=0`, and GP26 low. The host suite now has
29 passing tests. The bundle builder is `tools/build_application.py`.

## Onboard LED indicator

`grijanje-dev-3` adds a repeating five-second status cycle. Each blink is
100 ms on and 400 ms off; the LED remains off for the rest of the cycle.
The status is sampled at the beginning of each cycle, in this priority order:

| Blinks | Condition |
| --- | --- |
| 2 | Wi-Fi disconnected |
| 3 | MQTT disconnected |
| 4 | Input/output sensor missing, invalid, or stale |
| 5 | Control disarmed |
| 1 | Connections and required sensors healthy, control armed |

The return sensor remains informational. One blink does not mean the pump must
be running: waiting for warm input or manual pump-off are normal states.
`test/led` was removed so manual LED commands cannot conflict with the indicator.
Blink transitions do not generate MQTT messages. The existing minute heartbeat
is unchanged. Timing uses cooperative asyncio scheduling and may be delayed by
blocking code; the LED is not an independent hardware watchdog.

All 32 host tests passed, including every blink count and fault priority. On the
bare Pico, measured pulses were approximately 100 ms, spaced 500 ms apart, with
four blinks per five-second cycle because probes are absent. `grijanje-dev-3`
is accepted in slot `b`; `grijanje-dev-2` remains in slot `a` for rollback.
Control remains disarmed and the pump off.
