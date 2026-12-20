"""Loopback-only noVNC gateway behind the session's Jupyter Server Proxy."""
import asyncio
import hashlib
import hmac
import re
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientSession, WSMsgType, web

ROOT = Path(__file__).resolve().parents[1]
KAGGLE_ORIGIN = re.compile(r"https://(?:[a-z0-9-]+\.)*jupyter-proxy\.kaggle\.net")
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; connect-src 'self' wss://*.jupyter-proxy.kaggle.net; "
        "img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    ),
}


def fingerprint(password):
    # Short-lived in-memory comparison only. No password database.
    return hashlib.sha256(password.encode("utf-8")).digest()


def assets():
    files = {}
    for name in ("index.html", "viewer.js", "style.css"):
        files["/" + name] = (ROOT / "web" / name).read_bytes()
    files["/"] = files["/index.html"]
    dist = ROOT / "third_party" / "novnc"
    for folder in ("core", "vendor"):
        for path in (dist / folder).rglob("*.js"):
            if path.resolve().is_relative_to(dist):
                files["/novnc/" + path.relative_to(dist).as_posix()] = path.read_bytes()
    if "/novnc/core/rfb.js" not in files:
        raise RuntimeError("Missing noVNC sources. Copy the entire repository.")
    return files


async def relay(ws, reader, writer):
    async def upstream():
        async for message in ws:
            if message.type != WSMsgType.BINARY:
                return
            writer.write(message.data)
            await writer.drain()

    async def downstream():
        while chunk := await reader.read(65536):
            await ws.send_bytes(chunk)

    tasks = [asyncio.create_task(coro()) for coro in (downstream, upstream)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _origin_summary(value):
    if not value:
        return "missing"
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "invalid"
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return "invalid"


def application(socket_path, expected, vnc_password):
    files = assets()
    failures = deque()
    app = web.Application()

    async def static(request):
        path = request.path
        if path not in files:
            raise web.HTTPNotFound()
        mime = {".css": "text/css", ".js": "text/javascript"}.get(
            Path(path).suffix, "text/html"
        )
        return web.Response(body=files[path], content_type=mime, headers=HEADERS)

    async def connect(request):
        origin = request.headers.get("Origin", "")
        if not KAGGLE_ORIGIN.fullmatch(origin):
            print(f"Rejected /connect origin: {_origin_summary(origin)}", flush=True)
            raise web.HTTPForbidden()
        # Keep the desktop passphrase out of paths, cookies and request headers.
        ws = web.WebSocketResponse(compress=False, max_msg_size=2**20)
        await ws.prepare(request)
        try:
            first = await ws.receive(timeout=12)
            now = time.monotonic()
            while failures and now - failures[0] > 60:
                failures.popleft()
            if len(failures) >= 6:
                await ws.send_str("busy")
            elif (first.type != WSMsgType.TEXT or len(first.data) > 256 or
                  not hmac.compare_digest(fingerprint(first.data), expected)):
                failures.append(now)
                await ws.send_str("denied")
            else:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_unix_connection(socket_path), timeout=5
                )
                try:
                    # A separate, internal VNC credential is generated on each launch.
                    await ws.send_json({"password": vnc_password})
                    await relay(ws, reader, writer)
                finally:
                    writer.close()
                    await writer.wait_closed()
        except (OSError, asyncio.TimeoutError) as error:
            print(f"Gateway /connect error: {type(error).__name__}", flush=True)
        finally:
            await ws.close()
        return ws

    app.router.add_get("/connect", connect)
    app.router.add_get("/{path:.*}", static)
    return app


async def listen(app):
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        return runner, runner.addresses[0][1]
    except BaseException:
        await runner.cleanup()
        raise


async def verify(port, password):
    """Check the real browser-to-VNC path inside the container up to VNC auth."""
    base = f"http://127.0.0.1:{port}"
    origin = "https://kkb-production.jupyter-proxy.kaggle.net"
    async with ClientSession() as client:
        for name in ("/", "/novnc/core/rfb.js"):
            async with client.get(base + name, allow_redirects=False) as response:
                if response.status != 200 or not await response.read():
                    raise RuntimeError(f"Viewer resource unavailable: {name}")
        async with client.ws_connect(base + "/connect", origin=origin) as ws:
            await ws.send_str(password)
            reply = await ws.receive_str()
            if reply in ("denied", "busy"):
                raise RuntimeError(f"Desktop login {reply}. Check the secret or wait one minute.")
            buf = bytearray()

            async def read(size):
                while len(buf) < size:
                    buf.extend(await ws.receive_bytes())
                data = bytes(buf[:size])
                del buf[:size]
                return data

            if await read(12) != b"RFB 003.008\n":
                raise RuntimeError("TigerVNC did not return an RFB 3.8 greeting")
            await ws.send_bytes(b"RFB 003.008\n")
            if await read(2) != b"\x01\x02":
                raise RuntimeError("Expected only password-protected VNC authentication")
