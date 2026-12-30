"""Application slots with connectivity-based trial acceptance.

Stable networking, broker credentials, this module, and main.py are never updated here.
Applications supply application.py with an async main() entry point.
"""
import asyncio
import gc
import hashlib
import json
import os
import sys

CA_FILE = 'mqtt_ca.pem'
ROOT = 'applications'
TRIAL_SECONDS = 120
MAX_TOTAL = 512 * 1024
RESERVED = ('main.py', 'boot.py', 'credentials.py', 'mqtt.py', 'wlan.py',
            'remote_console.py', 'app_update.py', 'lib_mqtt_as.py', 'slot_wifi.py')
_state = None
_generation = -1
_slot = None
_trial = False
_wdt = None
_app_error = None
_upload = None


def _digest(data):
    import binascii
    return binascii.hexlify(hashlib.sha256(data).digest()).decode()


def _load():
    global _state, _generation
    if _state is not None:
        return _state
    _state = {'active': None, 'previous': None, 'pending': None, 'started': False}
    for index in (0, 1):
        try:
            with open('%s/state%d.json' % (ROOT, index)) as file:
                envelope = json.load(file)
            payload = envelope['payload']
            if _digest(payload.encode()) != envelope['sha256']:
                continue
            data = json.loads(payload)
            if data['generation'] > _generation:
                candidate = data['state']
                if any(candidate.get(key) not in (None, 'a', 'b')
                       for key in ('active', 'previous', 'pending')):
                    continue
                _state = candidate
                _generation = data['generation']
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return _state


def _save(state):
    global _state, _generation
    try:
        os.mkdir(ROOT)
    except OSError:
        pass
    generation = _generation + 1
    payload = json.dumps({'generation': generation, 'state': state})
    target = '%s/state%d.json' % (ROOT, generation % 2)
    with open(target + '.tmp', 'w') as file:
        json.dump({'payload': payload, 'sha256': _digest(payload.encode())}, file)
        file.flush()
    os.sync()
    os.rename(target + '.tmp', target)
    os.sync()
    _state = state
    _generation = generation


def _manifest(slot):
    if slot is None:
        return None
    try:
        with open('%s/%s/_manifest.json' % (ROOT, slot)) as file:
            return json.load(file)
    except (OSError, ValueError):
        return None


def status():
    state = _load().copy()
    state['running_slot'] = _slot
    state['trial'] = _trial
    state['app_error'] = _app_error
    state['versions'] = {slot: (_manifest(slot) or {}).get('version') for slot in ('a', 'b')}
    state['upload'] = upload_status()
    return state


def _download(url, limit, destination=None):
    import socket
    import ssl
    if not isinstance(url, str) or not url.startswith('https://') or any(c in url for c in '\r\n #'):
        raise ValueError('An absolute HTTPS URL without spaces or fragments is required')
    authority, separator, path = url[8:].partition('/')
    if not authority or '@' in authority:
        raise ValueError('Invalid HTTPS host')
    host, colon, port = authority.partition(':')
    port = int(port) if colon else 443
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=CA_FILE)
    raw = socket.socket()
    stream = None
    output = None
    try:
        raw.settimeout(15)
        raw.connect(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)[0][-1])
        stream = context.wrap_socket(raw, server_hostname=host)
        request = ('GET /%s HTTP/1.0\r\nHost: %s\r\nConnection: close\r\n\r\n' %
                   (path if separator else '', authority)).encode()
        offset = 0
        while offset < len(request):
            written = stream.write(request[offset:])
            if not written:
                raise OSError('HTTPS request write failed')
            offset += written
        line = stream.readline()
        if len(line) > 1024 or len(line.split()) < 2 or line.split()[1] != b'200':
            raise ValueError('HTTPS server must return 200; redirects are unsupported')
        headers = {}
        header_bytes = len(line)
        while True:
            line = stream.readline()
            header_bytes += len(line)
            if not line or header_bytes > 8192:
                raise ValueError('Invalid or oversized HTTPS headers')
            if line == b'\r\n':
                break
            key, value = line.decode().split(':', 1)
            headers[key.lower()] = value.strip()
        if 'transfer-encoding' in headers:
            raise ValueError('Chunked downloads are unsupported; serve a static file')
        size = int(headers.get('content-length', '-1'))
        if not 0 <= size <= limit:
            raise ValueError('Missing or excessive Content-Length')
        digest = hashlib.sha256()
        content = bytearray()
        if destination:
            output = open(destination, 'wb')
        left = size
        while left:
            block = stream.read(min(left, 1024))
            if not block:
                raise OSError('Incomplete HTTPS response')
            digest.update(block)
            if output:
                output.write(block)
            else:
                content.extend(block)
            left -= len(block)
        import binascii
        return bytes(content), binascii.hexlify(digest.digest()).decode(), size
    finally:
        if output:
            output.close()
        if stream:
            stream.close()
        raw.close()


