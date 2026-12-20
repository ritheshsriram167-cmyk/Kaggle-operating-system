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
from kdesktop import runtime, storage, supervisor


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
        self.assertTrue((home / ".config/xfce4/panel/whiskermenu-1.rc").is_file())
        self.assertIn("Exec=firefox %u",
                      (home / ".config/xfce4/panel/launcher-2/firefox.desktop").read_text())
        with patch.dict(os.environ, {"KAGGLE_USER_SECRETS_TOKEN": "sensitive",
                                     "DBUS_SESSION_BUS_ADDRESS": "unrelated"}):
            env = storage.environment(home, self.run, ":91")
        self.assertTrue(all(Path(env[k]).is_relative_to(home) for k in (
            "HOME", "TMPDIR", "XDG_CACHE_HOME", "XDG_DATA_HOME", "KAGGLE_DESKTOP_DATA",
            "HF_HOME", "PIP_CACHE_DIR", "TORCH_HOME"
        )))
        self.assertEqual(env["BROWSER"], "firefox")
        self.assertEqual(env["GDK_BACKEND"], "x11")
        self.assertEqual(env["MOZ_ENABLE_WAYLAND"], "0")
        self.assertEqual(env["MOZ_DISABLE_CONTENT_SANDBOX"], "1")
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
