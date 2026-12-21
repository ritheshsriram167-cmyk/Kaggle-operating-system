import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree

import desktop
from kdesktop import ai_tools, comfyui, resources, runtime, storage, supervisor


class ScratchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=desktop.ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.kaggle = self.root / "kaggle"
        self.output = self.kaggle / "working"
        self.datasets = self.kaggle / "input"
        self.preferred = self.kaggle / "temp"
        self.other = self.kaggle / "tmp"
        self.fallback = self.root / "tmp"
        self.run = self.root / "private"
        for path in (self.output, self.datasets, self.fallback, self.run):
            path.mkdir(parents=True)
        candidates = (self.preferred, self.other, self.fallback)
        swap = patch.multiple(storage, KAGGLE=self.kaggle, INPUT=self.datasets,
                              OUTPUT=self.output, CANDIDATES=candidates)
        swap.start()
        self.addCleanup(swap.stop)

    def test_write_probe_and_home_layout(self):
        scratch = storage.choose_scratch(self.run)
        self.assertEqual(scratch, self.preferred)
        self.assertEqual(list(scratch.iterdir()), [])
        # Windows has no Linux owner/mode API. Exercise home content independently.
        def mkdir(path):
            path.mkdir(exist_ok=True)
            return path
        with patch.object(storage, "private_dir", side_effect=mkdir):
            home = storage.prepare_home(scratch)
            note = home / "Desktop/Read me.txt"
            note.write_text("edited")
            storage.prepare_home(scratch)
            self.assertEqual(note.read_text(), "edited")
        for name in ("Data", ".tmp", ".cache", "Desktop", "Downloads", "Documents"):
            self.assertTrue((home / name).is_dir())
        self.assertIn('XDG_DOWNLOAD_DIR="$HOME/Downloads"',
                      (home / ".config/user-dirs.dirs").read_text())
        self.assertIn(f"Exec=thunar {home}", (home / ".config/autostart/scratch.desktop").read_text())
        for path in home.rglob("*.xml"):
            ElementTree.parse(path)
        helpers = (home / ".config/xfce4/helpers.rc").read_text()
        self.assertIn("WebBrowser=firefox", helpers)
        xsettings = (home / ".config/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml").read_text()
        self.assertIn('value="Arc-Dark"', xsettings)
        self.assertIn('value="Papirus-Dark"', xsettings)
        self.assertIn('value="Noto Sans 10"', xsettings)
        xfwm = (home / ".config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml").read_text()
        self.assertIn('value="Arc-Dark"', xfwm)
        self.assertIn('name="use_compositing" type="bool" value="false"', xfwm)
        panel = (home / ".config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml").read_text()
        self.assertIn('value="whiskermenu"', panel)
        self.assertIn('value="firefox.desktop"', panel)
        self.assertIn('value="comfyui.desktop"', panel)
        self.assertTrue((home / ".config/xfce4/panel/whiskermenu-1.rc").is_file())
        self.assertIn("Exec=firefox %u",
                      (home / ".config/xfce4/panel/launcher-2/firefox.desktop").read_text())
        self.assertTrue((home / ".local/bin/kdesktop-comfyui").is_file())
        self.assertTrue((home / ".local/bin/kdesktop-ollama").is_file())
        self.assertTrue((home / ".local/bin/kdesktop-lmstudio").is_file())
        self.assertTrue((home / ".local/bin/kdesktop-resources").is_file())
        self.assertTrue((home / ".local/share/applications/comfyui.desktop").is_file())
        self.assertTrue((home / ".local/share/applications/ollama.desktop").is_file())
        self.assertTrue((home / ".local/share/applications/lmstudio.desktop").is_file())
        self.assertIn("--gpu 1 --port 8189",
                      (home / ".local/share/applications/comfyui-gpu1.desktop").read_text())
        self.assertTrue((home / "Desktop/ComfyUI.desktop").is_file())
        self.assertTrue((home / "Desktop/Ollama.desktop").is_file())
        self.assertTrue((home / "Desktop/LM Studio.desktop").is_file())
        self.assertTrue((home / "Desktop/System Resources.desktop").is_file())
        with patch.dict(os.environ, {"KAGGLE_USER_SECRETS_TOKEN": "sensitive",
                                     "DBUS_SESSION_BUS_ADDRESS": "unrelated",
                                     "CUDA_VISIBLE_DEVICES": "0,1",
                                     "PYTORCH_CUDA_ALLOC_CONF": "max_split_size_mb:128"}):
            env = storage.environment(home, self.run, ":91")
        self.assertTrue(all(Path(env[k]).is_relative_to(home) for k in (
            "HOME", "TMPDIR", "XDG_CACHE_HOME", "XDG_DATA_HOME", "KAGGLE_DESKTOP_DATA",
            "HF_HOME", "PIP_CACHE_DIR", "TORCH_HOME"
        )))
        self.assertEqual(env["BROWSER"], "firefox")
        self.assertEqual(env["GDK_BACKEND"], "x11")
        self.assertEqual(env["MOZ_ENABLE_WAYLAND"], "0")
        self.assertEqual(env["MOZ_DISABLE_CONTENT_SANDBOX"], "1")
        self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "0,1")
        self.assertEqual(env["CUDA_DEVICE_ORDER"], "PCI_BUS_ID")
        self.assertEqual(env["PYTORCH_CUDA_ALLOC_CONF"], "max_split_size_mb:128")
        self.assertNotIn("KAGGLE_USER_SECRETS_TOKEN", env)
        self.assertNotIn("DBUS_SESSION_BUS_ADDRESS", env)
        self.assertEqual(list(self.output.iterdir()) + list(self.datasets.iterdir()), [])

    def test_helpers_upgrade_preserves_custom_browser(self):
        self.preferred.mkdir(parents=True)
        def mkdir(path):
            path.mkdir(exist_ok=True)
            return path
        with patch.object(storage, "private_dir", side_effect=mkdir):
            home = storage.prepare_home(self.preferred)
            helpers = home / ".config/xfce4/helpers.rc"
            helpers.write_text("FileManager=Thunar\nTerminalEmulator=xfce4-terminal\n")
            storage.prepare_home(self.preferred)
            self.assertIn("WebBrowser=firefox", helpers.read_text())
            helpers.write_text("FileManager=Thunar\nWebBrowser=custom-browser\n")
            storage.prepare_home(self.preferred)
            self.assertIn("WebBrowser=custom-browser", helpers.read_text())
            self.assertNotIn("WebBrowser=firefox", helpers.read_text())

    def test_largest_kaggle_scratch_pinned_across_restart(self):
        self.other.mkdir()
        sizes = {self.preferred: 32, self.other: 100, self.fallback: 500}
        with patch.object(storage.shutil, "disk_usage",
                          side_effect=lambda path: SimpleNamespace(free=sizes[path])):
            self.assertEqual(storage.choose_scratch(self.run), self.other)
            sizes[self.other] = 15
            self.assertEqual(storage.choose_scratch(self.run), self.other)
            sizes[self.other] = 0
            with self.assertRaisesRegex(ValueError, "no free"):
                storage.choose_scratch(self.run)

    def test_no_space_or_write_access(self):
        with patch.object(storage, "probe", side_effect=PermissionError("read-only")):
            with self.assertRaisesRegex(RuntimeError, "No writable"):
                storage.choose_scratch(self.run)
        self.assertFalse((self.run / "scratch").exists())

    def test_doctor_does_not_pin_storage(self):
        storage.choose_scratch(self.run, remember=False)
        self.assertFalse((self.run / "scratch").exists())

    def test_fallback_and_fail_closed_on_bad_pin(self):
        self.preferred.touch()
        self.assertEqual(storage.choose_scratch(self.run), self.fallback)
        (self.run / "scratch").write_text(str(self.output))
        with self.assertRaisesRegex(RuntimeError, "Invalid"):
            storage.choose_scratch(self.run)

    def test_rejects_input_output_and_resolved_alias(self):
        for parent in (self.output, self.datasets):
            with self.assertRaises(ValueError):
                storage.probe(parent)
            with self.assertRaises(ValueError):
                storage.check_path(parent / "sub")
            with patch.object(Path, "resolve", return_value=parent / "alias"):
                with self.assertRaises(ValueError):
                    storage.check_path(self.preferred)


