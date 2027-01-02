# MQTT reconnection after broker IP changes

## Incident evidence

On January 2, 2027, Mosquitto and No-IP logs from the broker host were correlated
with Home Assistant history. Times below are CET:

| Date | Pico timed out | New broker public IP detected | Pico reconnected |
| --- | --- | --- | --- |
| December 31 | 04:33:01 | 04:33:57 | 08:36:52 |
| January 1 | 04:33:08 | 04:35:08 | 14:25:20 |
| January 2 | 04:33:20 | 04:36:23 | 09:45:33 |

The operator confirmed restarting the Pico on January 2. Home Assistant's
heartbeat counter reset to zero on reconnection. The Pico also reconnected
successfully around 01:09 each night when its own public source address changed.

The client previously resolved the broker hostname only before the first
successful connection. Retries reused the old address indefinitely after the
broker's public IP changed. The retry loop also omitted socket cleanup and
called a reboot-request function whose flag had no consumer.

## Fix

`src/lib_mqtt_as.py` now:

- Resolves the hostname for every connection attempt, including reconnections.
- Closes the previous/failed socket and clears connecting state on failure or
  cancellation.
- Gives the cooperative TCP/TLS/MQTT handshake a 30-second deadline.
- Retries through the existing connection supervisor, with a ten-second delay
  after failure, without requesting a controller reboot.
- Catches ordinary connection/receive/keepalive exceptions so recovery continues.
- Serializes the handshake against other MQTT writes and prevents old receive
  and keepalive tasks from disconnecting a newer session.
- Exposes RAM diagnostics on `mqtt.client`: `connection_attempts`,
  `connection_failures`, `last_connect_error`, and `last_connected_ms`.

TLS certificate and hostname validation remain enabled. MicroPython's DNS
resolver is synchronous, so DNS lookup uses the platform's timeout and may
temporarily block the event loop; the asynchronous handshake timeout cannot
interrupt synchronous driver calls. This change does not add a normal-operation
hardware watchdog or change pump logic.

## Validation and deployment

All 58 host tests passed, including changed broker addresses, DNS/handshake
failure, cleanup, cancellation, retry supervision, and old-session task handling.

On the installed Pico:

1. A temporary copy of the new library connected a separate TLS MQTT client.
   A deliberately stale cached address was replaced on reconnection.
2. The original stable library was saved as `lib_mqtt_as.py.pre-dns-fix`.
   The new file was transferred through the authenticated console, hash-verified,
   syntax-checked, and installed by rename. The board rebooted successfully.
3. The primary MQTT connection was deliberately interrupted. Two DNS attempts
   failed in a temporary test wrapper; the third used the real resolver and
   restored MQTT connectivity without another reboot.
4. Sensor acquisition timestamps advanced during those retries and automatic
   control remained enabled. The actual DNS implementation was restored and
   temporary console test variables removed.

An initial live test attempted to replace a function on MicroPython's built-in
socket module, which rejected that assignment before the connection was dropped.
The test was corrected to wrap the library's socket reference instead.

Final application remains `grijanje-installation-1`; this fix updates the stable
networking library shared by both A/B application slots. The active Wi-Fi
configuration and temperature limits were unchanged by the fix. Final checks
showed Wi-Fi/MQTT connected, automatic control enabled, and pump demand on.
Recovery from the next actual overnight ISP change still needs observation.
