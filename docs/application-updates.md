# Python application updates

This development updater transfers Python application files through MQTT over
TLS, with optional HTTPS downloads. MQTT carries update requests and replies.
The installed MicroPython firmware and stable networking/console files remain
unchanged. MQTT uploads use the existing broker and need no separate hosting.

## Application contract

A bundle is a flat directory of Python modules, including `application.py` with
an `async def main()` coroutine that continues running and yields regularly.
See `examples/update_app/application.py` for a harmless example.

The stable runtime starts Wi-Fi, MQTT, and the development console, then starts
the application's coroutine in the same event loop. Applications should use the
existing `mqtt` module when needed. They must not call `asyncio.run()` or start
another copy of the networking services.

A selected application slot takes precedence over `console_only`; that setting
controls the fallback to the original root-level fermenter application when no
slot is selected. Installed applications may access hardware themselves.

The heating application uses this contract: `application.main()` calls
`runner.control_main()`, which owns the sensor, heating, heartbeat, and command
tasks. `heating_logic.py` includes automatic/manual control and fault handling.
It reuses the stable Wi-Fi/MQTT services. A control task failure
disarms outputs and propagates to the update runtime. Read [controller.md](controller.md)
before connecting equipment.

Limits:

- 1–64 flat `.py` files, at most 64 KiB each and 512 KiB total.
- Python package directories, assets, and `.mpy` files are not supported yet.
- Stable files such as `main.py`, `credentials.py`, `mqtt.py`, `wlan.py`,
  `remote_console.py`, `app_update.py`, and `lib_mqtt_as.py` cannot appear in a
  bundle. The existing stable runtime is deployed through USB.
- All source files are syntax-checked on the Pico before staging completes.

## Recommended: build and upload through MQTT

```sh
.venv/bin/python tools/build_application.py build/grijanje-dev-2 \
  --version grijanje-dev-2
.venv/bin/python mqtt_client.py --upload build/grijanje-dev-2
.venv/bin/python mqtt_client.py --update activate
```

Use a new destination directory for each build. The build tool excludes stable
runtime files and credentials, copies application modules, and generates a
manifest containing each file's size and SHA-256. It also sets the packaged
`version.py` to the selected version.

The client sends the manifest, then chunks of up to 1024 bytes encoded as base64.
The device acknowledges the received offset, rejects conflicting or out-of-order
chunks, and verifies all file hashes and Python syntax before marking the slot
staged. MQTT messages are non-retained and use QoS 1.

If the host disconnects, rerun the same `--upload` command. The device retains
transfer offsets in RAM and the client resumes a matching manifest. Repeated
chunks are accepted only if their bytes match. Use `--update abort` to abandon
a different in-progress transfer. After a Pico reset, upload progress is lost;
rerun the upload from the beginning. An incomplete slot is never selected for
boot. Staging and upload operations disarm the controller through its
`prepare_update()` hook.

To package another application directory without an HTTPS URL:

```sh
.venv/bin/python tools/prepare_update.py my_application build/my_application \
  --version my-version
```

The host `--upload` command performs the entire transfer. The `pub` command can
still send raw protocol messages, but the normal upload command handles chunking
and acknowledgement checks for you.

## Optional: prepare and host an HTTPS bundle

```sh
.venv/bin/python tools/prepare_update.py \
  examples/update_app /tmp/opencode/demo-bundle \
  --base-url https://YOUR_UPDATE_HOST/demo-bundle \
  --version demo-1
```

The destination must not already exist. The tool copies application files,
creates `manifest.json`, and prints its URL and SHA-256. Upload that directory
to the corresponding HTTPS location on a server you control.

The server must return HTTP 200 with Content-Length. Redirects and chunked
transfer encoding are not supported. Each file has an absolute HTTPS URL in the
manifest. TLS verifies the server certificate and hostname against
`src/mqtt_ca.pem` (currently ISRG Root X1). Hosting under another CA requires
provisioning an appropriate trust anchor before deployment.

`tools/serve_update_https.py` can serve a bundle on a development LAN when given
an explicit certificate, key, and bind address. It does not create an internet
endpoint. No permanent external update hosting has been configured.

## Stage, test, and confirm

```sh
.venv/bin/python mqtt_client.py --update status
.venv/bin/python mqtt_client.py --update stage \
  --manifest-url https://YOUR_UPDATE_HOST/demo-bundle/manifest.json \
  --manifest-sha256 HASH_PRINTED_BY_PREPARE_UPDATE
.venv/bin/python mqtt_client.py --update activate
```

Activation schedules a reboot two seconds later. Allow the Pico time to reconnect
before requesting status. Startup can take tens of seconds. During the trial:

```sh
.venv/bin/python mqtt_client.py --update status
.venv/bin/python mqtt_client.py --eval "__import__('application').version"
.venv/bin/python mqtt_client.py --update confirm
.venv/bin/python mqtt_client.py --update reboot
```

Equivalent interactive commands are:

