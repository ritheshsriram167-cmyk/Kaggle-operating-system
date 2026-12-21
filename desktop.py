#!/usr/bin/env python3
"""Kaggle-only XFCE desktop. Run 'python desktop.py --help' for usage."""
import argparse
import asyncio
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True

from kdesktop.runtime import lock, require_kaggle, running
from kdesktop.storage import OUTPUT, choose_scratch, environment, space, toolchain

ROOT = Path(__file__).resolve().parent
# Adapted from M5Devs' GPLv3 kaggle_desktop.ipynb, cells 1 and 3–5.
# Install only inside the active notebook. No package changes to the host.
PACKAGES = (
    "xfce4", "xfce4-terminal", "xfce4-taskmanager", "xfce4-screenshooter",
    "xfce4-whiskermenu-plugin", "thunar", "tumbler", "mousepad", "ristretto",
    "xarchiver", "evince", "tigervnc-standalone-server", "tigervnc-tools",
    "dbus-x11", "dbus-daemon", "xauth", "x11-utils", "x11-xserver-utils",
    "xdg-user-dirs", "ca-certificates", "gnupg", "libpci3", "git", "zstd",
    "libnss3", "libnspr4", "libcups2", "libdrm2", "libgbm1",
    "fonts-dejavu", "fonts-liberation", "fonts-noto-core", "fonts-noto-color-emoji",
    "arc-theme", "papirus-icon-theme",
)
TOOLS = (
    "Xtigervnc", "tigervncpasswd", "xauth", "xprop", "xdpyinfo", "xset",
    "dbus-run-session", "xfce4-session", "xfce4-panel", "xfdesktop", "xfwm4",
    "xfce4-terminal", "thunar", "mousepad", "ristretto", "evince", "xarchiver",
    "xfce4-taskmanager", "xfce4-screenshooter", "xdg-user-dir", "git", "zstd",
)
MOZILLA_KEY_URL = "https://packages.mozilla.org/apt/repo-signing-key.gpg"
MOZILLA_KEY_FPR = "35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3"
MOZILLA_KEYRING = Path("/etc/apt/keyrings/packages.mozilla.org.asc")
MOZILLA_LIST = Path("/etc/apt/sources.list.d/mozilla.list")
MOZILLA_PREFS = Path("/etc/apt/preferences.d/mozilla")


def resolution(value):
    if re.fullmatch(r"\d{3,4}x\d{3,4}", value):
        width, height = map(int, value.split("x"))
        if 800 <= width <= 3840 and 600 <= height <= 2160:
            return value
    raise argparse.ArgumentTypeError("Choose WIDTHxHEIGHT between 800x600 and 3840x2160")


def read_secret():
    try:
        from kaggle_secrets import UserSecretsClient
        value = UserSecretsClient().get_secret("DESKTOP_PASSWORD")
    except Exception:
        raise RuntimeError(
            "Attach DESKTOP_PASSWORD in Add-ons > Secrets for this notebook. "
            "Use a unique random passphrase of 16–256 characters."
        ) from None
    if not isinstance(value, str) or not 16 <= len(value) <= 256 or not value.strip() or any(
        c in value for c in "\r\n\x00"
    ):
        raise RuntimeError("DESKTOP_PASSWORD must contain 16–256 characters on one line.")
    return value


def missing_tools():
    return [name for name in TOOLS if not shutil.which(name)]


def missing_packages():
    if not shutil.which("dpkg-query"):
        return []
    result = subprocess.run(
        ["dpkg-query", "-W", "-f=${binary:Package} ${db:Status-Abbrev}\n", *PACKAGES],
        capture_output=True, text=True,
    )
    installed = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].startswith("ii"):
            installed.add(parts[0].split(":")[0])
    return [pkg for pkg in PACKAGES if pkg not in installed]


def firefox_ready():
    binary = shutil.which("firefox")
    if not binary:
        return False
    try:
        path = Path(binary).resolve()
        if "/snap/" in path.as_posix():
            return False
        info = path.stat()
        with path.open("rb") as handle:
            head = handle.read(4)
            if head == b"\x7fELF":
                return True
            if info.st_size > 8192:
                return False
            data = head + handle.read(8192)
    except OSError:
        return False
    lower = data.lower()
    return b"snap" not in lower and b"firefox" in lower


def _write_public(path, data):
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o755)
    path.write_bytes(data)
    os.chmod(path, 0o644)


