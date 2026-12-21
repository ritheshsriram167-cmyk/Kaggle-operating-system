"""Select real, writable scratch space without falling back to notebook output."""
import os
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

KAGGLE = Path("/kaggle")
INPUT = KAGGLE / "input"
OUTPUT = KAGGLE / "working"
CANDIDATES = (KAGGLE / "temp", KAGGLE / "tmp", Path("/tmp"), Path("/var/tmp"))


def space(path):
    free = shutil.disk_usage(path).free
    return f"{free:,} bytes ({free / 2**30:.2f} GiB) free"


def check_path(path):
    # In particular, reject a symlink to a subdirectory of working or input.
    resolved = path.resolve()
    if resolved != path.absolute():
        raise ValueError(f"Unexpected link in {path}")
    for excluded in (INPUT, OUTPUT):
        if resolved.is_relative_to(excluded.resolve()) or (
            path.exists() and excluded.exists() and path.samefile(excluded)
        ):
            raise ValueError(f"{path} is in an input or output location")


def private_dir(path):
    check_path(path)
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError(f"Expected a private directory owned by this user at {path}")
    return path


def probe(path):
    check_path(path)
    if path == KAGGLE / "temp":
        path.mkdir(exist_ok=True)
    if not path.is_dir():
        raise ValueError("directory missing")
    # os.access() is especially misleading for a root notebook or a full volume.
    with tempfile.TemporaryFile(dir=path) as f:
        f.write(b"scratch probe")
        f.flush()
    free = shutil.disk_usage(path).free
    if free <= 0:
        raise ValueError("no free blocks")
    return free


def choose_scratch(runtime, *, remember=True):
    # Pin the volume across stop/restart so a change in free space never hides work.
    pin = runtime / "scratch"
    if pin.exists():
        selected = Path(pin.read_text().strip())
        if selected not in CANDIDATES:
            raise RuntimeError("Invalid scratch selection in private runtime directory")
        probe(selected)
        return selected
    available = {}
    for path in CANDIDATES:
        try:
            available[path] = probe(path)
            print(f"  {path}   {space(path)}")
        except (OSError, ValueError) as error:
            print(f"  {path}   unavailable ({error})")
    if not available:
        raise RuntimeError("No writable temporary storage found. Check the session and quota.")
    # Prefer Kaggle scratch. Use a system temp directory only as a fallback.
    kaggle = [p for p in available if p.parent == KAGGLE]
    selected = max(kaggle or available, key=available.get)
    if remember:
        pin.write_text(str(selected))
    return selected


