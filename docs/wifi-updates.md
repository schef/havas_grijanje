# Wi-Fi settings in A/B application slots

Each application slot can contain `wifi_config.json`. Wi-Fi settings follow the
selected application through activation, automatic acceptance, and rollback.
Only the SSID and Wi-Fi password are slot-specific. Broker credentials, TLS
settings, and GPIO startup levels remain in the stable `credentials.py`.

## Normal application updates

No additional arguments are required:

```sh
.venv/bin/python tools/build_application.py build/my-version --version my-version
.venv/bin/python mqtt_client.py --upload build/my-version
.venv/bin/python mqtt_client.py --update activate
```

The device copies the active slot's Wi-Fi settings into the candidate slot before
receiving application files. The installed manifest includes that inherited
configuration even though the ordinary host bundle contains no Wi-Fi secrets.
The running application and connection are unchanged until activation.

## Change Wi-Fi with an application update

Create a private JSON file named `wifi_config.json` outside the source tree:

```json
{
  "ssid": "NEW_NETWORK",
  "password": "NEW_PASSWORD"
}
```

Use exactly these two keys. SSIDs must contain 1–32 UTF-8 bytes. Passwords may
be empty for an open network, 8–63 bytes, or a 64-digit hexadecimal key. The
configuration is limited to 1024 bytes. An empty password is explicit; it is
not a request to inherit the current password.

Restrict the file to your user, then explicitly include it:

```sh
chmod 600 /private/path/wifi_config.json
.venv/bin/python tools/build_application.py build/new-wifi \
  --version new-wifi \
  --wifi-config /private/path/wifi_config.json
.venv/bin/python mqtt_client.py --upload build/new-wifi
.venv/bin/python mqtt_client.py --update activate
```

Use a fresh destination directory for each build. Do not put the password in a
command-line argument, a chat message, or a committed file. The builder reads
the private file; it does not print its contents. It creates a private bundle
directory (mode 0700) and Wi-Fi file (0600). The generic `prepare_update.py`
tool also accepts `--wifi-config`.

A Wi-Fi file in a source directory is not automatically included. The explicit
option is required so ordinary builds cannot accidentally package secrets.
`wifi_config*.json` and `build/` are Git-ignored. Files with other names or copies
outside these paths need equivalent protection. Treat any bundle containing
Wi-Fi settings as a secret and remove unnecessary copies/backups.

## Activation and fallback

1. The updater validates file hashes and Wi-Fi configuration before staging.
2. Activation selects the candidate slot and reboots.
3. Stable networking reads that slot's settings and clears the previous wireless
   connection before trying them, including after a soft reboot.
4. Once Wi-Fi and MQTT connect, the candidate is accepted automatically.
5. A second reboot clears the trial watchdog and starts automatic heating logic.
6. If the candidate cannot connect within the 120-second trial window, or hangs
   before acceptance, reboot selects the previous slot and its previous settings.

The previous network must still be available for rollback to reconnect. If the
router's password has already changed, the old credentials cannot restore access.
Keep the old access point available until the new configuration is accepted.
The new network must also allow access to the existing TLS MQTT broker and time
synchronization service. MQTT credentials are not changed by this operation.

Status replies contain slot names and versions, never the Wi-Fi password or
configuration contents. Check with `update status` and `request version`.
No sensors are required for acceptance. During normal operation local heating
continues without MQTT; the trial's connectivity requirement applies to updates.

## Storage, migration, and recovery

- Stable `slot_wifi.py`, `app_update.py`, and `wlan.py` provide this feature.
  They must be installed over USB once on devices with the old runtime; they
  are protected from application bundles.
- Legacy slots without a configuration use the stable Wi-Fi settings. These are
  saved into the selected legacy slot on boot, or before it becomes a rollback
  image. Subsequent updates inherit the saved settings.
- If a slot's manifest declares a Wi-Fi file and the file is missing, or a file
  is invalid, the runtime does not silently substitute another network.
- Settings are plaintext on the Pico filesystem and in an explicit Wi-Fi bundle.
  Broker access and the unrestricted Python console must remain trusted. This
  feature does not encrypt storage or prevent console access to credentials.
- Configuration-bearing host bundles are limited to authenticated MQTT delivery
  by the builder; combining `--wifi-config` with `--base-url` is rejected. Do not
  host a secret-bearing bundle on a public web server.
- Interrupted transfers never become boot candidates. Existing slot credentials
  remain with the accepted application. Reusing an inactive slot replaces that
  older rollback image and its settings.

If neither network is reachable, USB recovery remains necessary. The stable
`credentials.py` is the fallback for legacy/no-slot operation; editing it does
not override Wi-Fi settings already saved in an application slot.

## Verified on the development Pico

All 48 host tests passed. Live validation on December 30, 2026 confirmed:

- An ordinary application update inherited the existing Wi-Fi settings and
  automatically passed its connectivity trial.
- A candidate with an explicitly configured nonexistent network failed to
  connect and automatically rolled back to the prior application and settings.
- The unreachable candidate was replaced afterward. Both slots now contain
  `grijanje-dev-7` and the original working Wi-Fi settings.
- Stable runtime files match local source; the original stable credentials
  were unchanged. Heating logic is enabled and the pump is off because probes
  are absent.

This verifies network-failure fallback on the bare board. Connectivity to a
different installation access point still requires testing at that location.