def setup_mozilla_repo():
    # Official Mozilla APT repo (.deb), avoiding Ubuntu's snap transitional package.
    print("Configuring official Mozilla APT repository for Firefox…", flush=True)
    with urllib.request.urlopen(MOZILLA_KEY_URL, timeout=30) as response:
        key_bytes = response.read(65537)
    if not key_bytes or len(key_bytes) > 65536:
        raise RuntimeError("Unexpected Mozilla signing key response size.")
    with tempfile.TemporaryDirectory() as gnupghome:
        os.chmod(gnupghome, 0o700)
        verify = subprocess.run(
            ["gpg", "--batch", "--no-tty", "--show-keys", "--with-colons"],
            input=key_bytes, capture_output=True, check=True,
            env=dict(os.environ, GNUPGHOME=gnupghome),
        )
    fingerprints = {
        line.split(":")[9]
        for line in verify.stdout.decode("utf-8", "replace").splitlines()
        if line.startswith("fpr:") and len(line.split(":")) > 9
    }
    if MOZILLA_KEY_FPR not in fingerprints:
        raise RuntimeError("Mozilla signing key fingerprint did not match expected value.")
    # Override umask(0077) so apt's unprivileged _apt user can read these files.
    _write_public(MOZILLA_KEYRING, key_bytes)
    _write_public(
        MOZILLA_LIST,
        f"deb [signed-by={MOZILLA_KEYRING}] https://packages.mozilla.org/apt mozilla main\n".encode(),
    )
    _write_public(
        MOZILLA_PREFS,
        b"Package: *\nPin: origin packages.mozilla.org\nPin-Priority: 1000\n",
    )


def _apt_run(env, *args):
    subprocess.run(
        ["apt-get", "-o", "Acquire::Retries=2", "-qq", *args],
        env=env, stdin=subprocess.DEVNULL, check=True, umask=0o022,
    )


def install():
    require_kaggle()
    need_tools = missing_tools()
    need_pkgs = missing_packages()
    need_firefox = not firefox_ready()
    if not need_tools and not need_pkgs and not need_firefox:
        print("Desktop packages and Firefox already installed.")
        return
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive", NEEDRESTART_MODE="a")
    if need_tools or need_pkgs:
        print("Installing desktop packages inside the Kaggle container…", flush=True)
        _apt_run(env, "update")
        _apt_run(env, "install", "-y", "--no-remove", "--no-install-recommends", *PACKAGES)
    if not firefox_ready():
        setup_mozilla_repo()
        print("Installing latest Firefox (.deb) inside the Kaggle container…", flush=True)
        _apt_run(env, "update")
        _apt_run(env, "install", "-y", "--no-remove", "--no-install-recommends", "firefox")
    missing = missing_tools()
    if missing:
        raise RuntimeError("Missing after apt install: " + ", ".join(missing))
    if not firefox_ready():
        raise RuntimeError("Firefox (.deb) was not installed properly.")


def ready(runtime):
    path = runtime / "ready.json"
    if running(runtime) and path.is_file():
        return json.loads(path.read_text())
    return None


def show(state):
    print(f"XFCE on {state['display']}   initial size {state['geometry']}")
    print(f"Temporary HOME   {state['home']}   {space(state['home'])}")
    print(f"Output staging   {OUTPUT}   {space(OUTPUT)}")
    print("ComfyUI          dock/menu icon (auto-installs on first launch) -> http://127.0.0.1:8188")
    print("Ollama / LM      Desktop & Whisker Menu icons (auto-install on first launch)")
    print("Resources/GPUs   python desktop.py resources   (or System Resources icon)")
    print("Open Run > Kaggle Jupyter Server. In a private browser tab, append")
    print(f"    /proxy/{state['port']}/")
    print("to the VS Code Compatible URL, retaining its existing /proxy prefix.")
    print("Sign in with DESKTOP_PASSWORD. Do not share the session URL.")


def stop(runtime):
    if not running(runtime):
        print("Desktop already stopped.")
        return
    (runtime / "stop").touch()
    deadline = time.monotonic() + 25
    while running(runtime):
        if time.monotonic() > deadline:
            raise RuntimeError("Supervisor still stopping. Check the desktop log and retry.")
        time.sleep(0.25)
    print("Desktop stopped. Temporary home retained for this session.")


def _maybe_install_extras(home, args):
    if getattr(args, "with_comfyui", False) or getattr(args, "with_ai", False):
        from kdesktop.comfyui import install_comfyui
        install_comfyui(home=home, python_bin=sys.executable)
    if getattr(args, "with_ollama", False) or getattr(args, "with_ai", False):
        from kdesktop.ai_tools import install_ollama
        install_ollama(home=home)
    if getattr(args, "with_lmstudio", False) or getattr(args, "with_ai", False):
        from kdesktop.ai_tools import install_lmstudio
        install_lmstudio(home=home)


