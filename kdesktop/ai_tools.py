"""Auto-installing Ollama and LM Studio launchers for the Kaggle desktop."""
import argparse
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .resources import format_report
from .runtime import RUNTIME, lock

OLLAMA_DEFAULT_PORT = 11434
LMSTUDIO_APPIMAGE_URL = "https://lmstudio.ai/download/linux"
DOWNLOAD_CHUNK = 1024 * 1024


def ollama_download_url(machine=None):
    arch = (machine or platform.machine()).lower()
    if arch in ("x86_64", "amd64"):
        return "https://ollama.com/download/ollama-linux-amd64.tar.zst"
    if arch in ("aarch64", "arm64"):
        return "https://ollama.com/download/ollama-linux-arm64.tar.zst"
    raise RuntimeError(f"Unsupported architecture for Ollama binary: {arch}")


def ollama_dir(home=None):
    return Path(home or Path.home()) / ".local/opt/ollama"


def ollama_bin(home=None):
    return ollama_dir(home) / "bin/ollama"


def ollama_models_dir(home=None):
    return Path(home or Path.home()) / ".ollama/models"


def lmstudio_dir(home=None):
    return Path(home or Path.home()) / ".local/opt/lm-studio/squashfs-root"


def _state_dir(home=None):
    path = Path(home or Path.home()) / ".local/state"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _tmp_dir(home=None):
    path = Path(home or Path.home()) / ".tmp"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _download_file(url, dest, label):
    print(f"Downloading {label}…", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "kdesktop-installer/1.0"})
    total = 0
    with urllib.request.urlopen(req, timeout=60) as resp, dest.open("wb") as out:
        while chunk := resp.read(DOWNLOAD_CHUNK):
            out.write(chunk)
            total += len(chunk)
    if total == 0:
        raise RuntimeError(f"Downloaded empty response for {label}.")
    print(f"Downloaded {total / (1024 * 1024):.1f} MiB for {label}.", flush=True)
    return total


def install_ollama(home=None):
    base = Path(home or Path.home())
    binary = ollama_bin(base)
    if binary.is_file() and os.access(binary, os.X_OK):
        ollama_models_dir(base).mkdir(mode=0o700, parents=True, exist_ok=True)
        print(f"Ollama already installed at {binary}", flush=True)
        return binary
    if not shutil.which("tar") or not shutil.which("zstd"):
        raise RuntimeError("tar and zstd are required to extract Ollama. Run 'desktop.py start' first.")

    url = ollama_download_url()
    target = ollama_dir(base)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=_tmp_dir(base)) as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "ollama.tar.zst"
        stage = tmp_path / "stage"
        stage.mkdir(mode=0o700)
        _download_file(url, archive, "Ollama Linux tarball")
        print(f"Extracting Ollama into {target}…", flush=True)
        subprocess.run(["tar", "--zstd", "-xf", str(archive), "-C", str(stage)], check=True)
        candidate = stage / "bin/ollama"
        if not candidate.is_file():
            # Some archives include a top-level prefix directory.
            matches = list(stage.rglob("bin/ollama"))
            if not matches:
                raise RuntimeError("Extracted Ollama archive did not contain bin/ollama.")
            stage_root = matches[0].parent.parent
        else:
            stage_root = stage
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(stage_root), str(target))
    os.chmod(binary, 0o755)
    ollama_models_dir(base).mkdir(mode=0o700, parents=True, exist_ok=True)
    print(f"Ollama ready at {binary}", flush=True)
    return binary


def ollama_ready(port=OLLAMA_DEFAULT_PORT):
    url = f"http://127.0.0.1:{int(port)}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def ollama_env(home=None, port=OLLAMA_DEFAULT_PORT):
    base = Path(home or Path.home())
    env = dict(os.environ)
    env["OLLAMA_HOST"] = f"127.0.0.1:{int(port)}"
    env["OLLAMA_MODELS"] = str(ollama_models_dir(base))
    env.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    bin_dir = str(ollama_dir(base) / "bin")
    parts = env.get("PATH", "").split(os.pathsep) if env.get("PATH") else []
    if bin_dir not in parts:
        env["PATH"] = os.pathsep.join([bin_dir, *parts])
    return env


