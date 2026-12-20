"""Select real, writable scratch space without falling back to notebook output."""
import os
import shutil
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


def prepare_home(scratch):
    home = private_dir(scratch / "kaggle-desktop")
    for folder in (
        "Data", "Desktop", "Documents", "Downloads", "Pictures", "Videos",
        "Music", "Public", "Templates", ".cache", ".config", ".local",
        ".local/share", ".local/state", ".tmp", ".config/gtk-3.0",
        ".config/xfce4", ".config/xfce4/terminal", ".config/xfce4/panel",
        ".config/xfce4/panel/launcher-2", ".config/xfce4/panel/launcher-3",
        ".config/xfce4/panel/launcher-4", ".config/xfce4/panel/launcher-5",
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
         "favorites=firefox.desktop,thunar.desktop,xfce4-terminal.desktop,"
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
    for launcher_id, filename, name, exec_cmd, icon, comment in (
        (2, "firefox.desktop", "Firefox Web Browser", "firefox %u", "firefox", "Browse the web"),
        (3, "thunar.desktop", "File Manager", "thunar %F", "system-file-manager", "Browse files"),
        (4, "xfce4-terminal.desktop", "Terminal", "xfce4-terminal", "utilities-terminal", "Open terminal"),
        (5, "mousepad.desktop", "Text Editor", "mousepad %F", "accessories-text-editor", "Edit text files"),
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
            "Terminal=false\n",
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
    <property name="plugin-6" type="string" value="tasklist">
      <property name="grouping" type="uint" value="1"/>
      <property name="show-handle" type="bool" value="false"/>
    </property>
    <property name="plugin-7" type="string" value="separator">
      <property name="expand" type="bool" value="true"/>
      <property name="style" type="uint" value="0"/>
    </property>
    <property name="plugin-8" type="string" value="systray">
      <property name="square-icons" type="bool" value="true"/>
    </property>
    <property name="plugin-9" type="string" value="clock"/>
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
         "Use the bottom dock or menu for Firefox, Files, Terminal and Mousepad.\n"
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
        "PATH", "LD_LIBRARY_PATH", "CONDA_PREFIX", "CUDA_HOME", "CUDA_VISIBLE_DEVICES",
        "NVIDIA_VISIBLE_DEVICES", "NVIDIA_DRIVER_CAPABILITIES", "VIRTUAL_ENV", "TZ"
    ) if k in os.environ}


def environment(home, runtime, display):
    env = toolchain()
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