def _wants_extras(args):
    return any(getattr(args, name, False) for name in ("with_comfyui", "with_ollama", "with_lmstudio", "with_ai"))


def start(runtime, args):
    active = ready(runtime)
    if active and args.action == "start":
        if _wants_extras(args):
            _maybe_install_extras(Path(active["home"]), args)
        show(active)
        return
    if running(runtime) and args.action != "restart":
        raise RuntimeError("Desktop is starting or stopping. Check status shortly.")
    password = read_secret()
    if importlib.util.find_spec("aiohttp") is None:
        raise RuntimeError("The notebook Python needs aiohttp. Use the standard Kaggle Python image.")
    if importlib.util.find_spec("jupyter_server_proxy") is None:
        raise RuntimeError("Jupyter Server Proxy is missing. Use a Kaggle image with the extension enabled.")
    scratch = choose_scratch(runtime)
    print(f"Selected temporary storage   {scratch}   {space(scratch)}")
    install()
    if args.action == "restart":
        stop(runtime)
    for name in ("stop", "ready.json"):
        (runtime / name).unlink(missing_ok=True)
    log = runtime / "desktop.log"
    supervisor_env = toolchain()
    supervisor_env.update(
        KAGGLE_KERNEL_RUN_TYPE=os.environ["KAGGLE_KERNEL_RUN_TYPE"],
        LANG="C.UTF-8",
        HOME=str(Path.home()),
        KAGGLE_DESKTOP_PYTHON=sys.executable,
        KAGGLE_DESKTOP_REPO=str(ROOT),
        CUDA_DEVICE_ORDER=os.environ.get("CUDA_DEVICE_ORDER", "PCI_BUS_ID"),
    )
    with log.open("wb") as stream:
        process = subprocess.Popen(
            [sys.executable, "-B", "-u", "-m", "kdesktop.supervisor", args.resolution],
            cwd=ROOT, env=supervisor_env, start_new_session=True, stdin=subprocess.PIPE,
            stdout=stream, stderr=subprocess.STDOUT,
        )
    try:
        process.stdin.write((password + "\n").encode())
        process.stdin.close()
        deadline = time.monotonic() + 80
        while process.poll() is None:
            state = ready(runtime)
            if state:
                print("X11, window manager, viewer and protected VNC handshake verified.")
                if _wants_extras(args):
                    _maybe_install_extras(Path(state["home"]), args)
                show(state)
                return
            if time.monotonic() > deadline:
                raise RuntimeError(f"Desktop startup timed out. Inspect {log}.")
            time.sleep(0.25)
        raise RuntimeError(f"Desktop startup failed. Inspect {log}.")
    except BaseException:
        if process.poll() is None:
            process.terminate()
        raise


def resources(runtime):
    from kdesktop.resources import format_report
    state = ready(runtime)
    target_home = Path(state["home"]) if state else None
    print(format_report(target_home, sys.executable))


def comfyui_action(runtime, args):
    from kdesktop import comfyui
    state = ready(runtime)
    if state:
        home = Path(state["home"])
    else:
        install()
        home = choose_scratch(runtime) / "kaggle-desktop"
    if args.stop:
        comfyui.stop_comfyui(port=args.port, home=home)
        return
    if args.launch:
        comfyui.launch_comfyui(
            port=args.port, gpu=args.gpu, cpu_only=args.cpu,
            open_browser=args.open, home=home, python_bin=sys.executable, runtime=runtime,
        )
    else:
        comfyui.install_comfyui(home=home, python_bin=sys.executable)


def ai_tool_action(runtime, args):
    from kdesktop import ai_tools
    state = ready(runtime)
    if state:
        home = Path(state["home"])
    else:
        install()
        home = choose_scratch(runtime) / "kaggle-desktop"
    if args.action == "ollama":
        if args.stop:
            ai_tools.stop_ollama(home=home, port=args.port)
        elif args.launch:
            ai_tools.launch_ollama(home=home, port=args.port, pull_model=args.pull, runtime=runtime)
        else:
            ai_tools.install_ollama(home=home)
    else:
        if args.launch:
            ai_tools.launch_lmstudio(home=home, runtime=runtime)
        else:
            ai_tools.install_lmstudio(home=home)


