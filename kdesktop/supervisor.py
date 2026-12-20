"""Manage only the processes started for this desktop.

Adapts the startup sequence of M5Devs' kaggle_desktop.ipynb and the
Unix-socket arguments of Jupyter Remote Desktop Proxy. See SOURCES.md.
"""
import asyncio
import json
import os
import secrets
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

from .gateway import application, fingerprint, listen, verify
from .runtime import lock, require_kaggle
from .storage import choose_scratch, environment, prepare_home


def free_display():
    for number in range(90, 200):
        if not any(Path(p).exists() for p in (
            f"/tmp/.X{number}-lock", f"/tmp/.X11-unix/X{number}"
        )):
            return f":{number}"
    raise RuntimeError("No free X display found")


def vnc_command(runtime, display, geometry):
    # Adapted from jupyter_remote_desktop_proxy/setup_websockify.py
    # Copyright 2019 University of Dundee, BSD-3-Clause.
    return [
        "Xtigervnc", display, "-rfbunixpath", runtime / "rfb.sock", "-rfbport", "-1",
        "-rfbunixmode", "0600", "-geometry", geometry, "-depth", "24",
        "-SecurityTypes", "VncAuth", "-PasswordFile", runtime / "vnc.passwd",
        "-auth", runtime / "Xauthority", "-nolisten", "tcp", "-localhost",
        "-noreset", "-AlwaysShared", "-FrameRate", "30", "-desktop", "Kaggle XFCE",
    ]


def credentials(runtime, env):
    # Password files and X cookies are private. Neither is passed on a command line.
    xauth = runtime / "Xauthority"
    xauth.touch(mode=0o600)
    subprocess.run(
        ["xauth", "-q", "-f", xauth], env=env, check=True,
        input=f"add {env['DISPLAY']} MIT-MAGIC-COOKIE-1 {secrets.token_hex(16)}\n",
        text=True,
    )
    password = secrets.token_urlsafe(6)  # VncAuth accepts exactly eight significant bytes.
    encoded = subprocess.run(["tigervncpasswd", "-f"], env=env, check=True,
                             input=(password + "\n").encode(), stdout=subprocess.PIPE)
    if len(encoded.stdout) != 8:
        raise RuntimeError("Could not create a VNC password file")
    (runtime / "vnc.passwd").write_bytes(encoded.stdout)
    return password


def check_x(env, session=False):
    args = ["xprop", "-root", "_NET_SUPPORTING_WM_CHECK"] if session else ["xdpyinfo"]
    result = subprocess.run(args, env=env, capture_output=True, timeout=3)
    return result.returncode == 0 and (not session or b"window id # 0x" in result.stdout)


async def wait_ready(processes, env, session=False):
    deadline = time.monotonic() + (35 if session else 15)
    while time.monotonic() < deadline:
        if any(p.poll() is not None for p in processes):
            raise RuntimeError("A desktop process exited during startup")
        if check_x(env, session):
            return
        await asyncio.sleep(0.25)
    raise RuntimeError("Timed out waiting for " + ("xfwm4" if session else "X11"))


def terminate(process):
    # Each child owns a separate process group. Never kill by executable name.
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)
    except ProcessLookupError:
        pass


async def serve(runtime, geometry, password):
    repo_dir = Path(os.environ.get("KAGGLE_DESKTOP_REPO", Path(__file__).resolve().parents[1]))
    py_exe = os.environ.get("KAGGLE_DESKTOP_PYTHON", sys.executable)
    home = prepare_home(choose_scratch(runtime), repo=repo_dir, python_bin=py_exe)
    display = free_display()
    env = environment(home, runtime, display)
    sock = runtime / "rfb.sock"
    files = ["ready.json", "ready.tmp", "rfb.sock", "vnc.passwd", "Xauthority"]
    children = []
    runner = None
    stopped = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stopped.set)

    def clean():
        for name in files:
            (runtime / name).unlink(missing_ok=True)

    def launch(args):
        children.append(subprocess.Popen(
            args, env=env, cwd=home, start_new_session=True, stdin=subprocess.DEVNULL
        ))

    clean()
    try:
        internal = credentials(runtime, env)
        launch(vnc_command(runtime, display, geometry))
        await wait_ready(children, env)
        if not sock.is_socket() or stat.S_IMODE(sock.stat().st_mode) != 0o600:
            raise RuntimeError("TigerVNC did not create an owner-only Unix socket")
        subprocess.run(["xset", "s", "off"], env=env, check=True)
        launch(["dbus-run-session", "--", "xfce4-session"])
        await wait_ready(children, env, session=True)
        runner, port = await listen(application(sock, fingerprint(password), internal))
        await asyncio.wait_for(verify(port, password), 12)
        state = {"port": port, "home": str(home), "display": display, "geometry": geometry}
        (runtime / "ready.tmp").write_text(json.dumps(state))
        (runtime / "ready.tmp").replace(runtime / "ready.json")
        while not stopped.is_set() and not (runtime / "stop").exists():
            if any(p.poll() is not None for p in children):
                print("Desktop session ended.", flush=True)
                break
            await asyncio.sleep(0.4)
    finally:
        try:
            if runner:
                await runner.cleanup()
        finally:
            for process in reversed(children):
                terminate(process)
            clean()


def main():
    runtime = require_kaggle()
    with lock(runtime / "live.lock") as acquired:
        if not acquired:
            raise RuntimeError("Desktop already running")
        password = sys.stdin.buffer.readline().decode().rstrip("\n")
        if not 16 <= len(password) <= 256:
            raise RuntimeError("Missing desktop passphrase")
        asyncio.run(serve(runtime, sys.argv[1], password))


if __name__ == "__main__":
    main()