def _stop_pid_file(pid_path, label):
    if not pid_path.is_file():
        print(f"{label} is not tracked as running.")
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
    print(f"Stopped {label}.")
    return True


def stop_ollama(home=None, port=OLLAMA_DEFAULT_PORT):
    return _stop_pid_file(_state_dir(home) / f"ollama-{int(port)}.pid", f"Ollama on port {port}")


def launch_ollama(home=None, port=OLLAMA_DEFAULT_PORT, pull_model=None, runtime=None):
    base = Path(home or Path.home())
    lock_dir = Path(runtime or RUNTIME)
    if sys.platform == "linux" and lock_dir.is_dir():
        with lock(lock_dir / "ollama.lock") as acquired:
            if not acquired:
                raise RuntimeError("Another Ollama install or launch is already in progress.")
            return _launch_ollama_locked(base, port, pull_model)
    return _launch_ollama_locked(base, port, pull_model)


def _launch_ollama_locked(base, port, pull_model):
    url = f"http://127.0.0.1:{int(port)}"
    binary = install_ollama(base)
    env = ollama_env(base, port)
    if ollama_ready(port):
        print(f"Ollama is already running at {url}", flush=True)
    else:
        print(format_report(base, os.environ.get("KAGGLE_DESKTOP_PYTHON") or sys.executable), flush=True)
        print("-" * 60, flush=True)
        log_path = _state_dir(base) / f"ollama-{int(port)}.log"
        pid_path = _state_dir(base) / f"ollama-{int(port)}.pid"
        print(f"Starting Ollama on {url} (models: {env['OLLAMA_MODELS']}, log: {log_path})…", flush=True)
        with log_path.open("wb") as stream:
            proc = subprocess.Popen(
                [str(binary), "serve"],
                cwd=base, env=env, start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
            )
        pid_path.write_text(f"{proc.pid}\n", encoding="utf-8")
        deadline = time.monotonic() + 45
        while proc.poll() is None:
            if ollama_ready(port):
                print(f"Ollama ready at {url} (dual GPUs are used automatically when available).", flush=True)
                break
            if time.monotonic() > deadline:
                raise RuntimeError(f"Ollama startup timed out. Check {log_path}.")
            time.sleep(0.5)
        else:
            pid_path.unlink(missing_ok=True)
            raise RuntimeError(f"Ollama exited early (code {proc.returncode}). Check {log_path}.")
    if pull_model:
        print(f"Pulling Ollama model: {pull_model}", flush=True)
        subprocess.run([str(binary), "pull", pull_model], env=env, check=True)
    return url


def find_lmstudio_bin(root):
    if not root.is_dir():
        return None
    for name in ("AppRun", "lm-studio", "LM-Studio"):
        candidate = root / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    for candidate in sorted(root.iterdir()):
        if candidate.is_file() and "studio" in candidate.name.lower() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _verify_elf(path):
    with path.open("rb") as handle:
        if handle.read(4) != b"\x7fELF":
            raise RuntimeError("Downloaded LM Studio file is not a valid Linux AppImage binary.")