def doctor(runtime):
    from kdesktop.resources import format_report
    print("Interactive Kaggle session   OK")
    for module in ("aiohttp", "jupyter_server_proxy", "kaggle_secrets"):
        print(module, "available" if importlib.util.find_spec(module) else "MISSING")
    print("Missing commands:", ", ".join(missing_tools()) or "none")
    print("Missing packages:", ", ".join(missing_packages()) or "none")
    if firefox_ready():
        try:
            ver = subprocess.run(["firefox", "--version"], capture_output=True, text=True, timeout=5)
            print("Firefox:", ver.stdout.strip() or "available (native .deb)")
        except (OSError, subprocess.TimeoutExpired):
            print("Firefox: available (version check failed)")
    else:
        print("Firefox: MISSING (or snap stub)")
    print("Private supervisor log:", runtime / "desktop.log")
    state = ready(runtime)
    if state:
        show(state)
        print(format_report(Path(state["home"]), sys.executable))
    else:
        print("Desktop is not ready.")
        scratch = choose_scratch(runtime, remember=False)
        print("Temporary storage:", scratch, space(scratch))
        print(format_report(scratch, sys.executable))


def verify(runtime):
    from kdesktop.gateway import verify as check_gateway
    from kdesktop.supervisor import check_x
    state = ready(runtime)
    if not state:
        raise RuntimeError("No running desktop. Start it first.")
    env = environment(Path(state["home"]), runtime, state["display"])
    if not check_x(env, session=True):
        raise RuntimeError("The XFCE window manager is unavailable.")
    download = subprocess.check_output(["xdg-user-dir", "DOWNLOAD"], env=env, text=True).strip()
    if Path(download) != Path(state["home"]) / "Downloads":
        raise RuntimeError("XDG Downloads no longer points to the scratch home.")
    asyncio.run(asyncio.wait_for(check_gateway(state["port"], read_secret()), 12))
    print("PASS   XFCE, Downloads, viewer files, gateway login and VNC authentication mode")
    print("Finish by connecting in the browser. This check is internal to Kaggle.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", nargs="?", default="start",
        choices=("start", "stop", "restart", "status", "doctor", "verify",
                 "resources", "comfyui", "ollama", "lmstudio"),
    )
    parser.add_argument("--resolution", type=resolution, default="1440x900",
                        help="initial size for start/restart (default 1440x900)")
    parser.add_argument("--with-comfyui", action="store_true",
                        help="pre-install ComfyUI into scratch home after start/restart")
    parser.add_argument("--with-ollama", action="store_true",
                        help="pre-install Ollama into scratch home after start/restart")
    parser.add_argument("--with-lmstudio", action="store_true",
                        help="pre-install LM Studio into scratch home after start/restart")
    parser.add_argument("--with-ai", action="store_true",
                        help="pre-install ComfyUI, Ollama and LM Studio after start/restart")
    parser.add_argument("--launch", action="store_true",
                        help="for 'comfyui'/'ollama'/'lmstudio': install if needed and start")
    parser.add_argument("--stop", action="store_true",
                        help="for 'comfyui'/'ollama': stop the tracked process on --port")
    parser.add_argument("--pull", help="for 'ollama --launch': pull a model tag after startup")
    parser.add_argument("--gpu", type=int, default=0,
                        help="CUDA device index for ComfyUI (default 0; use 1 for second T4)")
    parser.add_argument("--cpu", action="store_true",
                        help="for 'comfyui': force CPU mode even if a GPU is present")
    parser.add_argument("--port", type=int, default=None,
                        help="loopback port (default 8188 for ComfyUI, 11434 for Ollama)")
    parser.add_argument("--open", action="store_true",
                        help="open ComfyUI in Firefox inside the desktop when ready")
    args = parser.parse_args()
    if args.port is None:
        args.port = 11434 if args.action == "ollama" else 8188
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be between 1024 and 65535")
    runtime = require_kaggle()
    with lock(runtime / "command.lock") as acquired:
        if not acquired:
            raise RuntimeError("Another desktop command is in progress.")
        if args.action in ("start", "restart"):
            start(runtime, args)
        elif args.action == "status":
            state = ready(runtime)
            if not state:
                print("Desktop is starting or stopping." if running(runtime) else "Desktop stopped.")
                return 1
            show(state)
        elif args.action == "stop":
            stop(runtime)
        elif args.action == "doctor":
            doctor(runtime)
        elif args.action == "resources":
            resources(runtime)
        elif args.action == "comfyui":
            comfyui_action(runtime, args)
        elif args.action in ("ollama", "lmstudio"):
            ai_tool_action(runtime, args)
        else:
            verify(runtime)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(f"Package setup failed (exit {error.returncode}). Check Internet, apt output and free space.")
    except (RuntimeError, ValueError, OSError, ImportError) as error:
        sys.exit(f"Desktop: {error or type(error).__name__}")
