"""Validated Wi-Fi settings belonging to an application slot.

This is stable runtime code. Never report the configuration in status or logs.
"""
import json
import os

FILENAME = 'wifi_config.json'
MAX_SIZE = 1024


def validate(config):
    if not isinstance(config, dict) or set(config) != {'ssid', 'password'}:
        raise ValueError('Wi-Fi settings require exactly ssid and password')
    ssid, password = config['ssid'], config['password']
    if not isinstance(ssid, str) or not 1 <= len(ssid.encode()) <= 32 or '\x00' in ssid:
        raise ValueError('Wi-Fi SSID must contain 1..32 bytes without NUL')
    if not isinstance(password, str) or '\x00' in password:
        raise ValueError('Invalid Wi-Fi password format')
    length = len(password.encode())
    if length != 0 and not 8 <= length <= 63 and not (
            len(password) == 64 and all(c in '0123456789abcdefABCDEF' for c in password)):
        raise ValueError('Wi-Fi password must be empty, 8..63 bytes, or a 64-digit hex key')
    return config


def read_file(path):
    with open(path) as file:
        raw = file.read(MAX_SIZE + 1)
    if len(raw.encode()) > MAX_SIZE:
        raise ValueError('Wi-Fi settings exceed size limit')
    try:
        config = json.loads(raw)
    except ValueError:
        raise ValueError('Invalid Wi-Fi settings JSON') from None
    return validate(config)


def fallback():
    import credentials
    return validate({'ssid': credentials.wifi_ssid, 'password': credentials.wifi_password})


def path(slot):
    import app_update
    if slot not in ('a', 'b'):
        raise ValueError('Invalid Wi-Fi settings slot')
    return '%s/%s/%s' % (app_update.ROOT, slot, FILENAME)


def read(slot):
    if slot is None:
        return fallback()
    target = path(slot)
    try:
        os.stat(target)
    except OSError as exc:
        if exc.args[0] != 2:
            raise
        _require_legacy(slot)
        return fallback()  # Legacy slots created before per-slot settings.
    return read_file(target)


def write(slot, config):
    config = validate(config)
    target = path(slot)
    with open(target + '.tmp', 'w') as file:
        json.dump(config, file)
        file.flush()
    os.sync()
    os.rename(target + '.tmp', target)
    os.sync()


def snapshot(slot):
    """Freeze legacy settings before that slot becomes a rollback image."""
    if slot is None:
        return
    target = path(slot)
    try:
        os.stat(target)
    except OSError as exc:
        if exc.args[0] != 2:
            raise
        _require_legacy(slot)
        write(slot, fallback())
    else:
        read_file(target)


def _require_legacy(slot):
    import app_update
    manifest = app_update._manifest(slot) or {}
    if any(item.get('path') == FILENAME for item in manifest.get('files', [])):
        raise ValueError('Selected slot is missing its Wi-Fi settings')