def prepare_home(scratch, *, repo=None, python_bin=None):
    repo_dir = Path(repo or Path(__file__).resolve().parents[1]).resolve()
    py_exe = str(python_bin or os.environ.get("KAGGLE_DESKTOP_PYTHON") or sys.executable)
    home = private_dir(scratch / "kaggle-desktop")
    for folder in (
        "Data", "Desktop", "Documents", "Downloads", "Pictures", "Videos",
        "Music", "Public", "Templates", ".cache", ".config", ".local",
        ".local/bin", ".local/share", ".local/share/applications", ".local/state",
        ".tmp", ".config/gtk-3.0",
        ".config/xfce4", ".config/xfce4/terminal", ".config/xfce4/panel",
        ".config/xfce4/panel/launcher-2", ".config/xfce4/panel/launcher-3",
        ".config/xfce4/panel/launcher-4", ".config/xfce4/panel/launcher-5",
        ".config/xfce4/panel/launcher-6",
        ".config/autostart",
        ".config/xfce4/xfconf", ".config/xfce4/xfconf/xfce-perchannel-xml",
    ):
        path = home / folder
        check_path(path)
        path.mkdir(mode=0o700, exist_ok=True)

    def seed(name, data):
        path = home / name
        if not path.exists() and not path.is_symlink():
            path.write_text(data, encoding="utf-8")

    folders = dict(DESKTOP="Desktop", DOWNLOAD="Downloads", DOCUMENTS="Documents",
                   PICTURES="Pictures", MUSIC="Music", VIDEOS="Videos",
                   PUBLICSHARE="Public", TEMPLATES="Templates")
    seed(".config/user-dirs.dirs", "".join(
        f'XDG_{key}_DIR="$HOME/{name}"\n' for key, name in folders.items()
    ))
    seed(".config/gtk-3.0/bookmarks", "".join(
        f"{path.as_uri()} {label}\n" for path, label in (
            (home / "Data", "Data · temporary"),
            (home / "Downloads", "Downloads"),
            (INPUT, "Kaggle input · read only"),
            (OUTPUT, "Kaggle working · outputs"),
        )
    ))
    helpers_path = home / ".config/xfce4/helpers.rc"
    default_helpers = (
        "FileManager=Thunar\n"
        "TerminalEmulator=xfce4-terminal\n"
        "WebBrowser=firefox\n"
    )
    if not helpers_path.exists() and not helpers_path.is_symlink():
        helpers_path.write_text(default_helpers, encoding="utf-8")
    elif helpers_path.is_file() and not helpers_path.is_symlink():
        existing = helpers_path.read_text(encoding="utf-8")
        if not any(line.startswith("WebBrowser=") for line in existing.splitlines()):
            sep = "" if not existing or existing.endswith("\n") else "\n"
            helpers_path.write_text(existing + sep + "WebBrowser=firefox\n", encoding="utf-8")
    seed(".config/xfce4/terminal/terminalrc",
         "[Configuration]\nFontName=DejaVu Sans Mono 11\nMiscMenubarDefault=FALSE\n"
         "ColorForeground=#ebedf2\nColorBackground=#132133\n")
    seed(".config/xfce4/panel/whiskermenu-1.rc",
         "favorites=firefox.desktop,comfyui.desktop,ollama.desktop,lmstudio.desktop,"
         "system-resources.desktop,thunar.desktop,xfce4-terminal.desktop,"
         "org.xfce.mousepad.desktop,org.xfce.ristretto.desktop,org.gnome.Evince.desktop,"
         "xfce4-taskmanager.desktop\n"
         "button-icon=start-here\n"
         "show-button-icon=true\n"
         "show-button-title=false\n"
         "position-search-alternate=true\n"
         "position-categories-alternate=true\n"
         "position-commands-alternate=true\n"
         "menu-width=520\n"
         "menu-height=460\n"
         "show-command-switchuser=false\n"
         "show-command-lockscreen=false\n"
         "show-command-suspend=false\n"
         "show-command-hibernate=false\n"
         "show-command-restart=false\n"
         "show-command-shutdown=false\n"
         "show-command-logout=false\n")
    def seed_exec(name, data):
        path = home / name
        if not path.exists() and not path.is_symlink():
            path.write_text(data, encoding="utf-8")
            os.chmod(path, 0o755)

    q_repo = shlex.quote(str(repo_dir))
    q_py = shlex.quote(py_exe)
    comfy_script = home / ".local/bin/kdesktop-comfyui"
    ollama_script = home / ".local/bin/kdesktop-ollama"
    lmstudio_script = home / ".local/bin/kdesktop-lmstudio"
    resources_script = home / ".local/bin/kdesktop-resources"
    seed_exec(
        ".local/bin/kdesktop-comfyui",
        "#!/bin/sh\n"
        f"export PYTHONPATH={q_repo}${{PYTHONPATH:+:$PYTHONPATH}}\n"
        f"export KAGGLE_DESKTOP_PYTHON={q_py}\n"
        f"export KAGGLE_DESKTOP_REPO={q_repo}\n"
        "export CUDA_DEVICE_ORDER=PCI_BUS_ID\n"
        f"exec {q_py} -B -m kdesktop.comfyui \"$@\"\n",
    )
    seed_exec(
        ".local/bin/kdesktop-ollama",
        "#!/bin/sh\n"
        f"export PYTHONPATH={q_repo}${{PYTHONPATH:+:$PYTHONPATH}}\n"
        f"export KAGGLE_DESKTOP_PYTHON={q_py}\n"
        f"export KAGGLE_DESKTOP_REPO={q_repo}\n"
        "export CUDA_DEVICE_ORDER=PCI_BUS_ID\n"
        f"exec {q_py} -B -m kdesktop.ai_tools ollama \"$@\"\n",
    )
    seed_exec(
        ".local/bin/kdesktop-lmstudio",
        "#!/bin/sh\n"
        f"export PYTHONPATH={q_repo}${{PYTHONPATH:+:$PYTHONPATH}}\n"
        f"export KAGGLE_DESKTOP_PYTHON={q_py}\n"
        f"export KAGGLE_DESKTOP_REPO={q_repo}\n"
        "export CUDA_DEVICE_ORDER=PCI_BUS_ID\n"
        f"exec {q_py} -B -m kdesktop.ai_tools lmstudio \"$@\"\n",
    )
    seed_exec(
        ".local/bin/kdesktop-resources",
        "#!/bin/sh\n"
        f"export PYTHONPATH={q_repo}${{PYTHONPATH:+:$PYTHONPATH}}\n"
        f"export KAGGLE_DESKTOP_PYTHON={q_py}\n"
        f"export KAGGLE_DESKTOP_REPO={q_repo}\n"
        "export CUDA_DEVICE_ORDER=PCI_BUS_ID\n"
        f"exec {q_py} -B -m kdesktop.resources \"$@\"\n",
    )
    comfy_entry = (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        "Name=ComfyUI\n"
        "Comment=Auto-install and launch ComfyUI on GPU 0 (port 8188)\n"
        f"Exec={shlex.quote(str(comfy_script))} launch --gpu 0 --port 8188 --open\n"
        "Icon=applications-graphics\n"
        "Terminal=true\n"
        "Categories=Graphics;Science;\n"
    )
    comfy_gpu1_entry = (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        "Name=ComfyUI (GPU 1)\n"
        "Comment=Launch a second ComfyUI instance on GPU 1 (port 8189)\n"
        f"Exec={shlex.quote(str(comfy_script))} launch --gpu 1 --port 8189 --open\n"
        "Icon=applications-graphics\n"
        "Terminal=true\n"
        "Categories=Graphics;Science;\n"
    )
    resources_entry = (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        "Name=System Resources\n"
        "Comment=Inspect CPU, RAM, scratch disk, GPUs (T4 x2) and PyTorch CUDA\n"
        f"Exec={shlex.quote(str(resources_script))}\n"
        "Icon=utilities-system-monitor\n"
        "Terminal=true\n"
        "Categories=System;\n"
    )
    ollama_entry = (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        "Name=Ollama\n"
        "Comment=Auto-install and start Ollama LLM server (127.0.0.1:11434, uses dual T4s)\n"
        f"Exec={shlex.quote(str(ollama_script))} launch\n"
        "Icon=utilities-terminal\n"
        "Terminal=true\n"
        "Categories=Development;Science;\n"
    )
    lmstudio_entry = (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        "Name=LM Studio\n"
        "Comment=Auto-install and launch LM Studio AppImage (extracted, no FUSE)\n"
        f"Exec={shlex.quote(str(lmstudio_script))} launch\n"
        "Icon=applications-science\n"
        "Terminal=true\n"
        "Categories=Development;Science;\n"
    )
    seed_exec(".local/share/applications/comfyui.desktop", comfy_entry)
    seed_exec(".local/share/applications/comfyui-gpu1.desktop", comfy_gpu1_entry)
    seed_exec(".local/share/applications/ollama.desktop", ollama_entry)
    seed_exec(".local/share/applications/lmstudio.desktop", lmstudio_entry)
    seed_exec(".local/share/applications/system-resources.desktop", resources_entry)
    seed_exec("Desktop/ComfyUI.desktop", comfy_entry)
    seed_exec("Desktop/Ollama.desktop", ollama_entry)
    seed_exec("Desktop/LM Studio.desktop", lmstudio_entry)
    seed_exec("Desktop/System Resources.desktop", resources_entry)
    for launcher_id, filename, name, exec_cmd, icon, comment, term in (
        (2, "firefox.desktop", "Firefox Web Browser", "firefox %u", "firefox", "Browse the web", "false"),
        (3, "thunar.desktop", "File Manager", "thunar %F", "system-file-manager", "Browse files", "false"),
        (4, "xfce4-terminal.desktop", "Terminal", "xfce4-terminal", "utilities-terminal", "Open terminal", "false"),
        (5, "mousepad.desktop", "Text Editor", "mousepad %F", "accessories-text-editor", "Edit text files", "false"),
        (6, "comfyui.desktop", "ComfyUI",
         f"{shlex.quote(str(comfy_script))} launch --gpu 0 --port 8188 --open",
         "applications-graphics", "Auto-install and launch ComfyUI", "true"),
    ):
        seed(
            f".config/xfce4/panel/launcher-{launcher_id}/{filename}",
            "[Desktop Entry]\n"
            "Version=1.0\n"
            "Type=Application\n"
            f"Name={name}\n"
            f"Comment={comment}\n"
            f"Exec={exec_cmd}\n"
            f"Icon={icon}\n"
            f"Terminal={term}\n",
        )
    channels = ".config/xfce4/xfconf/xfce-perchannel-xml/"
    seed(channels + "xsettings.xml", """<channel name="xsettings" version="1.0">
  <property name="Net" type="empty">
    <property name="ThemeName" type="string" value="Arc-Dark"/>
    <property name="IconThemeName" type="string" value="Papirus-Dark"/>
  </property>
  <property name="Gtk" type="empty">
    <property name="FontName" type="string" value="Noto Sans 10"/>
    <property name="MonospaceFontName" type="string" value="DejaVu Sans Mono 10"/>
    <property name="CursorThemeName" type="string" value="Adwaita"/>
  </property>
  <property name="Xft" type="empty">
    <property name="Antialias" type="int" value="1"/>
    <property name="Hinting" type="int" value="1"/>
    <property name="HintStyle" type="string" value="hintslight"/>
    <property name="RGBA" type="string" value="rgb"/>
    <property name="DPI" type="int" value="96"/>
  </property>
</channel>
""")
    seed(channels + "xfce4-panel.xml", """<channel name="xfce4-panel" version="1.0">
  <property name="configver" type="int" value="2"/>
  <property name="panels" type="array">
    <value type="int" value="1"/>
    <property name="panel-1" type="empty">
      <property name="position" type="string" value="p=8;x=0;y=0"/>
      <property name="position-locked" type="bool" value="true"/>
      <property name="length" type="uint" value="100"/>
      <property name="size" type="uint" value="36"/>
      <property name="background-style" type="uint" value="0"/>
      <property name="plugin-ids" type="array">
        <value type="int" value="1"/>
        <value type="int" value="2"/>
        <value type="int" value="3"/>
        <value type="int" value="4"/>
        <value type="int" value="5"/>
        <value type="int" value="6"/>
        <value type="int" value="7"/>
        <value type="int" value="8"/>
        <value type="int" value="9"/>
        <value type="int" value="10"/>
      </property>
    </property>
  </property>
  <property name="plugins" type="empty">
    <property name="plugin-1" type="string" value="whiskermenu"/>
    <property name="plugin-2" type="string" value="launcher">
      <property name="items" type="array">
        <value type="string" value="firefox.desktop"/>
      </property>
    </property>
    <property name="plugin-3" type="string" value="launcher">
      <property name="items" type="array">
        <value type="string" value="thunar.desktop"/>
      </property>
    </property>
    <property name="plugin-4" type="string" value="launcher">
      <property name="items" type="array">
        <value type="string" value="xfce4-terminal.desktop"/>
      </property>
    </property>
    <property name="plugin-5" type="string" value="launcher">
      <property name="items" type="array">
        <value type="string" value="mousepad.desktop"/>
      </property>
    </property>
    <property name="plugin-6" type="string" value="launcher">
      <property name="items" type="array">
        <value type="string" value="comfyui.desktop"/>
      </property>
    </property>
    <property name="plugin-7" type="string" value="tasklist">
      <property name="grouping" type="uint" value="1"/>
      <property name="show-handle" type="bool" value="false"/>
    </property>
    <property name="plugin-8" type="string" value="separator">
      <property name="expand" type="bool" value="true"/>
      <property name="style" type="uint" value="0"/>
    </property>
    <property name="plugin-9" type="string" value="systray">
      <property name="square-icons" type="bool" value="true"/>
    </property>
    <property name="plugin-10" type="string" value="clock"/>
  </property>
</channel>
""")
    seed(channels + "xfce4-desktop.xml", """<channel name="xfce4-desktop" version="1.0">
  <property name="backdrop" type="empty">
    <property name="screen0" type="empty">
      <property name="monitorVNC-0" type="empty">
        <property name="workspace0" type="empty">
          <property name="color-style" type="int" value="2"/>
          <property name="image-style" type="int" value="0"/>
          <property name="rgba1" type="array">
            <value type="double" value="0.086275"/>
            <value type="double" value="0.176471"/>
            <value type="double" value="0.247059"/>
            <value type="double" value="1.000000"/>
          </property>
          <property name="rgba2" type="array">
            <value type="double" value="0.043137"/>
            <value type="double" value="0.074510"/>
            <value type="double" value="0.117647"/>
            <value type="double" value="1.000000"/>
          </property>
        </property>
        <property name="workspace1" type="empty">
          <property name="color-style" type="int" value="2"/>
          <property name="image-style" type="int" value="0"/>
          <property name="rgba1" type="array">
            <value type="double" value="0.086275"/>
            <value type="double" value="0.176471"/>
            <value type="double" value="0.247059"/>
            <value type="double" value="1.000000"/>
          </property>
          <property name="rgba2" type="array">
            <value type="double" value="0.043137"/>
            <value type="double" value="0.074510"/>
            <value type="double" value="0.117647"/>
            <value type="double" value="1.000000"/>
          </property>
        </property>
      </property>
      <property name="monitor0" type="empty">
        <property name="workspace0" type="empty">
          <property name="color-style" type="int" value="2"/>
          <property name="image-style" type="int" value="0"/>
          <property name="rgba1" type="array">
            <value type="double" value="0.086275"/>
            <value type="double" value="0.176471"/>
            <value type="double" value="0.247059"/>
            <value type="double" value="1.000000"/>
          </property>
          <property name="rgba2" type="array">
            <value type="double" value="0.043137"/>
            <value type="double" value="0.074510"/>
            <value type="double" value="0.117647"/>
            <value type="double" value="1.000000"/>
          </property>
        </property>
        <property name="workspace1" type="empty">
          <property name="color-style" type="int" value="2"/>
          <property name="image-style" type="int" value="0"/>
          <property name="rgba1" type="array">
            <value type="double" value="0.086275"/>
            <value type="double" value="0.176471"/>
            <value type="double" value="0.247059"/>
            <value type="double" value="1.000000"/>
          </property>
          <property name="rgba2" type="array">
            <value type="double" value="0.043137"/>
            <value type="double" value="0.074510"/>
            <value type="double" value="0.117647"/>
            <value type="double" value="1.000000"/>
          </property>
        </property>
      </property>
    </property>
  </property>
</channel>
""")
    seed(channels + "xfwm4.xml", """<channel name="xfwm4" version="1.0">
  <property name="general" type="empty">
    <property name="theme" type="string" value="Arc-Dark"/>
    <property name="title_font" type="string" value="Noto Sans Bold 10"/>
    <property name="button_layout" type="string" value="O|HMC"/>
    <property name="use_compositing" type="bool" value="false"/>
    <property name="workspace_count" type="int" value="2"/>
  </property>
</channel>
""")
    seed(channels + "xfce4-session.xml", """<channel name="xfce4-session" version="1.0">
  <property name="general" type="empty">
    <property name="SaveOnExit" type="bool" value="false"/>
  </property>
</channel>
""")
    # Without a login password, an automatic screen locker can strand a session.
    for service in ("xfce4-screensaver", "light-locker", "xfce4-power-manager"):
        seed(f".config/autostart/{service}.desktop", "[Desktop Entry]\nHidden=true\n")
    seed(".config/autostart/scratch.desktop",
         "[Desktop Entry]\nType=Application\nName=Open scratch home\n"
         f"Exec=thunar {home}\nOnlyShowIn=XFCE;\n")
    seed("Desktop/Read me.txt",
         f"Scratch home    {home}\n"
         "This session is temporary. Keep datasets and downloads in Home.\n"
         "Use the bottom dock or menu for Firefox, ComfyUI, Files, Terminal and Mousepad.\n"
         "ComfyUI auto-installs into $HOME/ComfyUI the first time you open it and runs\n"
         "in Firefox at http://127.0.0.1:8188 (GPU 0). On dual T4 sessions, use\n"
         "ComfyUI (GPU 1) from Whisker Menu for a second instance on port 8189.\n"
         "Open System Resources to verify CPU, RAM, disk, GPUs and PyTorch CUDA.\n"
         "Turn on Kaggle Internet access for Firefox web browsing, and only visit\n"
         "trusted sites (Firefox runs as root with its content sandbox disabled\n"
         "for container compatibility).\n"
         "The Thunar sidebar links to Kaggle input and working.\n"
         "Copy selected results to /kaggle/working and download or save them "
         "before the session ends. Check available space with df -h .\n")
    return home