def _check_idle():
    state = _load()
    if state.get('pending') or _trial or _wdt is not None:
        raise ValueError('Finish the trial and reboot before staging another update')
    if _upload is not None:
        raise ValueError('An MQTT transfer is already in progress; resume or abort it')


def _validate_manifest(manifest):
    files = manifest.get('files')
    if not isinstance(manifest.get('version'), str) or not 1 <= len(manifest['version']) <= 80:
        raise ValueError('Manifest requires a version string')
    if not isinstance(files, list) or not 1 <= len(files) <= 64:
        raise ValueError('Manifest requires 1..64 files')
    names = set()
    total = 0
    for item in files:
        name = item['path']
        python_name = isinstance(name, str) and name.endswith('.py') and bool(name[:-3]) and name[0] in '_abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ' and all(c in '_abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789' for c in name[:-3])
        if (not python_name and name != 'wifi_config.json') or name in RESERVED or name in names:
            raise ValueError('Invalid, duplicate, or reserved application filename')
        if not isinstance(item['size'], int) or not 0 <= item['size'] <= 65536:
            raise ValueError('Application file exceeds 64 KiB')
        if name == 'wifi_config.json' and not 0 < item['size'] <= 1024:
            raise ValueError('Wi-Fi settings must contain 1..1024 bytes')
        if not isinstance(item['sha256'], str) or len(item['sha256']) != 64:
            raise ValueError('Invalid file SHA-256')
        names.add(name)
        total += item['size']
    if 'application.py' not in names or total > MAX_TOTAL:
        raise ValueError('application.py required; maximum application size is 512 KiB')
    if 'wifi_config.json' not in names and (len(files) >= 64 or total + 1024 > MAX_TOTAL):
        raise ValueError('Leave room for inherited Wi-Fi settings in the application slot')
    return total


def _application_hook(name):
    application = sys.modules.get('application')
    hook = getattr(application, name, None) if application else None
    if hook:
        hook()


def _prepare_slot(total):
    import slot_wifi
    state = _load()
    slot_wifi.snapshot(state.get('active'))
    current_wifi = slot_wifi.read(state.get('active'))
    fs = os.statvfs('/')
    if fs[0] * fs[3] < total + 32768:
        raise OSError('Insufficient free filesystem space')
    _application_hook('prepare_update')
    slot = 'b' if state.get('active') == 'a' else 'a'
    # Invalidate the previous rollback reference before reusing its slot.
    updated = state.copy()
    if updated.get('previous') == slot:
        updated['previous'] = None
    updated['staged'] = None
    _save(updated)
    folder = '%s/%s' % (ROOT, slot)
    try:
        os.mkdir(folder)
    except OSError:
        pass
    for name in os.listdir(folder):
        os.remove(folder + '/' + name)
    slot_wifi.write(slot, current_wifi)
    return slot, folder


