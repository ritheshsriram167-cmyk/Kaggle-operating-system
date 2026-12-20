"""Auto-installing ComfyUI launcher for the Kaggle desktop (loopback only)."""
import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .resources import format_report, gpu_info, pytorch_gpu_info
from .runtime import RUNTIME, lock

COMFYUI_REPO = "https://github.com/Comfy-Org/ComfyUI.git"
DEFAULT_PORT = 8188
TORCH_LINE = re.compile(r"^\s*(torch|torchvision|torchaudio)(?:\s|[<>=!~;\[]|$)", re.IGNORECASE)
STAMP_NAME = ".kdesktop-installed"


def comfy_dir(home=None):
    return Path(home or Path.home()) / "ComfyUI"


def _python_bin(python_bin=None):
    return python_bin or os.environ.get("KAGGLE_DESKTOP_PYTHON") or sys.executable


def _needs_break_system_packages(python_bin):
    probe = (
        "import pathlib, sysconfig\n"
        "p = pathlib.Path(sysconfig.get_path('stdlib')) / 'EXTERNALLY-MANAGED'\n"
        "print('1' if p.exists() else '0')\n"
    )
    try:
        res = subprocess.run([python_bin, "-B", "-c", probe], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0 and res.stdout.strip() == "1"


def filter_requirements(text, skip_packages=()):
    skip = {name.lower() for name in skip_packages}
    kept = []
    for line in text.splitlines():
        match = TORCH_LINE.match(line)
        if match and match.group(1).lower() in skip:
            continue
        kept.append(line)
    return "\n".join(kept) + "\n"


def _installed_torch_packages(python_bin):
    probe = (
        "import importlib.util, json\n"
        "mods = ('torch', 'torchvision', 'torchaudio')\n"
        "print(json.dumps([m for m in mods if importlib.util.find_spec(m) is not None]))\n"
    )
    try:
        res = subprocess.run([python_bin, "-B", "-c", probe], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if res.returncode != 0:
        return set()
    import json
    try:
        return set(json.loads(res.stdout.strip().splitlines()[-1]))
    except (IndexError, ValueError):
        return set()


def _core_imports_ok(python_bin):
    probe = "import torch, yaml, aiohttp, safetensors, PIL"
    try:
        res = subprocess.run([python_bin, "-B", "-c", probe], capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0


def is_installed(target, python_bin):
    return (
        (target / "main.py").is_file()
        and (target / STAMP_NAME).is_file()
        and _core_imports_ok(python_bin)
    )


def install_comfyui(home=None, python_bin=None):
    exe = _python_bin(python_bin)
    target = comfy_dir(home)
    if is_installed(target, exe):
        print(f"ComfyUI already installed at {target}", flush=True)
        return target

    if not shutil.which("git"):
        raise RuntimeError("git is missing. Run 'desktop.py start' to install base packages.")

    if not (target / "main.py").is_file():
        if target.exists():
            shutil.rmtree(target)
        print(f"Cloning ComfyUI into {target}…", flush=True)
        try:
            subprocess.run(
                ["git", "clone", "--depth", "1", COMFYUI_REPO, str(target)],
                check=True, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
            )
        except BaseException:
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            raise

    req_file = target / "requirements.txt"
    if not req_file.is_file():
        raise RuntimeError(f"Missing requirements.txt inside {target}")

    torch_info = pytorch_gpu_info(exe)
    skip_pkgs = _installed_torch_packages(exe) if torch_info.get("available") else set()
    if skip_pkgs:
        print(
            f"Keeping preinstalled CUDA PyTorch stack ({', '.join(sorted(skip_pkgs))}; "
            f"{torch_info.get('torch')}, {torch_info.get('count')} GPU(s) visible).",
            flush=True,
        )
    else:
        print("CUDA PyTorch not detected; allowing requirements.txt to install PyTorch deps.", flush=True)

    pip_cmd = [exe, "-m", "pip", "install", "--no-input", "--prefer-binary"]
    if _needs_break_system_packages(exe):
        pip_cmd.append("--break-system-packages")

    filtered = filter_requirements(req_file.read_text(encoding="utf-8"), skip_packages=skip_pkgs)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
        tmp.write(filtered)
        tmp_path = Path(tmp.name)
    try:
        print("Installing ComfyUI Python dependencies…", flush=True)
        subprocess.run([*pip_cmd, "-r", str(tmp_path)], check=True)
    finally:
        tmp_path.unlink(missing_ok=True)

    if not _core_imports_ok(exe):
        raise RuntimeError("ComfyUI dependencies installed, but core imports failed.")
    (target / STAMP_NAME).write_text("ok\n", encoding="utf-8")
    print(f"ComfyUI ready at {target}", flush=True)
    return target


def server_ready(port):
    url = f"http://127.0.0.1:{int(port)}/system_stats"
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def _state_dir(home=None):
    path = Path(home or Path.home()) / ".local/state"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _pid_file(port, home=None):
    return _state_dir(home) / f"comfyui-{int(port)}.pid"


def _log_file(port, home=None):
    return _state_dir(home) / f"comfyui-{int(port)}.log"


def build_command(target, python_bin, port, gpu=0, cpu_only=False):
    cmd = [
        python_bin, "-u", str(target / "main.py"),
        "--listen", "127.0.0.1", "--port", str(int(port)),
        "--dont-print-server",
    ]
    if cpu_only:
        cmd.append("--cpu")
    else:
        cmd.extend(["--cuda-device", str(int(gpu))])
    return cmd


def _select_device(gpu, cpu_flag, exe):
    if cpu_flag:
        return None, True
    gpus = gpu_info()
    torch_info = pytorch_gpu_info(exe)
    if not torch_info.get("available"):
        print("No CUDA GPU visible to PyTorch; starting ComfyUI in CPU mode.", flush=True)
        return None, True
    count = int(torch_info.get("count") or 0)
    if gpu < 0 or gpu >= count:
        raise RuntimeError(
            f"Requested GPU {gpu}, but PyTorch sees {count} CUDA device(s) "
            f"(nvidia-smi sees {len(gpus)})."
        )
    return gpu, False


def _open_browser(url):
    browser = shutil.which("firefox")
    if not browser:
        print(f"Open {url} in Firefox inside the desktop.", flush=True)
        return
    try:
        subprocess.Popen(
            [browser, url],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        print(f"Open {url} in Firefox inside the desktop.", flush=True)


def stop_comfyui(port=DEFAULT_PORT, home=None):
    pid_path = _pid_file(port, home)
    if not pid_path.is_file():
        print(f"ComfyUI on port {port} is not tracked as running.")
        return False
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except ValueError:
        pid_path.unlink(missing_ok=True)
        return False
    try:
        os.killpg(pid, signal.SIGTERM)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.25)
        else:
            os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    pid_path.unlink(missing_ok=True)
    print(f"Stopped ComfyUI on port {port}.")
    return True


def launch_comfyui(port=DEFAULT_PORT, gpu=0, cpu_only=False, open_browser=False,
                   home=None, python_bin=None, runtime=None):
    exe = _python_bin(python_bin)
    target = comfy_dir(home)
    url = f"http://127.0.0.1:{int(port)}"
    if server_ready(port):
        print(f"ComfyUI is already running at {url}", flush=True)
        if open_browser:
            _open_browser(url)
        return url

    lock_dir = Path(runtime or RUNTIME)
    if sys.platform == "linux" and lock_dir.is_dir():
        with lock(lock_dir / "comfyui.lock") as acquired:
            if not acquired:
                raise RuntimeError("Another ComfyUI install or launch is already in progress.")
            return _launch_locked(target, exe, port, gpu, cpu_only, open_browser, home, url)
    return _launch_locked(target, exe, port, gpu, cpu_only, open_browser, home, url)


def _launch_locked(target, exe, port, gpu, cpu_only, open_browser, home, url):
    if server_ready(port):
        print(f"ComfyUI is already running at {url}", flush=True)
        if open_browser:
            _open_browser(url)
        return url

    print(format_report(home, exe), flush=True)
    print("-" * 60, flush=True)
    install_comfyui(home, exe)
    device, use_cpu = _select_device(gpu, cpu_only, exe)
    cmd = build_command(target, exe, port, gpu=device or 0, cpu_only=use_cpu)
    env = dict(os.environ, CUDA_DEVICE_ORDER="PCI_BUS_ID")
    log_path = _log_file(port, home)
    print(f"Starting ComfyUI on {url} (log: {log_path})…", flush=True)
    with log_path.open("wb") as stream:
        proc = subprocess.Popen(
            cmd, cwd=target, env=env, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
        )
    _pid_file(port, home).write_text(f"{proc.pid}\n", encoding="utf-8")

    deadline = time.monotonic() + 120
    while proc.poll() is None:
        if server_ready(port):
            print(f"ComfyUI ready at {url}", flush=True)
            if open_browser:
                _open_browser(url)
            return url
        if time.monotonic() > deadline:
            raise RuntimeError(f"ComfyUI startup timed out. Check {log_path}.")
        time.sleep(0.5)
    _pid_file(port, home).unlink(missing_ok=True)
    raise RuntimeError(f"ComfyUI exited early (code {proc.returncode}). Check {log_path}.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="launch",
                        choices=("install", "launch", "status", "stop"))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--gpu", type=int, default=0)
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be between 1024 and 65535")
    try:
        if args.action == "install":
            install_comfyui()
        elif args.action == "launch":
            launch_comfyui(port=args.port, gpu=args.gpu, cpu_only=args.cpu, open_browser=args.open)
        elif args.action == "status":
            if server_ready(args.port):
                print(f"ComfyUI running at http://127.0.0.1:{args.port}")
                return 0
            print(f"ComfyUI not responding on port {args.port}")
            return 1
        else:
            stop_comfyui(args.port)
    except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
        print(f"ComfyUI error: {exc}", flush=True)
        if sys.stdin.isatty():
            input("\nPress Enter to close...")
        return 1
    if args.action == "launch" and sys.stdin.isatty():
        input("\nComfyUI is running in the background. Press Enter to close this window...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