def toolchain():
    # Keep notebook credentials, other D-Bus sessions and authentication variables
    # out of the supervisor and GUI. This is hygiene, not a new security boundary.
    return {k: os.environ[k] for k in (
        "PATH", "LD_LIBRARY_PATH", "CONDA_PREFIX", "CUDA_HOME", "CUDA_PATH", "CUDA_ROOT",
        "CUDA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER",
        "NVIDIA_VISIBLE_DEVICES", "NVIDIA_DRIVER_CAPABILITIES",
        "PYTORCH_CUDA_ALLOC_CONF", "PYTORCH_ALLOC_CONF",
        "OMP_NUM_THREADS", "MKL_NUM_THREADS",
        "VIRTUAL_ENV", "TZ", "KAGGLE_DESKTOP_PYTHON", "KAGGLE_DESKTOP_REPO",
    ) if k in os.environ}


def environment(home, runtime, display):
    env = toolchain()
    nvidia_bin = Path("/usr/local/nvidia/bin")
    if nvidia_bin.is_dir():
        parts = env.get("PATH", "").split(os.pathsep) if env.get("PATH") else []
        if str(nvidia_bin) not in parts:
            parts.append(str(nvidia_bin))
            env["PATH"] = os.pathsep.join(parts)
    env.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    env.update(
        HOME=home, USER="root", LOGNAME="root", SHELL="/bin/bash", LANG="C.UTF-8",
        DISPLAY=display, XAUTHORITY=runtime / "Xauthority", XDG_RUNTIME_DIR=runtime,
        XDG_CONFIG_HOME=home / ".config", XDG_DATA_HOME=home / ".local/share",
        XDG_STATE_HOME=home / ".local/state", XDG_CACHE_HOME=home / ".cache",
        XDG_CURRENT_DESKTOP="XFCE", XDG_SESSION_TYPE="x11", XDG_SESSION_DESKTOP="xfce",
        TMPDIR=home / ".tmp", TEMP=home / ".tmp", TMP=home / ".tmp",
        HF_HOME=home / ".cache/huggingface", TORCH_HOME=home / ".cache/torch",
        PIP_CACHE_DIR=home / ".cache/pip", MPLCONFIGDIR=home / ".config/matplotlib",
        KAGGLE_DESKTOP_DATA=home / "Data", KAGGLE_DESKTOP_OUTPUT=OUTPUT,
        LIBGL_ALWAYS_SOFTWARE="1", NO_AT_BRIDGE="1", GDK_BACKEND="x11",
        BROWSER="firefox", MOZ_ENABLE_WAYLAND="0",
        # Root Docker containers without unprivileged userns crash Firefox tabs.
        MOZ_DISABLE_CONTENT_SANDBOX="1",
    )
    return {k: str(v) for k, v in env.items()}