class CommandTests(unittest.TestCase):
    def test_refuses_outside_interactive_kaggle(self):
        with patch.dict(os.environ, {"KAGGLE_KERNEL_RUN_TYPE": "Batch"}), \
             patch.object(subprocess, "run") as launch:
            with self.assertRaisesRegex(RuntimeError, "interactive"):
                desktop.install()
            launch.assert_not_called()

    def test_firefox_ready_distinguishes_native_and_snap_stub(self):
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            fake = Path(d) / "firefox"
            fake.write_bytes(b"\x7fELF" + b"\x00" * 16)
            with patch.object(desktop.shutil, "which", return_value=str(fake)):
                self.assertTrue(desktop.firefox_ready())
            fake.write_text("#!/bin/sh\nexec /usr/lib/firefox/firefox \"$@\"\n")
            with patch.object(desktop.shutil, "which", return_value=str(fake)):
                self.assertTrue(desktop.firefox_ready())
            fake.write_text("#!/bin/sh\nexec snap run firefox \"$@\"\n")
            with patch.object(desktop.shutil, "which", return_value=str(fake)):
                self.assertFalse(desktop.firefox_ready())
            with patch.object(desktop.shutil, "which", return_value=None):
                self.assertFalse(desktop.firefox_ready())

    def test_setup_mozilla_repo_verifies_fingerprint(self):
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            base = Path(d)
            keyring = base / "keyrings/packages.mozilla.org.asc"
            repo_list = base / "sources.list.d/mozilla.list"
            prefs = base / "preferences.d/mozilla"
            fake_resp = Mock()
            fake_resp.__enter__ = Mock(return_value=fake_resp)
            fake_resp.__exit__ = Mock(return_value=False)
            fake_resp.read.return_value = b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n"
            good_gpg = SimpleNamespace(
                stdout=f"fpr:::::::::{desktop.MOZILLA_KEY_FPR}:\n".encode()
            )
            bad_gpg = SimpleNamespace(stdout=b"fpr:::::::::0000000000000000000000000000000000000000:\n")
            with patch.multiple(desktop, MOZILLA_KEYRING=keyring, MOZILLA_LIST=repo_list,
                                MOZILLA_PREFS=prefs), \
                 patch.object(desktop.urllib.request, "urlopen", return_value=fake_resp), \
                 patch.object(desktop.subprocess, "run", return_value=bad_gpg):
                with self.assertRaisesRegex(RuntimeError, "fingerprint"):
                    desktop.setup_mozilla_repo()
                self.assertFalse(keyring.exists())
            with patch.multiple(desktop, MOZILLA_KEYRING=keyring, MOZILLA_LIST=repo_list,
                                MOZILLA_PREFS=prefs), \
                 patch.object(desktop.urllib.request, "urlopen", return_value=fake_resp), \
                 patch.object(desktop.subprocess, "run", return_value=good_gpg):
                desktop.setup_mozilla_repo()
                self.assertTrue(keyring.is_file())
                self.assertIn("https://packages.mozilla.org/apt mozilla main", repo_list.read_text())
                self.assertIn("Pin-Priority: 1000", prefs.read_text())

    def test_password_validation_and_redaction(self):
        provider = Mock()
        secret = provider.UserSecretsClient.return_value.get_secret
        with patch.dict(sys.modules, {"kaggle_secrets": provider}):
            for value in ("short", "x" * 257, "x" * 18 + "\n", " " * 16, None):
                secret.return_value = value
                with self.assertRaises(RuntimeError):
                    desktop.read_secret()
            secret.return_value = "x" * 20
            self.assertEqual(desktop.read_secret(), "x" * 20)
            secret.side_effect = Exception("sensitive service details")
            with self.assertRaises(RuntimeError) as caught:
                desktop.read_secret()
            self.assertNotIn("sensitive", str(caught.exception))

    def test_resolution(self):
        self.assertEqual(desktop.resolution("1440x900"), "1440x900")
        for bad in ("123x123", "1024x768;ls", "20000x10000", "wide"):
            with self.assertRaises(argparse.ArgumentTypeError):
                desktop.resolution(bad)

    def test_vnc_command_is_private(self):
        args = supervisor.vnc_command(runtime.RUNTIME, ":91", "1280x800")
        for key, value in (("-rfbport", "-1"), ("-SecurityTypes", "VncAuth"),
                           ("-nolisten", "tcp"), ("-rfbunixmode", "0600")):
            self.assertEqual(args[args.index(key) + 1], value)
        self.assertIn("-auth", args)
        self.assertNotIn("-ac", args)
        self.assertNotIn("-Password", args)

    def test_status_does_not_trust_stale_metadata(self):
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            path = Path(d)
            (path / "ready.json").write_text(json.dumps({"port": 12345}))
            with patch.object(desktop, "running", return_value=False):
                self.assertIsNone(desktop.ready(path))
                desktop.stop(path)
                self.assertFalse((path / "stop").exists())

    def test_repeated_start_and_graceful_stop(self):
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            path = Path(d)
            with patch.object(desktop, "ready", return_value={"port": 1}), \
                 patch.object(desktop, "show") as show, patch.object(desktop, "install") as install:
                desktop.start(path, SimpleNamespace(action="start"))
                show.assert_called_once()
                install.assert_not_called()
            with patch.object(desktop, "running", side_effect=[True, False]):
                desktop.stop(path)
                self.assertTrue((path / "stop").exists())


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_rollback_after_x_server_failure(self):
        loop = asyncio.get_running_loop()
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            path = Path(d)
            (path / "ready.json").write_text("stale")
            def credentials(folder, _env):
                (folder / "vnc.passwd").touch()
                (folder / "Xauthority").touch()
                return "internal"

            with patch.object(loop, "add_signal_handler"), \
                 patch.object(supervisor, "choose_scratch", return_value=path), \
                 patch.object(supervisor, "prepare_home", return_value=path), \
                 patch.object(supervisor, "free_display", return_value=":91"), \
                 patch.object(supervisor, "credentials", side_effect=credentials), \
                 patch.object(subprocess, "Popen") as launch, \
                 patch.object(supervisor, "terminate") as stop, \
                 patch.object(supervisor, "wait_ready", side_effect=RuntimeError("X failed")):
                with self.assertRaisesRegex(RuntimeError, "X failed"):
                    await supervisor.serve(path, "1280x800", "x" * 18)
                launch.assert_called_once()
                stop.assert_called_once_with(launch.return_value)
                self.assertEqual(list(path.iterdir()), [])

    async def test_restart_validates_secret_before_stopping(self):
        args = SimpleNamespace(action="restart")
        with patch.object(desktop, "ready", return_value={"port": 1}), \
             patch.object(desktop, "running", return_value=True), \
             patch.object(desktop, "read_secret", side_effect=RuntimeError("secret")), \
             patch.object(desktop, "stop") as stop:
            with self.assertRaisesRegex(RuntimeError, "secret"):
                desktop.start(Path("."), args)
            stop.assert_not_called()

    async def test_vnc_secret_goes_through_stdin(self):
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            with patch.object(subprocess, "run") as run:
                run.return_value.stdout = bytes(8)
                secret = supervisor.credentials(Path(d), {"DISPLAY": ":94"})
                self.assertEqual(len(secret), 8)
                self.assertEqual(run.call_args.kwargs["input"], (secret + "\n").encode())
                self.assertNotIn(secret, str(run.call_args.args))
                self.assertEqual((Path(d) / "vnc.passwd").stat().st_size, 8)


