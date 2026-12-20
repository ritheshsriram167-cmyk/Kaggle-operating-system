import asyncio
import secrets
import unittest
from unittest.mock import patch

from aiohttp import ClientSession, WSServerHandshakeError

from kdesktop import gateway

ORIGIN = "https://kkb-production.jupyter-proxy.kaggle.net"


class Display:
    """A tiny RFB peer in memory. No VNC or X server is started."""
    def __init__(self):
        self.reader = asyncio.StreamReader()
        self.reader.feed_data(b"RFB 003.")
        self.reader.feed_data(b"008\n")
        self.received = []
        self.closed = asyncio.Event()

    def write(self, chunk):
        self.received.append(chunk)
        self.reader.feed_data(b"\x01\x02" if chunk.startswith(b"RFB") else b"echo " + chunk)

    async def drain(self):
        pass

    def close(self):
        self.closed.set()
        self.reader.feed_eof()

    async def wait_closed(self):
        await self.closed.wait()


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.password = secrets.token_urlsafe(24)
        self.vnc = secrets.token_urlsafe(6)
        self.displays = []

        async def connect(path):
            self.assertEqual(path, "private.sock")
            peer = Display()
            self.displays.append(peer)
            return peer.reader, peer

        fake = patch.object(asyncio, "open_unix_connection", connect, create=True)
        fake.start()
        self.addCleanup(fake.stop)
        app = gateway.application("private.sock", gateway.fingerprint(self.password), self.vnc)
        self.runner, self.port = await gateway.listen(app)
        self.addAsyncCleanup(self.runner.cleanup)
        self.url = f"http://127.0.0.1:{self.port}"
        self.client = ClientSession()
        self.addAsyncCleanup(self.client.close)

    def ws(self, origin=ORIGIN):
        return self.client.ws_connect(self.url + "/connect", origin=origin)

    async def test_static_scope_and_headers(self):
        self.assertEqual(self.runner.addresses, [("127.0.0.1", self.port)])
        for name in ("/", "/viewer.js", "/style.css", "/novnc/core/rfb.js"):
            async with self.client.get(self.url + name) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
                self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
                body = await response.text()
                self.assertNotIn(self.password, body)
                self.assertNotIn(self.vnc, body)
        for name in ("/desktop.py", "/.git/config", "/novnc/../../vnc.passwd", "/desktop.log"):
            async with self.client.get(self.url + name) as response:
                self.assertEqual(response.status, 404)

    async def test_failed_login_does_not_reach_display(self):
        for origin in (None, "null", "http://[invalid", "http://kkb-production.jupyter-proxy.kaggle.net",
                       ORIGIN + ".example.com", "https://example.org"):
            with self.assertRaises(WSServerHandshakeError):
                async with self.ws(origin):
                    self.fail("unexpected WebSocket connection")
        for _ in range(6):
            async with self.ws() as ws:
                await ws.send_str("wrong")
                self.assertEqual(await ws.receive_str(), "denied")
        async with self.ws() as ws:
            await ws.send_str(self.password)
            self.assertEqual(await ws.receive_str(), "busy")
        self.assertEqual(self.displays, [])

    async def test_binary_cannot_bypass_login(self):
        async with self.ws() as ws:
            await ws.send_bytes(self.password.encode())
            self.assertEqual(await ws.receive_str(), "denied")
        self.assertEqual(self.displays, [])

    async def test_binary_relay_and_disconnect(self):
        async with self.ws() as ws:
            await ws.send_str(self.password)
            self.assertEqual(await ws.receive_json(), {"password": self.vnc})
            self.assertEqual(await ws.receive_bytes(), b"RFB 003.008\n")
            await ws.send_bytes(b"input")
            self.assertEqual(await ws.receive_bytes(), b"echo input")
        await asyncio.wait_for(self.displays[0].closed.wait(), 2)

    async def test_self_check(self):
        await asyncio.wait_for(gateway.verify(self.port, self.password), 4)
        self.assertEqual(self.displays[0].received, [b"RFB 003.008\n"])
