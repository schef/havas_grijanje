import ast
import asyncio
import json
import time
import ssl
import uuid
import base64
import hashlib
from pathlib import Path
from typing import Optional

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
import typer

try:
    import readline
except ImportError:  # pragma: no cover
    readline = None


app = typer.Typer(add_completion=False)

ALIAS_FILTERS = {
    "fermentator_fridge": "2CCF67C6FB66",
    "fermentor_wine": "2CCF67C6FA9C",
    "skrinja": "28CDC10455E2",
}


class AsyncMqttClient:
    def __init__(
        self,
        host: str = "10.9.0.60",
        port: int = 1883,
        things_file: str = "src/things.py",
        subscribe_prefix: str = "",
        publish_prefix: str = "",
        monitor_root: str = "",
        client_id: str | None = None,
        username: str = "",
        password: str = "",
        tls: bool = True,
        ca_file: str | None = None,
    ):
        self._host = host
        self._port = port
        self._subscribe_prefix = subscribe_prefix.strip("/")
        self._publish_prefix = publish_prefix.strip("/")
        self._monitor_root = monitor_root.strip("/")
        self._things_file = Path(things_file)
        self._topic_paths, self._request_topic_paths = self._load_topics(self._things_file)
        self._read_queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self._connected = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._mqtt = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=client_id,
        )
        self._mqtt.on_connect = self._on_connect
        self._mqtt.on_disconnect = self._on_disconnect
        self._mqtt.on_message = self._on_message
        if username:
            self._mqtt.username_pw_set(username, password)
        if tls:
            self._mqtt.tls_set_context(ssl.create_default_context(cafile=ca_file))
        self._pending_tests = {}
        self._pending_requests = {}
        self._completions: list[str] = []

    @staticmethod
    def _load_topics(things_file: Path) -> tuple[list[str], list[str]]:
        source = things_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(things_file))
        topic_paths: list[str] = []
        request_topic_paths: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name) or node.func.id != "Thing":
                continue
            if not node.args:
                continue
            first_arg = node.args[0]
            if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                topic = first_arg.value
                topic_paths.append(topic)

                supports_request = False
                for kw in node.keywords:
                    if kw.arg != "cb_in":
                        continue
                    if isinstance(kw.value, ast.Constant) and kw.value.value is None:
                        continue
                    supports_request = True
                    break
                if supports_request:
                    request_topic_paths.append(topic)

        unique = sorted(set(topic_paths))
        request_unique = sorted(set(request_topic_paths))
        if not unique:
            raise RuntimeError(f"No topics found in {things_file}")
        return unique, request_unique

    def _full_sub_topic(self, topic: str) -> str:
        if not self._subscribe_prefix:
            return topic
        return f"{self._subscribe_prefix}/{topic}"

    def _full_pub_topic(self, topic: str) -> str:
        if not self._publish_prefix:
            return topic
        return f"{self._publish_prefix}/{topic}"

    def _wildcard_topic(self) -> str:
        if not self._monitor_root:
            return "#"
        return f"{self._monitor_root}/#"

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties=None):
        rc = getattr(reason_code, "value", reason_code)
        if rc != 0:
            print(f"[MQTT]: connect failed with code {rc}", flush=True)
            return

        wildcard_topic = self._wildcard_topic()
        client.subscribe(wildcard_topic, qos=1)
        if self._subscribe_prefix and self._monitor_root and not self._subscribe_prefix.startswith(self._monitor_root + '/'):
            client.subscribe(self._subscribe_prefix + '/#', qos=1)
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._connected.set)
        print(
            f"[MQTT]: connected to {self._host}:{self._port}, subscribed {wildcard_topic}",
            flush=True,
        )

    def _on_disconnect(self, _client, _userdata, _disconnect_flags, reason_code, _properties=None):
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._connected.clear)
        print(f"[MQTT]: disconnected with code {reason_code}", flush=True)

    def _on_message(self, _client, _userdata, msg):
        payload = msg.payload.decode("utf-8", errors="replace")
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._read_queue.put_nowait, (msg.topic, payload))
        self._loop.call_soon_threadsafe(self._resolve_test, msg.topic, payload)

    def _resolve_test(self, topic, payload):
        event = self._pending_tests.get((topic, payload))
        if event is not None:
            event.set()
        if topic == self._full_sub_topic('dev/result'):
            try:
                reply = json.loads(payload)
                future = self._pending_requests.get(reply.get('id'))
                if future is not None and not future.done():
                    future.set_result(reply)
            except (ValueError, AttributeError):
                pass

    async def console_request(self, op, code=None, timeout=30, **parameters):
        request = {'id': uuid.uuid4().hex, 'op': op,
                   'expires': int(time.time()) + 60}
        request.update(parameters)
        if code is not None:
            if len(code.encode()) > 8192:
                raise ValueError('Console source exceeds 8192 bytes')
            request['code'] = code
        future = asyncio.get_running_loop().create_future()
        self._pending_requests[request['id']] = future
        try:
            await self.publish('dev/request', json.dumps(request))
            return await asyncio.wait_for(future, timeout)
        finally:
            self._pending_requests.pop(request['id'], None)

    @staticmethod
    def show_reply(reply):
        if reply.get('output'):
            print(reply['output'], end='')
        if reply.get('ok'):
            if reply.get('result') is not None:
                print(reply['result'])
        else:
            print('Device error:', reply.get('error'))

    async def console_once(self, op, code=None, **parameters):
        await self.run_tasks()
        try:
            reply = await self.console_request(op, code, timeout=300 if op == 'update_stage' else 30, **parameters)
            self.show_reply(reply)
            if not reply.get('ok'):
                raise RuntimeError('Remote execution failed')
            return reply
        finally:
            await self.cancel_tasks()

    async def upload_bundle(self, directory):
        root = Path(directory).resolve()
        manifest_text = (root / 'manifest.json').read_text()
        manifest = json.loads(manifest_text)
        digest = hashlib.sha256(manifest_text.encode()).hexdigest()
        for item in manifest['files']:
            path = root / item['path']
            if path.resolve().parent != root or path.name != item['path']:
                raise ValueError('Bundle contains an unsafe path')
            data = path.read_bytes()
            if len(data) != item['size'] or hashlib.sha256(data).hexdigest() != item['sha256']:
                raise ValueError('Local bundle integrity mismatch: ' + item['path'])
        reply = await self.console_request('update_status')
        if not reply['ok']:
            raise RuntimeError(reply.get('error'))
        existing = reply['result'].get('upload')
        if existing and existing['sha256'] != digest:
            raise ValueError('A different upload is active; use update abort to discard it')
        transfer_id = existing['id'] if existing else uuid.uuid4().hex
        reply = await self.console_request('update_begin', transfer_id=transfer_id,
                                           manifest=manifest_text, sha256=digest)
        if not reply['ok']:
            raise RuntimeError(reply.get('error'))
        offsets = reply['result']['offsets']
        for item in manifest['files']:
            offset = offsets[item['path']]
            with (root / item['path']).open('rb') as file:
                file.seek(offset)
                while offset < item['size']:
                    block = file.read(1024)
                    for attempt in range(3):
                        try:
                            reply = await self.console_request('update_chunk', transfer_id=transfer_id,
                                                               path=item['path'], offset=offset,
                                                               data=base64.b64encode(block).decode())
                            break
                        except TimeoutError:
                            if attempt == 2:
                                raise
                    if not reply['ok']:
                        raise RuntimeError(reply.get('error'))
                    if reply['result']['offset'] != offset + len(block):
                        raise RuntimeError('Unexpected device upload offset')
                    offset += len(block)
            print('[UPLOAD]: %s: %d/%d bytes received' % (item['path'], offset, item['size']))
        reply = await self.console_request('update_finish', timeout=60, transfer_id=transfer_id)
        self.show_reply(reply)
        if not reply['ok']:
            raise RuntimeError(reply.get('error'))
        print('[UPLOAD]: all file hashes verified; staged only, activation is explicit')
        return reply

    async def upload_once(self, directory):
        await self.run_tasks()
        try:
            return await self.upload_bundle(directory)
        finally:
            await self.cancel_tasks()

    async def self_test(self):
        await self.run_tasks()
        topic = self._full_sub_topic('diagnostic/host_test')
        payload = 'host-test-' + uuid.uuid4().hex
        event = asyncio.Event()
        self._pending_tests[(topic, payload)] = event
        try:
            await asyncio.wait_for(self._connected.wait(), 20)
            info = self._mqtt.publish(topic, payload, qos=1, retain=False)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError('Diagnostic publish failed')
            await asyncio.wait_for(event.wait(), 15)
            print('[TEST]: PASS: broker authentication and publish/subscribe round trip')
        finally:
            self._pending_tests.pop((topic, payload), None)
            await self.cancel_tasks()

    async def read(self):
        while True:
            topic, payload = await self._read_queue.get()
            if topic.endswith('/in/dev/request'):
                continue
            if topic == self._full_sub_topic('dev/result'):
                try:
                    if json.loads(payload).get('id') in self._pending_requests:
                        continue
                except (ValueError, AttributeError):
                    pass
            print(f"[MQTT]: recv [{topic}] -> {payload}", flush=True)

    async def publish(self, topic: str, payload: str):
        await asyncio.wait_for(self._connected.wait(), 20)
        full_topic = self._full_pub_topic(topic)

        def _publish_blocking():
            info = self._mqtt.publish(full_topic, payload, qos=1, retain=False)
            info.wait_for_publish(timeout=15)
            if not info.is_published():
                raise TimeoutError('Broker did not acknowledge publish within 15 seconds')
            return info.rc

        rc = await asyncio.to_thread(_publish_blocking)
        if rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"publish failed with rc={rc}")
        if topic != 'dev/request':
            print(f"[MQTT]: sent [{full_topic}] -> {payload}", flush=True)

    async def run_tasks(self):
        self._loop = asyncio.get_running_loop()
        self._mqtt.connect_async(self._host, self._port, keepalive=30)
        self._mqtt.loop_start()
        self._read_task = asyncio.create_task(self.read())

    async def cancel_tasks(self):
        tasks = []
        if self._read_task is not None:
            self._read_task.cancel()
            tasks.append(self._read_task)
            self._read_task = None
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        self._mqtt.loop_stop()
        self._mqtt.disconnect()

    async def run(self):
        await self.run_tasks()
        try:
            await asyncio.Event().wait()
        finally:
            await self.cancel_tasks()

    async def interactive(self):
        await self.run_tasks()
        try:
            await asyncio.wait_for(self._connected.wait(), 20)
            self._setup_readline_completion()
            print("[MQTT]: commands: topics | pub <topic> <payload> | request <topic> | status | eval <expression> | exec <code> | run <file.py> | clear | update <action> | quit", flush=True)
            while True:
                try:
                    raw = await asyncio.to_thread(input, "mqtt> ")
                except EOFError:
                    break
                line = raw.strip()
                if not line:
                    continue
                if line == "quit":
                    break
                if line.startswith('update '):
                    try:
                        if line.startswith('update upload '):
                            await self.upload_bundle(line[len('update upload '):])
                            continue
                        parts = line.split()
                        action = parts[1]
                        if action == 'stage' and len(parts) == 4:
                            reply = await self.console_request('update_stage', timeout=300, url=parts[2], sha256=parts[3])
                        elif action in ('status', 'activate', 'confirm', 'rollback', 'reboot', 'abort') and len(parts) == 2:
                            reply = await self.console_request('update_' + action)
                        else:
                            raise ValueError('Use update upload DIRECTORY, update status|activate|confirm|rollback|reboot|abort, or update stage HTTPS_URL MANIFEST_SHA256')
                        self.show_reply(reply)
                    except (TimeoutError, OSError, ValueError, RuntimeError) as exc:
                        print('Update request failed:', str(exc) or 'Timed out; inspect update status before retrying')
                    continue
                if line in ('status', 'clear') or line.startswith(('eval ', 'exec ', 'run ')):
                    try:
                        op, _, code = line.partition(' ')
                        if op == 'run':
                            code = Path(code).read_text()
                            op = 'exec'
                        reply = await self.console_request(op, code if code else None)
                        self.show_reply(reply)
                    except (TimeoutError, OSError, ValueError) as exc:
                        print('Console request failed:', str(exc) or 'Timed out; execution outcome is unknown')
                    continue
                if line == "topics":
                    for topic in self._topic_paths:
                        sub_topic = self._full_sub_topic(topic)
                        pub_topic = self._full_pub_topic(topic)
                        is_request = topic in self._request_topic_paths
                        req = " | request" if is_request else ""
                        print(f"sub: {sub_topic} | pub: {pub_topic}{req}", flush=True)
                    continue
                if line.startswith("request "):
                    _, topic = line.split(" ", 1)
                    topic = topic.strip()
                    if not topic:
                        print("[MQTT]: usage request <topic>", flush=True)
                        continue
                    if topic not in self._request_topic_paths:
                        print("[MQTT]: topic does not support request", flush=True)
                        continue
                    await self.publish(topic, "request")
                    continue
                if line.startswith("pub "):
                    _, remainder = line.split(" ", 1)
                    parts = remainder.split(" ", 1)
                    if len(parts) != 2:
                        print("[MQTT]: usage pub <topic> <json-or-text>", flush=True)
                        continue

                    topic, payload = parts
                    payload = payload.strip()
                    if payload.startswith("{") or payload.startswith("["):
                        try:
                            payload = json.dumps(json.loads(payload))
                        except json.JSONDecodeError:
                            pass
                    await self.publish(topic, payload)
                    continue

                print("[MQTT]: unknown command", flush=True)
        finally:
            self._teardown_readline_completion()
            await self.cancel_tasks()

    def _setup_readline_completion(self):
        if readline is None:
            return
        rl = readline

        topic_completions = [f"pub {topic} " for topic in self._topic_paths]
        request_completions = [f"request {topic}" for topic in self._request_topic_paths]
        self._completions = ["topics", "quit", "pub ", "request ", "status", "eval ", "exec ", "run ", "clear", "update status", "update stage ", "update upload ", "update abort", "update activate", "update confirm", "update rollback", "update reboot"] + topic_completions + request_completions

        def completer(text: str, state: int):
            line = rl.get_line_buffer()
            starts = [entry for entry in self._completions if entry.startswith(line) or entry.startswith(text)]
            if state < len(starts):
                return starts[state]
            return None

        rl.set_completer(completer)
        rl.parse_and_bind("tab: complete")

    def _teardown_readline_completion(self):
        if readline is None:
            return
        readline.set_completer(None)