```text
update status
update upload build/grijanje-dev-2
update abort
update stage HTTPS_MANIFEST_URL MANIFEST_SHA256
update activate
update confirm
update reboot
update rollback
```

The confirmation deadline is 120 seconds from the development event loop starting,
including network startup time. A trial activates an 8-second hardware watchdog.
The guard task feeds it while the event loop is responsive. If the application
raises an exception, returns from `main()`, hangs without feeding the watchdog,
or remains unconfirmed at the deadline, the device resets and selects the last
accepted application. With no previously accepted application, it returns to
the console-only runtime.

Confirmation marks the running application accepted and retains its predecessor
for rollback. The watchdog remains enabled until reboot because it cannot be
disabled in software on this platform. Reboot after confirmation before staging
another update; normal accepted boots do not enable the watchdog.

`update rollback` rejects a pending trial or switches to the previous accepted
application and reboots. Preparing another candidate reuses the inactive slot,
so that older rollback version is no longer available once staging starts.

## Storage and trust

Applications live in `applications/a/` and `applications/b/`. Two alternating
state files contain checksummed records. Writes use temporary files, filesystem
sync, and rename; startup falls back to the older valid record if the latest
record is unreadable. This improves recovery from interrupted metadata writes;
physical power-loss and filesystem-corruption testing has not been performed.

The MQTT request supplies the expected manifest SHA-256, and the manifest supplies
each file's SHA-256 and length. This verifies transfer integrity. Publisher
signatures are not implemented. Authorization relies on the authenticated TLS broker,
topic permissions, and trusted operators. Anyone with console access can execute
arbitrary Python and modify files, including the stable runtime.

## Current development limitations

- HTTPS downloads are synchronous and can pause application tasks and MQTT.
  Stage updates only while equipment is in a safe, idle state. Larger transfers
  or network failures can cause a host timeout; inspect `update status` before
  retrying. Staging is rejected while a trial watchdog is active.
- The watchdog and rollback apply to trials. After acceptance and reboot,
  a hanging application can still require an external reset. An accepted
  application's ordinary exception is reported in update status while the
  networking console remains available.
- Rollback selects the previous application. Hardware actions and shared
  filesystem changes made by candidate code are not undone. Keep hardware
  safety independent.
- Detached tasks created by an application are its responsibility; exceptions
  in them are not automatically treated as failure of `application.main()`.
- No anti-downgrade policy, publisher signatures, runtime firmware updater,
  filesystem recovery image, or production heating-system validation is included.

## Tests

```sh
.venv/bin/python -B -m unittest discover -s tests -v
```

Host unit tests cover console behavior, MQTT chunk handling, staged state, syntax
rejection, protected paths, interrupted state-record recovery, trial reset
selection, confirmation, and controller interlocks. Initial live HTTPS tests
used a temporary server and certificate on the development LAN. Subsequent
controller deployment uses MQTT-only transfers through the configured broker.

Verified on the connected Pico 2 W on December 30, 2026:

- Remote evaluation, multiline execution, captured output, shared variables,
  exception recovery, and duplicate request suppression.
- Rejection of an untrusted HTTPS certificate and an incorrect manifest hash.
- HTTPS staging, trial startup, explicit confirmation, and accepted startup
  after a software reboot.
- Automatic rollback from an application exception and an infinite loop.
- Automatic rollback after the full 120-second confirmation deadline elapsed.
- A complete controller application bundle transferred over MQTT and was
  accepted after trial startup and reboot.
- The controller started disarmed, handled malformed commands without losing
  command processing, and rejected arming without valid sensor data.
- Bare-board GPIO polarity, mutual exclusion, and simulated sensor-loss
  shutdown passed. No external sensors, relay boards, or loads were connected.
- A 23-file, 118432-byte controller bundle transferred entirely through MQTT.
- Duplicate chunk handling and resume after disconnecting/reconnecting the
  host client passed.
- A Pico software reset during an incomplete upload preserved the accepted
  controller. Re-upload, activation, confirmation, and reboot then succeeded.
- Manual rollback restored the previous controller version; switching back to
  the latest version also succeeded.

The initial controller deployment used `fermenter-dev-2` and active-low heating
and cooling outputs. The heating-pump port supersedes that application and uses
an active-high GP26 output. Both slots must contain the new heating application
before connecting the pump relay; older fermenter rollback images use incompatible
control logic and polarity. See [controller.md](controller.md) for the current
sensor roles, limits, and wiring assumptions.

The subsequent `grijanje-dev-1` port was accepted in both slots, replacing the
fermenter rollback images. Its 20-file bundle is 110332 bytes; both copies and
the stable runtime/configuration were verified by hash against local files.
See the controller guide for the bare-board heating tests and current state.

The temporary HTTPS server is stopped and its test certificate was removed from
the device. Physical power cuts, real DS18B20 readings, external relay behavior,
compressor timing, and thermal safety remain untested because the available
hardware is a bare Pico.
