# MQTT test client

Run commands from the project root. The host client reads broker settings from
the Git-ignored `src/credentials.py`. Passwords are not passed on the command line.
TLS certificate and hostname validation use the host system trust store; use
`--ca-file src/mqtt_ca.pem` to select the same CA as the Pico.

## Setup

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-host.txt
```

## Broker test

```sh
.venv/bin/python mqtt_client.py --self-test
```

This publishes a unique, non-retained diagnostic message and receives it back
through the broker. It does not prove that the Pico is connected.

## Interactive commands

```sh
.venv/bin/python mqtt_client.py --interactive
```

The default device is `2CCF67D1D2BD`. Override it with `--device MAC_ADDRESS`.

```text
topics
request version
request dstemp
status
exec x = 21
eval x * 2
run examples/console_probe.py
clear
update status
request control/status
quit
```

`pub` accepts arbitrary topic suffixes and text or JSON payloads. Commands go to
`<device>/in/<suffix>`; the client monitors `<device>/#`. Messages use QoS 1 and
are never retained. Changing control settings affects equipment when the full
application is running; begin with read-only requests.

## Remote Python console

The Pico now implements `status`, `eval`, `exec`, and `clear` on
`<device>/in/dev/request`, with JSON replies on `<device>/out/dev/result`.
The host `run` command sends a local script using `exec`; it does not save that
script on the Pico. The namespace persists until cleared or reset.

Single commands work without opening the interactive prompt:

```sh
.venv/bin/python mqtt_client.py --status
.venv/bin/python mqtt_client.py --exec 'x = 21'
.venv/bin/python mqtt_client.py --eval 'x * 2'
.venv/bin/python mqtt_client.py --run examples/console_probe.py
```

In local credentials, `console_enabled = True` permits unrestricted Python
execution. With no selected application slot, `console_only = True` starts
networking and the console without the root-level controller. An installed slot
takes precedence. The development Pico now runs the migrated controller, so
`request version`, `request dstemp`, and `request control/status` are available.
It starts with heating logic enabled and keeps the pump off while required
sensors are missing on the bare board. The heating
port exposes `temperature_input`, `temperature_output`, `temperature_return`,
`pump`, and `heating_logic`; see [controller.md](controller.md) for mode commands.

Security and operational limits:

- Access to this console grants full device access. Use trusted broker accounts
  and topic permissions. TLS alone does not restrict which clients may publish.
- Requests expire after 60 seconds. Both host and device need correct clocks.
  The Pico synchronizes its clock before connecting to MQTT.
- Retained execution requests are discarded. The last 16 replies are cached
  for duplicate suppression within a boot. This is not durable exactly-once
  execution; never automatically retry a timed-out side-effecting operation.
- Source is limited to 8192 bytes and captured output to 4096 characters.
  Only calls to the supplied console `print` function are captured; imported
  modules may still print to USB. Error replies include the exception type and
  message, without a full traceback.
- The queue holds eight requests. Oversized messages and queue overflow are
  discarded; the client times out. Large expressions may exhaust RAM despite
  the output limit because results are computed before truncation.
- Execution is synchronous. Infinite loops and blocking calls stop MQTT and
  other cooperative tasks. There is no remote interrupt mechanism. Normal
  development boots have no watchdog; application trial boots enable one.
- Clearing the namespace does not undo hardware changes, filesystem writes,
  imported-module mutations, or tasks started by experimental code.
- Allow startup time before sending commands. A host timeout means execution
  status is unknown; inspect the device before repeating a hardware action.

## Updates

Python application updates support chunked MQTT uploads and optional HTTPS
downloads, two application directories, trial startup, confirmation, and rollback. See
[application-updates.md](application-updates.md) for the application format,
commands, safety limits, and hosting requirements. Updating the MicroPython
runtime itself is outside this updater's scope.