def _finish_slot(slot, manifest):
    import slot_wifi
    folder = '%s/%s' % (ROOT, slot)
    # Make the inherited configuration part of the installed manifest as well.
    manifest = manifest.copy()
    manifest['files'] = manifest['files'][:]
    if not any(item['path'] == slot_wifi.FILENAME for item in manifest['files']):
        with open(folder + '/' + slot_wifi.FILENAME, 'rb') as file:
            data = file.read()
        manifest['files'].append({'path': slot_wifi.FILENAME, 'size': len(data), 'sha256': _digest(data)})
    total = 0
    for item in manifest['files']:
        target = folder + '/' + item['path']
        digest = hashlib.sha256()
        size = 0
        with open(target, 'rb') as file:
            while True:
                block = file.read(1024)
                if not block:
                    break
                digest.update(block)
                size += len(block)
        import binascii
        if size != item['size'] or binascii.hexlify(digest.digest()).decode() != item['sha256'].lower():
            raise ValueError('Application file integrity mismatch: ' + item['path'])
        if item['path'] == slot_wifi.FILENAME:
            slot_wifi.read_file(target)
        else:
            with open(target) as file:
                compile(file.read(), item['path'], 'exec')
        total += size
        gc.collect()
    with open(folder + '/_manifest.json', 'w') as file:
        json.dump(manifest, file)
    os.sync()
    updated = _load().copy()
    updated['staged'] = slot
    _save(updated)
    return {'staged': slot, 'version': manifest['version'], 'bytes': total}


def stage(url, manifest_sha256):
    _check_idle()
    _application_hook('prepare_update')
    if not isinstance(manifest_sha256, str) or len(manifest_sha256) != 64:
        raise ValueError('Expected manifest SHA-256 is required')
    raw, digest, _ = _download(url, 16384)
    if digest != manifest_sha256.lower():
        raise ValueError('Manifest SHA-256 mismatch')
    manifest = json.loads(raw)
    total = _validate_manifest(manifest)
    slot, folder = _prepare_slot(total)
    for item in manifest['files']:
        target = folder + '/' + item['path']
        _, digest, size = _download(item['url'], item['size'], target)
        if digest != item['sha256'].lower() or size != item['size']:
            raise ValueError('Application file integrity mismatch: ' + item['path'])
    return _finish_slot(slot, manifest)


def upload_status():
    if _upload is None:
        return None
    return {'id': _upload['id'], 'sha256': _upload['sha256'],
            'offsets': _upload['offsets'].copy()}


def upload_begin(transfer_id, manifest_json, sha256):
    global _upload
    if not isinstance(transfer_id, str) or not 1 <= len(transfer_id) <= 64:
        raise ValueError('Transfer id required')
    if not isinstance(manifest_json, str) or len(manifest_json.encode()) > 16384:
        raise ValueError('Manifest must be at most 16384 bytes')
    if _digest(manifest_json.encode()) != sha256:
        raise ValueError('Manifest SHA-256 mismatch')
    if _upload and _upload['id'] == transfer_id and _upload['sha256'] == sha256:
        return upload_status()
    _check_idle()
    manifest = json.loads(manifest_json)
    total = _validate_manifest(manifest)
    slot, folder = _prepare_slot(total)
    offsets = {}
    for item in manifest['files']:
        with open(folder + '/' + item['path'], 'wb'):
            pass
        offsets[item['path']] = 0
    _upload = {'id': transfer_id, 'sha256': sha256, 'manifest': manifest,
               'slot': slot, 'folder': folder, 'offsets': offsets}
    return upload_status()


def upload_chunk(transfer_id, path, offset, data):
    import binascii
    if _upload is None or transfer_id != _upload['id']:
        raise ValueError('Unknown transfer; begin or resume an upload')
    if path not in _upload['offsets'] or not isinstance(offset, int) or offset < 0:
        raise ValueError('Invalid file or offset')
    if not isinstance(data, str) or len(data) > 1368:
        raise ValueError('Chunk must contain at most 1024 decoded bytes')
    block = binascii.a2b_base64(data)
    if not 1 <= len(block) <= 1024:
        raise ValueError('Invalid chunk length')
    current = _upload['offsets'][path]
    target = _upload['folder'] + '/' + path
    size = next(item['size'] for item in _upload['manifest']['files'] if item['path'] == path)
    if offset + len(block) > size:
        raise ValueError('Chunk exceeds declared file size')
    if offset < current and offset + len(block) <= current:
        with open(target, 'rb') as file:
            file.seek(offset)
            if file.read(len(block)) != block:
                raise ValueError('Repeated chunk content differs')
        return {'offset': current}
    if offset != current:
        raise ValueError('Unexpected chunk offset')
    with open(target, 'ab') as file:
        file.write(block)
    _upload['offsets'][path] = current + len(block)
    return {'offset': current + len(block)}