async def main_async(
    host: str,
    port: int,
    things_file: str,
    subscribe_prefix: str,
    publish_prefix: str,
    monitor_root: str,
    client_id: Optional[str],
    interactive: bool,
    username: str = "",
    password: str = "",
    tls: bool = True,
    ca_file: Optional[str] = None,
    self_test: bool = False,
    console_op: Optional[str] = None,
    console_code: Optional[str] = None,
    update: Optional[str] = None,
    manifest_url: Optional[str] = None,
    manifest_sha256: Optional[str] = None,
    upload: Optional[str] = None,
):
    client = AsyncMqttClient(
        host=host,
        port=port,
        things_file=things_file,
        subscribe_prefix=subscribe_prefix,
        publish_prefix=publish_prefix,
        monitor_root=monitor_root,
        client_id=client_id,
        username=username,
        password=password,
        tls=tls,
        ca_file=ca_file,
    )
    if upload:
        await client.upload_once(upload)
    elif update:
        parameters = {'url': manifest_url, 'sha256': manifest_sha256} if update == 'stage' else {}
        await client.console_once('update_' + update, **parameters)
    elif console_op:
        await client.console_once(console_op, console_code)
    elif self_test:
        await client.self_test()
    elif interactive:
        await client.interactive()
    else:
        await client.run()


