# havas_grijanje

MicroPython experiments and heating-controller development on Raspberry Pi Pico 2 W.

- [MQTT console and testing](docs/mqtt-testing.md)
- [Python application updates over MQTT or HTTPS](docs/application-updates.md)
- [Per-slot Wi-Fi settings and credential updates](docs/wifi-updates.md)
- [MQTT reconnect fix and validation](docs/mqtt-reconnect.md)
- [Controller configuration and hardware validation](docs/controller.md)

Local credentials belong in `src/credentials.py` (Git-ignored). Start from
`src/credentials.py.example` when configuring another device.

The heating application runs alongside the stable MQTT console and starts
with sensor-driven control enabled. All pump control and fault handling live in `src/heating_logic.py`.
It uses the input/output/return sensors from `rpi_remote_mqtt`'s `grijanje`
project, with one active-high pump output on GP26. The bare-board profile
disables the display and buttons. Sensor-driven operation requires valid
input/output readings; manual pump control is independent of sensors. There is
no arming step. Local control continues without MQTT.

Build an application bundle and transfer it through the existing TLS broker:

```sh
.venv/bin/python tools/build_application.py build/my-version --version my-version
.venv/bin/python mqtt_client.py --upload build/my-version
```

Uploading stages the application. Activation and confirmation are separate
commands documented in the update guide. No HTTPS hosting is needed for MQTT
uploads. Physical heating equipment has not been validated.

`heating_logic` selects sensor-driven control; when it is off, `pump` accepts
manual commands. There are no compatibility topic aliases.