def upload_finish(transfer_id):
    global _upload
    if _upload is None or transfer_id != _upload['id']:
        raise ValueError('Unknown transfer')
    for item in _upload['manifest']['files']:
        if _upload['offsets'][item['path']] != item['size']:
            raise ValueError('Transfer incomplete')
    result = _finish_slot(_upload['slot'], _upload['manifest'])
    _upload = None
    return result


def upload_abort():
    global _upload
    _upload = None
    return 'Transfer aborted; accepted application unchanged'


async def _restart():
    await asyncio.sleep(2)
    import machine
    machine.reset()


def activate():
    state = _load().copy()
    slot = state.get('staged')
    if state.get('pending') or slot not in ('a', 'b') or slot == state.get('active') or not _manifest(slot):
        raise ValueError('No verified candidate is staged')
    _application_hook('prepare_update')
    state.update(pending=slot, started=False, staged=None)
    _save(state)
    asyncio.create_task(_restart())
    return 'Rebooting into trial; Wi-Fi and MQTT must connect within 120 seconds'


def confirm():
    global _trial
    state = _load().copy()
    if not _trial or state.get('pending') != _slot:
        raise ValueError('No running trial to confirm')
    if not _connected():
        raise ValueError('Trial requires Wi-Fi and MQTT connectivity')
    state.update(previous=state.get('active'), active=_slot, pending=None, started=False)
    _save(state)
    _trial = False
    return 'Application accepted; trial watchdog remains active until reboot'


def reboot():
    _application_hook('prepare_update')
    asyncio.create_task(_restart())
    return 'Reboot scheduled'


def rollback():
    _application_hook('prepare_update')
    state = _load().copy()
    if state.get('pending'):
        state.update(pending=None, started=False)
    elif state.get('previous'):
        state['active'], state['previous'] = state['previous'], state['active']
    else:
        raise ValueError('No pending trial or previous application')
    _save(state)
    asyncio.create_task(_restart())
    return 'Rebooting to previous application'


def prepare_boot():
    global _slot, _trial, _wdt
    state = _load().copy()
    if state.get('pending') and state.get('started'):
        state.update(pending=None, started=False, last_rollback='Unconfirmed trial reset')
        _save(state)
    _slot = state.get('pending') or state.get('active')
    _trial = bool(state.get('pending'))
    if _trial:
        state['started'] = True
        _save(state)
        import machine
        _wdt = machine.WDT(timeout=8000)
    if _slot is not None:
        import slot_wifi
        slot_wifi.snapshot(_slot)
    return _slot is not None


async def guard():
    import time
    start = time.ticks_ms()
    while True:
        if _trial and _connected():
            confirm()
            # Clear the hardware watchdog by rebooting into the accepted slot.
            await _restart()
        if _trial and time.ticks_diff(time.ticks_ms(), start) >= TRIAL_SECONDS * 1000:
            import machine
            machine.reset()
        if _wdt:
            _wdt.feed()
        await asyncio.sleep_ms(500)


def _connected():
    import wlan
    import mqtt
    return wlan.wlan is not None and wlan.check_link() and mqtt.is_connected()


async def run_application():
    global _app_error
    if _slot is None:
        return
    sys.path.insert(0, '%s/%s' % (ROOT, _slot))
    try:
        import application
        await application.main()
        raise RuntimeError('Application main() returned')
    except BaseException as exc:
        _app_error = type(exc).__name__ + ': ' + str(exc)
        print('[UPDATE]: application failed:', _app_error)
        try:
            _application_hook('shutdown')
        except Exception as shutdown_error:
            print('[UPDATE]: shutdown failed:', type(shutdown_error).__name__)
        # Keep networking and the console available for repairing the application.
        # Trial acceptance depends only on connectivity.
