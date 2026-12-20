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
        ".config/xfce4", ".config/xfce4/terminal", ".config/autostart",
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
    seed(".config/xfce4/helpers.rc",
         "FileManager=Thunar\nTerminalEmulator=xfce4-terminal\n")
    seed(".config/xfce4/terminal/terminalrc",
         "[Configuration]\nFontName=DejaVu Sans Mono 11\nMiscMenubarDefault=FALSE\n"
         "ColorForeground=#ebedf2\nColorBackground=#132133\n")
    channels = ".config/xfce4/xfconf/xfce-perchannel-xml/"
    panel = Path("/etc/xdg/xfce4/panel/default.xml")
    if panel.is_file():
        seed(channels + "xfce4-panel.xml", panel.read_text(encoding="utf-8"))
    seed(channels + "xfwm4.xml", """<channel name="xfwm4" version="1.0">
  <property name="general" type="empty">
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
         "Open the Applications menu for Terminal, Mousepad and Ristretto.\n"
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
        LIBGL_ALWAYS_SOFTWARE="1", NO_AT_BRIDGE="1",
    )
    return {k: str(v) for k, v in env.items()}
