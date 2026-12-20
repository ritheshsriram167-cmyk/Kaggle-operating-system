"""Inspect container CPU, memory, disk and multi-GPU (e.g. dual T4) resources."""
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from .storage import OUTPUT

GIB = 2 ** 30
CGROUP_MAX_SENTINEL = 1 << 50


def _read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _parse_int(value):
    if not value or value == "max":
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    if parsed <= 0 or parsed >= CGROUP_MAX_SENTINEL:
        return None
    return parsed


def cpu_info():
    cores = os.cpu_count() or 1
    model = platform.processor() or "Unknown CPU"
    cpuinfo = _read_text("/proc/cpuinfo")
    if cpuinfo:
        for line in cpuinfo.splitlines():
            if line.lower().startswith("model name") and ":" in line:
                model = line.split(":", 1)[1].strip()
                break
    return {"cores": cores, "model": model}


def memory_info():
    total = 0
    available = 0
    meminfo = _read_text("/proc/meminfo")
    if meminfo:
        values = {}
        for line in meminfo.splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                tokens = parts[1].strip().split()
                if tokens and tokens[0].isdigit():
                    values[parts[0].strip()] = int(tokens[0]) * 1024
        total = values.get("MemTotal", 0)
        available = values.get("MemAvailable", values.get("MemFree", 0))

    cgroup_limited = False
    for limit_path, usage_path in (
        ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
        ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes"),
    ):
        limit = _parse_int(_read_text(limit_path))
        if limit is not None and (total == 0 or limit < total):
            usage = _parse_int(_read_text(usage_path)) or 0
            total = limit
            cg_avail = max(0, limit - usage)
            available = min(available, cg_avail) if available else cg_avail
            cgroup_limited = True
            break
    return {
        "total_bytes": total,
        "available_bytes": available,
        "cgroup_limited": cgroup_limited,
    }


def disk_info(paths):
    items = []
    seen = set()
    for raw in paths:
        if not raw:
            continue
        path = Path(raw)
        key = str(path)
        if key in seen or not path.exists():
            continue
        seen.add(key)
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        items.append({
            "path": key,
            "total_bytes": usage.total,
            "free_bytes": usage.free,
        })
    return items


def parse_nvidia_smi(output):
    gpus = []
    for line in output.splitlines():
        parts = [item.strip() for item in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            index = int(parts[0])
            total_mb = int(float(parts[2]))
            free_mb = int(float(parts[3]))
        except ValueError:
            continue
        gpus.append({
            "index": index,
            "name": parts[1] or f"GPU {index}",
            "memory_total_mb": total_mb,
            "memory_free_mb": free_mb,
            "driver": parts[4] if len(parts) > 4 else "",
        })
    return gpus


def gpu_info():
    if not shutil.which("nvidia-smi"):
        return []
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.total,memory.free,driver_version",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return parse_nvidia_smi(result.stdout)


def cuda_env_summary(env=None):
    source = os.environ if env is None else env
    return {
        k: source.get(k)
        for k in ("CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "CUDA_HOME", "CUDA_DEVICE_ORDER")
        if source.get(k) is not None
    }


def pytorch_gpu_info(python_bin=None):
    exe = python_bin or os.environ.get("KAGGLE_DESKTOP_PYTHON") or sys.executable
    probe = (
        "import json\n"
        "try:\n"
        "    import torch\n"
        "except Exception as exc:\n"
        "    print(json.dumps({'available': False, 'error': type(exc).__name__}))\n"
        "else:\n"
        "    ok = bool(torch.cuda.is_available())\n"
        "    count = int(torch.cuda.device_count()) if ok else 0\n"
        "    devices = []\n"
        "    for i in range(count):\n"
        "        p = torch.cuda.get_device_properties(i)\n"
        "        devices.append({'index': i, 'name': p.name, 'total_mb': p.total_memory // (1024 * 1024)})\n"
        "    print(json.dumps({'torch': torch.__version__, 'cuda': torch.version.cuda, "
        "'available': ok, 'count': count, 'devices': devices}))\n"
    )
    try:
        result = subprocess.run(
            [exe, "-B", "-c", probe],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": type(exc).__name__}
    if result.returncode != 0 or not result.stdout.strip():
        return {"available": False, "error": "probe_failed"}
    try:
        return json.loads(result.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return {"available": False, "error": "invalid_json"}


def format_report(home=None, python_bin=None):
    cpu = cpu_info()
    mem = memory_info()
    gpus = gpu_info()
    cuda_env = cuda_env_summary()
    torch_info = pytorch_gpu_info(python_bin)
    disks = disk_info([home or Path.home(), OUTPUT])

    lines = [
        f"CPU              {cpu['cores']} cores  ({cpu['model']})",
    ]
    if mem["total_bytes"]:
        scope = "container limit" if mem["cgroup_limited"] else "host visible"
        lines.append(
            f"RAM              {mem['available_bytes'] / GIB:.2f} GiB free / "
            f"{mem['total_bytes'] / GIB:.2f} GiB total ({scope})"
        )
    else:
        lines.append("RAM              unavailable")
    for item in disks:
        lines.append(
            f"Disk {item['path']:<11} {item['free_bytes'] / GIB:.2f} GiB free / "
            f"{item['total_bytes'] / GIB:.2f} GiB total"
        )
    if gpus:
        total_vram = sum(g["memory_total_mb"] for g in gpus) / 1024
        lines.append(f"GPUs (nvidia-smi) {len(gpus)} detected, {total_vram:.1f} GiB total VRAM")
        for g in gpus:
            drv = f", driver {g['driver']}" if g["driver"] else ""
            lines.append(
                f"  GPU {g['index']}: {g['name']} — "
                f"{g['memory_free_mb'] / 1024:.1f} GiB free / {g['memory_total_mb'] / 1024:.1f} GiB{drv}"
            )
    else:
        lines.append("GPUs (nvidia-smi) none detected (CPU session or driver unavailable)")
    if cuda_env:
        summary = ", ".join(f"{k}={v}" for k, v in cuda_env.items())
        lines.append(f"CUDA env         {summary}")
    if torch_info.get("available"):
        lines.append(
            f"PyTorch CUDA     {torch_info['torch']} (CUDA {torch_info.get('cuda')}), "
            f"{torch_info['count']} visible device(s)"
        )
        for dev in torch_info.get("devices", []):
            lines.append(
                f"  cuda:{dev['index']}: {dev['name']} ({dev['total_mb'] / 1024:.1f} GiB)"
            )
        if gpus and torch_info["count"] < len(gpus):
            lines.append(
                "Warning          PyTorch sees fewer GPUs than nvidia-smi. "
                "Check CUDA_VISIBLE_DEVICES."
            )
    else:
        reason = torch_info.get("error") or "CUDA unavailable"
        lines.append(f"PyTorch CUDA     unavailable ({reason})")
    if len(gpus) >= 2:
        lines.append(
            "Dual-GPU note    ComfyUI uses one GPU per process. Use --gpu 0 (port 8188) "
            "or --gpu 1 (port 8189) to run workflows on both T4 GPUs."
        )
    return "\n".join(lines)


def main():
    print(format_report(Path.home(), os.environ.get("KAGGLE_DESKTOP_PYTHON") or sys.executable))
    if sys.stdin.isatty():
        input("\nPress Enter to close...")


if __name__ == "__main__":
    main()
