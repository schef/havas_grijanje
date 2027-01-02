import asyncio
import binascii
import errno
import importlib.util
from pathlib import Path
import socket
import struct
import sys
import time
import types
import unittest
from unittest.mock import patch


class Socket:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class ReconnectTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.address = '192.0.2.1'
        self.lookups = []
        def resolve(host, port, *args):
            self.lookups.append((host, port))
            return [(2, 1, 6, '', (self.address, port))]
        self.network = types.SimpleNamespace(getaddrinfo=resolve, SOCK_STREAM=socket.SOCK_STREAM)
        modules = patch.dict(sys.modules, {
            'usocket': self.network, 'ustruct': struct, 'ubinascii': binascii,
            'utime': types.SimpleNamespace(ticks_ms=lambda: int(time.monotonic() * 1000), ticks_diff=lambda a, b: a - b),
            'uerrno': errno, 'micropython': types.SimpleNamespace(const=lambda x: x),
            'wlan': types.SimpleNamespace(check_link=lambda: True),
        })
        modules.start()
        self.addCleanup(modules.stop)
        path = Path(__file__).resolve().parents[1] / 'src/lib_mqtt_as.py'
        spec = importlib.util.spec_from_file_location('mqtt_reconnect_test', path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def client(self):
        client = self.module.MQTTClient(client_id='test', server='broker.example', port=8883)
        client._has_connected = True
        async def idle(*args):
            pass
        client._wifi_handler = client._connect_handler = idle
        client._handle_msg = client._keep_alive = idle
        return client

    async def test_reconnect_resolves_changed_broker_address(self):
        client = self.client()
        addresses = []
        async def connect(clean):
            client._sock = Socket()
            addresses.append(client._addr)
        client._connect = connect
        await client.connect()
        old_socket = client._sock
        self.address = '192.0.2.2'
        await client.connect()
        self.assertEqual(addresses, [('192.0.2.1', 8883), ('192.0.2.2', 8883)])
        self.assertTrue(old_socket.closed)
        self.assertEqual(len(self.lookups), 2)
        self.assertTrue(client.is_connected())
        self.assertFalse(client._in_connect)

    async def test_failed_connection_closes_socket_and_refreshes_dns_on_retry(self):
        client = self.client()
        failed_socket = Socket()
        async def fail(clean):
            client._sock = failed_socket
            raise OSError('TCP or TLS failed')
        client._connect = fail
        with self.assertRaises(OSError):
            await client.connect()
        self.assertTrue(failed_socket.closed)
        self.assertIsNone(client._sock)
        self.assertFalse(client._in_connect)
        self.assertFalse(client.is_connected())
        self.assertEqual(client.connection_failures, 1)
        self.address = '192.0.2.3'
        async def success(clean):
            client._sock = Socket()
        client._connect = success
        await client.connect()
        self.assertEqual(client._addr, ('192.0.2.3', 8883))
        self.assertEqual(client.connection_attempts, 2)
        self.assertIsNone(client.last_connect_error)

    async def test_dns_failure_does_not_leave_connecting_state(self):
        client = self.client()
        def fail(*args):
            raise OSError('DNS unavailable')
        self.network.getaddrinfo = fail
        with self.assertRaises(OSError):
            await client.connect()
        self.assertFalse(client._in_connect)
        self.assertFalse(client.is_connected())
        self.assertIsNone(client._sock)

    async def test_cancelled_handshake_closes_socket(self):
        client = self.client()
        entered = asyncio.Event()
        sock = Socket()
        async def blocked(clean):
            client._sock = sock
            entered.set()
            await asyncio.Event().wait()
        client._connect = blocked
        task = asyncio.create_task(client.connect())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(sock.closed)
        self.assertFalse(client._in_connect)

    async def test_handshake_has_thirty_second_deadline(self):
        client = self.client()
        async def handshake(clean):
            pass
        client._connect = handshake
        async def timeout(coroutine, seconds):
            self.assertEqual(seconds, 30)
            coroutine.close()
            raise asyncio.TimeoutError()
        with patch.object(asyncio, 'wait_for', timeout):
            with self.assertRaises(asyncio.TimeoutError):
                await client.connect()
        self.assertFalse(client._in_connect)

    async def test_supervisor_survives_non_oserror_and_retries(self):
        client = self.client()
        attempts = []
        delays = []
        async def connect():
            attempts.append(True)
            if len(attempts) == 1:
                raise ValueError('Temporary connection error')
            client._isconnected = True
            client._has_connected = False
        async def sleep(seconds):
            delays.append(seconds)
        client.connect = connect
        with patch.object(asyncio, 'sleep', sleep):
            await client._keep_connected()
        self.assertEqual(len(attempts), 2)
        self.assertIn(10, delays)

    async def test_previous_tasks_cannot_disconnect_new_session(self):
        client = self.client()
        client._connection_generation = 2
        client._isconnected = True
        await self.module.MQTTClient._handle_msg(client, 1)
        await self.module.MQTTClient._keep_alive(client, 1)
        self.assertTrue(client.is_connected())

    async def test_receive_exception_triggers_reconnection(self):
        client = self.client()
        client._isconnected = True
        async def broken_message():
            raise ValueError('Bad packet')
        client.wait_msg = broken_message
        await self.module.MQTTClient._handle_msg(client, 0)
        self.assertFalse(client.is_connected())

    async def test_closed_socket_is_a_retryable_io_error(self):
        client = self.client()
        client._in_connect = True
        with self.assertRaises(OSError):
            await client._as_read(1)
        with self.assertRaises(OSError):
            await client._as_write(b'test')
        with self.assertRaises(OSError):
            await client.wait_msg()

    async def test_handshake_holds_io_lock(self):
        client = self.client()
        async def handshake(clean):
            self.assertTrue(client.lock.locked())
            self.assertTrue(client._in_connect)
        client._connect = handshake
        await client.connect()
        self.assertFalse(client.lock.locked())
