"""Trusted development console. This executes unrestricted Python, not a sandbox."""
import asyncio
import gc
import hashlib
import json
import sys
import time

MAX_SOURCE = 8192
MAX_OUTPUT = 4096
MAX_QUEUE = 8
MAX_CACHE = 16
_queue = []
_cache = []
_output = ''
_namespace = None


def _print(*args, **kwargs):
    global _output
    text = kwargs.get('sep', ' ').join(str(arg) for arg in args) + kwargs.get('end', '\n')
    _output = (_output + text)[:MAX_OUTPUT]


def _new_namespace():
    return {'__name__': '__mqtt_console__', 'print': _print}


def enqueue(payload, retained=False):
    # Never execute retained requests, even when their timestamp is still valid.
    if retained:
        return
    if len(payload) > 20000 or len(_queue) >= MAX_QUEUE:
        return  # The host reports a timeout; memory remains bounded.
    _queue.append(payload)


def process(payload):
    global _namespace, _output
    request_id = None
    try:
        request = json.loads(payload)
        request_id = request.get('id')
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 64:
            raise ValueError('A string request id of 1..64 characters is required')
        fingerprint = hashlib.sha256(payload.encode()).digest()
        for previous_id, previous_fingerprint, reply in _cache:
            if previous_id == request_id:
                if fingerprint != previous_fingerprint:
                    raise ValueError('Request id reused with different content')
                return reply
        expires = request.get('expires')
        if not isinstance(expires, (int, float)) or not time.time() <= expires <= time.time() + 120:
            raise ValueError('Request expired or expiry is more than 120 seconds away')
        op = request.get('op')
        _output = ''
        if _namespace is None:
            _namespace = _new_namespace()
        try:
            if op == 'status':
                result = {'implementation': sys.implementation.name,
                          'version': sys.version, 'free_memory': gc.mem_free(),
                          'max_source': MAX_SOURCE}
            elif op.startswith('update_'):
                import app_update
                if op == 'update_status':
                    result = app_update.status()
                elif op == 'update_stage':
                    result = app_update.stage(request.get('url'), request.get('sha256'))
                elif op == 'update_activate':
                    result = app_update.activate()
                elif op == 'update_confirm':
                    result = app_update.confirm()
                elif op == 'update_rollback':
                    result = app_update.rollback()
                elif op == 'update_reboot':
                    result = app_update.reboot()
                elif op == 'update_begin':
                    result = app_update.upload_begin(request.get('transfer_id'), request.get('manifest'), request.get('sha256'))
                elif op == 'update_chunk':
                    result = app_update.upload_chunk(request.get('transfer_id'), request.get('path'), request.get('offset'), request.get('data'))
                elif op == 'update_finish':
                    result = app_update.upload_finish(request.get('transfer_id'))
                elif op == 'update_abort':
                    result = app_update.upload_abort()
                else:
                    raise ValueError('Unknown update operation')
            elif op == 'clear':
                _namespace = _new_namespace()
                result = 'Console namespace cleared; hardware state is unchanged'
            elif op in ('eval', 'exec'):
                code = request.get('code')
                if not isinstance(code, str) or len(code.encode()) > MAX_SOURCE:
                    raise ValueError('Code must be a string of at most 8192 bytes')
                if op == 'eval':
                    result = repr(eval(code, _namespace, _namespace))[:MAX_OUTPUT]
                else:
                    exec(code, _namespace, _namespace)
                    result = None
            else:
                raise ValueError('Unknown operation')
            reply = {'id': request_id, 'ok': True, 'result': result, 'output': _output}
        except BaseException as exc:
            reply = {'id': request_id, 'ok': False,
                     'error': type(exc).__name__ + ': ' + str(exc)[:MAX_OUTPUT],
                     'output': _output}
        # Cache failures too: a script can change state before raising an error.
        _cache.append((request_id, fingerprint, reply))
        if len(_cache) > MAX_CACHE:
            _cache.pop(0)
        return reply
    except Exception as exc:
        return {'id': request_id, 'ok': False, 'error': str(exc)[:MAX_OUTPUT]}


async def loop():
    import mqtt
    while True:
        if _queue and mqtt.is_connected():
            reply = process(_queue.pop(0))
            try:
                await mqtt.send_message('dev/result', json.dumps(reply))
            except Exception as exc:
                print('[CONSOLE]: reply delivery failed:', type(exc).__name__)
        await asyncio.sleep_ms(20)


async def development_main():
    """Networking and console only: no control or sensor modules initialized."""
    import wlan
    import mqtt
    import app_update
    asyncio.create_task(app_update.guard())
    wlan.init()
    while not wlan.check_link():
        await wlan.connect_wifi()
        await asyncio.sleep(1)
    mqtt.init()
    await asyncio.gather(wlan.loop(), mqtt.loop_async(), loop(), app_update.run_application())


def run():
    asyncio.run(development_main())