def install_lmstudio(home=None):
    base = Path(home or Path.home())
    target = lmstudio_dir(base)
    existing = find_lmstudio_bin(target)
    if existing:
        print(f"LM Studio already installed at {existing}", flush=True)
        return existing
    arch = platform.machine().lower()
    if arch not in ("x86_64", "amd64"):
        raise RuntimeError(f"LM Studio Linux AppImage requires x86_64 (found {arch}).")

    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=_tmp_dir(base)) as tmp:
        tmp_path = Path(tmp)
        appimage = tmp_path / "LM-Studio.AppImage"
        _download_file(LMSTUDIO_APPIMAGE_URL, appimage, "LM Studio Linux AppImage")
        _verify_elf(appimage)
        os.chmod(appimage, 0o755)
        print("Extracting LM Studio AppImage (no FUSE needed inside container)…", flush=True)
        subprocess.run([str(appimage), "--appimage-extract"], cwd=tmp_path, check=True)
        extracted = tmp_path / "squashfs-root"
        if not extracted.is_dir() or not find_lmstudio_bin(extracted):
            raise RuntimeError("LM Studio extraction finished, but no runnable binary was found.")
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(extracted), str(target))
    binary = find_lmstudio_bin(target)
    print(f"LM Studio ready at {binary}", flush=True)
    return binary


def build_lmstudio_command(binary):
    # Electron inside root Docker containers without userns/large /dev/shm needs these flags.
    return [str(binary), "--no-sandbox", "--disable-gpu-sandbox", "--disable-dev-shm-usage"]


def launch_lmstudio(home=None, runtime=None):
    base = Path(home or Path.home())
    lock_dir = Path(runtime or RUNTIME)
    if sys.platform == "linux" and lock_dir.is_dir():
        with lock(lock_dir / "lmstudio.lock") as acquired:
            if not acquired:
                raise RuntimeError("Another LM Studio install or launch is already in progress.")
            return _launch_lmstudio_locked(base)
    return _launch_lmstudio_locked(base)


def _launch_lmstudio_locked(base):
    binary = install_lmstudio(base)
    env = dict(os.environ)
    env.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    env["ELECTRON_DISABLE_SANDBOX"] = "1"
    env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    log_path = _state_dir(base) / "lmstudio.log"
    print(f"Starting LM Studio (log: {log_path})…", flush=True)
    print("Note: LM Studio runs with --no-sandbox as root inside the Kaggle container.", flush=True)
    with log_path.open("wb") as stream:
        subprocess.Popen(
            build_lmstudio_command(binary),
            cwd=base, env=env, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
        )
    return binary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=("ollama", "lmstudio"))
    parser.add_argument("action", nargs="?", default="launch",
                        choices=("install", "launch", "status", "stop"))
    parser.add_argument("--port", type=int, default=OLLAMA_DEFAULT_PORT)
    parser.add_argument("--pull", help="optional Ollama model tag to pull after launch")
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be between 1024 and 65535")
    try:
        if args.tool == "ollama":
            if args.action == "install":
                install_ollama()
            elif args.action == "launch":
                launch_ollama(port=args.port, pull_model=args.pull)
                if sys.stdin.isatty():
                    print(f"\nTry: {ollama_bin()} run llama3.2:3b", flush=True)
                    print(f"API: http://127.0.0.1:{args.port}", flush=True)
            elif args.action == "status":
                if ollama_ready(args.port):
                    print(f"Ollama running at http://127.0.0.1:{args.port}")
                    return 0
                print(f"Ollama not responding on port {args.port}")
                return 1
            else:
                stop_ollama(port=args.port)
        else:
            if args.action == "install":
                install_lmstudio()
            elif args.action == "launch":
                launch_lmstudio()
            elif args.action == "status":
                binary = find_lmstudio_bin(lmstudio_dir())
                print(f"LM Studio installed: {binary}" if binary else "LM Studio not installed")
                return 0 if binary else 1
            else:
                print("Close the LM Studio window to stop it.")
    except (RuntimeError, subprocess.CalledProcessError, OSError, urllib.error.URLError) as exc:
        print(f"{args.tool} error: {exc}", flush=True)
        if sys.stdin.isatty():
            input("\nPress Enter to close...")
        return 1
    if args.action == "launch" and sys.stdin.isatty():
        input(f"\n{args.tool} launched. Press Enter to close this window...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