class ResourceAndComfyTests(unittest.TestCase):
    def test_parse_dual_t4_nvidia_smi(self):
        sample = (
            "0, Tesla T4, 15360, 15101, 550.90.07\n"
            "1, Tesla T4, 15360, 15101, 550.90.07\n"
        )
        gpus = resources.parse_nvidia_smi(sample)
        self.assertEqual(len(gpus), 2)
        self.assertEqual(gpus[0]["index"], 0)
        self.assertEqual(gpus[1]["index"], 1)
        self.assertEqual(gpus[0]["name"], "Tesla T4")
        self.assertEqual(sum(g["memory_total_mb"] for g in gpus), 30720)

    def test_cgroup_memory_limit_applies(self):
        proc_mem = "MemTotal:       65536000 kB\nMemAvailable:   60000000 kB\n"
        fake_files = {
            "/proc/meminfo": proc_mem,
            "/sys/fs/cgroup/memory.max": str(30 * 2**30),
            "/sys/fs/cgroup/memory.current": str(5 * 2**30),
        }
        with patch.object(resources, "_read_text", side_effect=lambda p: fake_files.get(p)):
            mem = resources.memory_info()
        self.assertTrue(mem["cgroup_limited"])
        self.assertEqual(mem["total_bytes"], 30 * 2**30)
        self.assertEqual(mem["available_bytes"], 25 * 2**30)

    def test_format_report_flags_hidden_second_gpu(self):
        dual_t4 = [
            {"index": 0, "name": "Tesla T4", "memory_total_mb": 15360, "memory_free_mb": 15000, "driver": "550"},
            {"index": 1, "name": "Tesla T4", "memory_total_mb": 15360, "memory_free_mb": 15000, "driver": "550"},
        ]
        one_torch = {"available": True, "torch": "2.6.0", "cuda": "12.4", "count": 1,
                     "devices": [{"index": 0, "name": "Tesla T4", "total_mb": 15360}]}
        with patch.object(resources, "gpu_info", return_value=dual_t4), \
             patch.object(resources, "pytorch_gpu_info", return_value=one_torch):
            report = resources.format_report(Path("."), sys.executable)
        self.assertIn("2 detected, 30.0 GiB total VRAM", report)
        self.assertIn("Warning", report)
        self.assertIn("--gpu 1 (port 8189)", report)

    def test_filter_requirements_preserves_cuda_torch_and_keeps_torchsde(self):
        raw = (
            "torch>=2.0\n"
            "torchvision\n"
            "torchaudio==2.6.0\n"
            "torchsde\n"
            "safetensors>=0.4\n"
        )
        filtered = comfyui.filter_requirements(raw, skip_packages={"torch", "torchaudio"})
        self.assertNotIn("torch>=2.0", filtered)
        self.assertNotIn("torchaudio", filtered)
        self.assertIn("torchvision", filtered)
        self.assertIn("torchsde", filtered)
        self.assertIn("safetensors>=0.4", filtered)

    def test_comfyui_command_loopback_and_device_modes(self):
        cfg = Path("/scratch/.config/kdesktop/comfyui-downloads-paths.yaml")
        cmd_gpu = comfyui.build_command(
            Path("/scratch/ComfyUI"), "/opt/conda/bin/python", 8189, gpu=1,
            extra_model_paths=cfg,
        )
        self.assertIn("--listen", cmd_gpu)
        self.assertEqual(cmd_gpu[cmd_gpu.index("--listen") + 1], "127.0.0.1")
        self.assertEqual(cmd_gpu[cmd_gpu.index("--port") + 1], "8189")
        self.assertEqual(cmd_gpu[cmd_gpu.index("--cuda-device") + 1], "1")
        self.assertEqual(cmd_gpu[-2:], ["--extra-model-paths-config", str(cfg)])
        cmd_cpu = comfyui.build_command(Path("/scratch/ComfyUI"), "/opt/conda/bin/python", 8188, cpu_only=True)
        self.assertIn("--cpu", cmd_cpu)
        self.assertNotIn("--cuda-device", cmd_cpu)
        self.assertNotIn("--extra-model-paths-config", cmd_cpu)

    def test_write_downloads_model_paths_yaml(self):
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            home = Path(d)
            cfg = comfyui.write_downloads_model_paths(home)
            self.assertTrue((home / "Downloads").is_dir())
            self.assertTrue(cfg.is_file())
            text = cfg.read_text(encoding="utf-8")
            self.assertIn("kdesktop_downloads:", text)
            self.assertIn("is_default: false", text)
            self.assertIn(f"base_path: {json.dumps(str(home / 'Downloads'))}", text)
            for key in ("checkpoints", "loras", "vae", "diffusion_models", "text_encoders", "controlnet"):
                self.assertIn(f"  {key}: .", text)

    def test_ollama_url_and_loopback_env(self):
        self.assertTrue(ai_tools.ollama_download_url("x86_64").endswith("ollama-linux-amd64.tar.zst"))
        self.assertTrue(ai_tools.ollama_download_url("aarch64").endswith("ollama-linux-arm64.tar.zst"))
        with self.assertRaisesRegex(RuntimeError, "Unsupported architecture"):
            ai_tools.ollama_download_url("mips64")
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            home = Path(d)
            env = ai_tools.ollama_env(home, port=11435)
            self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11435")
            self.assertEqual(Path(env["OLLAMA_MODELS"]), home / ".ollama/models")
            self.assertEqual(env["CUDA_DEVICE_ORDER"], "PCI_BUS_ID")
            self.assertIn(str(home / ".local/opt/ollama/bin"), env["PATH"])

    def test_lmstudio_elf_check_and_container_flags(self):
        with tempfile.TemporaryDirectory(dir=desktop.ROOT) as d:
            sample = Path(d) / "LM-Studio.AppImage"
            sample.write_bytes(b"<!doctype html>")
            with self.assertRaisesRegex(RuntimeError, "valid Linux AppImage"):
                ai_tools._verify_elf(sample)
            sample.write_bytes(b"\x7fELF" + b"\x00" * 16)
            ai_tools._verify_elf(sample)
            cmd = ai_tools.build_lmstudio_command(sample)
            self.assertIn("--no-sandbox", cmd)
            self.assertIn("--disable-gpu-sandbox", cmd)
            self.assertIn("--disable-dev-shm-usage", cmd)

    def test_comfyui_select_device_validates_dual_t4_and_cpu(self):
        dual_t4 = [
            {"index": 0, "name": "Tesla T4", "memory_total_mb": 15360, "memory_free_mb": 15000, "driver": "550"},
            {"index": 1, "name": "Tesla T4", "memory_total_mb": 15360, "memory_free_mb": 15000, "driver": "550"},
        ]
        torch_dual = {"available": True, "count": 2}
        with patch.object(comfyui, "gpu_info", return_value=dual_t4), \
             patch.object(comfyui, "pytorch_gpu_info", return_value=torch_dual):
            self.assertEqual(comfyui._select_device(1, False, sys.executable), (1, False))
            with self.assertRaisesRegex(RuntimeError, "Requested GPU 2"):
                comfyui._select_device(2, False, sys.executable)
        with patch.object(comfyui, "gpu_info", return_value=[]), \
             patch.object(comfyui, "pytorch_gpu_info", return_value={"available": False}):
            self.assertEqual(comfyui._select_device(0, False, sys.executable), (None, True))
