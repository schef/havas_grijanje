# havas_grijanje

MicroPython experiments and heating-controller development on Raspberry Pi Pico 2 W.

- [MQTT console and testing](docs/mqtt-testing.md)
- [Python application updates over MQTT or HTTPS](docs/application-updates.md)
- [Controller configuration and hardware validation](docs/controller.md)

Local credentials belong in `src/credentials.py` (Git-ignored). Start from
`src/credentials.py.example` when configuring another device.

The fermenter application runs alongside the stable MQTT console and starts
disarmed. The bare-board development profile disables the display and buttons.
Heating/cooling outputs initialize off; valid liquid-temperature readings and
explicit arming are required for normal control commands.

Build an application bundle and transfer it through the existing TLS broker:

```sh
.venv/bin/python tools/build_fermenter.py build/my-version --version my-version
.venv/bin/python mqtt_client.py --upload build/my-version
```

Uploading stages the application. Activation and confirmation are separate
commands documented in the update guide. No HTTPS hosting is needed for MQTT
uploads. Physical heating/cooling equipment has not been validated.