@app.command()
def main(
    host: str = typer.Option("", help="Override broker host from credentials"),
    port: int = typer.Option(0, help="Override broker port from credentials"),
    credentials_file: str = typer.Option("src/credentials.py", help="Local, Git-ignored credentials"),
    device: str = typer.Option("2CCF67D1D2BD", help="Pico MAC address / topic root"),
    ca_file: Optional[str] = typer.Option(None, help="Optional CA PEM; defaults to system trust store"),
    self_test: bool = typer.Option(False, help="Test broker round trip without sending device commands"),
    status: bool = typer.Option(False, help="Read the Pico console status"),
    evaluate: Optional[str] = typer.Option(None, '--eval', help="Evaluate Python on the Pico"),
    execute: Optional[str] = typer.Option(None, '--exec', help="Execute Python on the Pico"),
    run_file: Optional[str] = typer.Option(None, '--run', help="Execute a local Python file in Pico RAM"),
    update: Optional[str] = typer.Option(None, help="Application update: status, stage, abort, activate, confirm, rollback, reboot"),
    manifest_url: Optional[str] = typer.Option(None, help="HTTPS manifest URL for update stage"),
    manifest_sha256: Optional[str] = typer.Option(None, help="Expected SHA-256 of the manifest"),
    upload: Optional[str] = typer.Option(None, help="Upload a bundle directory over MQTT; no HTTPS server needed"),
    things_file: str = typer.Option("src/things.py", help="Path to things.py"),
    filter_by_alias: str = typer.Option(
        "",
        "--filter-by-alias",
        help="Alias preset (e.g. fermentator_fridge)",
    ),
    subscribe_prefix: str = typer.Option("", help="Prefix for subscribed topics"),
    publish_prefix: str = typer.Option("", help="Prefix for published topics"),
    client_id: str = typer.Option(
        f"host-client-{int(time.time())}",
        help="MQTT client id",
    ),
    interactive: bool = typer.Option(False, help="Start interactive REPL mode"),
):
    # Read literal assignments without importing or executing a credentials file.
    tree = ast.parse(Path(credentials_file).read_text())
    config = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    config[target.id] = ast.literal_eval(node.value)
    host = host or config['server']
    tls = config.get('ssl', True)
    if not tls:
        raise typer.BadParameter('This remote test client requires ssl = True in credentials')
    port = port or config.get('port', 8883)
    monitor_root = device
    if filter_by_alias:
        if filter_by_alias not in ALIAS_FILTERS:
            known = ", ".join(sorted(ALIAS_FILTERS.keys()))
            raise typer.BadParameter(f"Unknown alias '{filter_by_alias}'. Known: {known}")
        mac = ALIAS_FILTERS[filter_by_alias]
        monitor_root = mac
        if not subscribe_prefix:
            subscribe_prefix = f"{mac}/out"
        if not publish_prefix:
            publish_prefix = f"{mac}/in"
        print(
            f"[MQTT]: using alias filter {filter_by_alias} ({mac})",
            flush=True,
        )

    if not monitor_root:
        raise typer.BadParameter('Provide a device topic root with --device')
    subscribe_prefix = subscribe_prefix or f'{monitor_root}/out'
    publish_prefix = publish_prefix or f'{monitor_root}/in'
    if sum((status, evaluate is not None, execute is not None, run_file is not None, self_test, interactive, update is not None, upload is not None)) > 1:
        raise typer.BadParameter('Choose one operation or interactive mode')
    if update is not None and update not in ('status', 'stage', 'activate', 'confirm', 'rollback', 'reboot', 'abort'):
        raise typer.BadParameter('Unknown update operation')
    if update == 'stage' and (not manifest_url or not manifest_sha256):
        raise typer.BadParameter('--update stage requires --manifest-url and --manifest-sha256')
    console_op = 'status' if status else 'eval' if evaluate is not None else 'exec' if execute is not None or run_file is not None else None
    console_code = Path(run_file).read_text() if run_file is not None else evaluate if evaluate is not None else execute

    asyncio.run(
        main_async(
            host=host,
            port=port,
            things_file=things_file,
            subscribe_prefix=subscribe_prefix,
            publish_prefix=publish_prefix,
            monitor_root=monitor_root,
            client_id=client_id,
            interactive=interactive,
            username=config.get('username', ''),
            password=config.get('password', ''),
            tls=tls,
            ca_file=ca_file,
            self_test=self_test,
            console_op=console_op,
            console_code=console_code,
            update=update,
            manifest_url=manifest_url,
            manifest_sha256=manifest_sha256,
            upload=upload,
        )
    )


if __name__ == "__main__":
    try:
        app()
    except TimeoutError:
        print('Timed out waiting for the broker or device. Execution outcome is unknown; do not blindly repeat side-effecting commands.')
        raise SystemExit(1)
