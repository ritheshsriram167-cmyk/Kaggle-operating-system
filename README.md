# XFCE desktop for Kaggle notebooks

Run a graphical Linux workspace inside your **current interactive Kaggle session**. Browse documentation and web apps in the latest **Firefox** (official `.deb`, no Snap), inspect datasets in Thunar, edit scripts in Mousepad, preview plots in Ristretto and PDFs in Evince, and run notebook Python from XFCE Terminal. The desktop uses a modern dark XFCE layout (**Arc-Dark**, **Papirus-Dark** icons, **Noto Sans**, and **Whisker Menu** with a bottom dock). The browser viewer supports keyboard and mouse input, clipboard transfer, full screen and display resizing.

This uses the notebook's existing Linux distribution, kernel, users, packages and resource limits. It does not boot Ubuntu, start a VM, provide systemd or grant host access. The desktop ends with the session. Expect software-rendered graphics, no audio forwarding and network-dependent responsiveness.

**Use only for permitted ML and data-science work.** Kaggle’s [acceptable use policy](https://www.kaggle.com/aup) excludes unrelated workloads. Review [Kaggle's guidance on compute use](https://www.kaggle.com/product-feedback/766456) and your competition rules. Do not use this for general hosting, sharing access, avoiding idle limits or bypassing Internet restrictions. Kaggle has not endorsed this project.

## Start in Kaggle

1. Open a **private**, interactive Python notebook. Use a standard Kaggle Linux image with root package access. Turn on Internet for the first package install if the notebook rules permit it. A CPU session works. Choose a GPU only when your analysis needs one.
2. In **Add-ons → Secrets**, create `DESKTOP_PASSWORD` and grant this notebook access. Use a unique, randomly generated passphrase of 16–256 characters on one line. Do not reuse your Kaggle password or put the value in a cell.
3. Have your trigger copy the **whole repository** into the container. The examples below use `/tmp/desktop-repo`. Change that path to match your trigger. In a notebook cell run

   ```python
   !python /tmp/desktop-repo/desktop.py start
   ```

   From a shell in the repository root the equivalent command is `python desktop.py start`. A Python trigger can call it with error propagation using

   ```python
   import subprocess, sys
   subprocess.run([sys.executable, "/tmp/desktop-repo/desktop.py", "start"], check=True)
   ```

   The command installs missing desktop packages through apt and the latest native **Firefox** `.deb` from Mozilla's official APT repository (with GPG fingerprint verification) inside the Kaggle container. It starts the desktop, checks X11, the window manager, the viewer and the VNC authentication mode, then returns control to the notebook. Repeating `start` reports the existing session. No GitHub token, local client install or public tunnel is needed.

4. Open **Run → Kaggle Jupyter Server** in that same running session. Copy the **VS Code Compatible URL**. In a private browser tab append the exact suffix printed by `start` to the URL, removing only a trailing slash from the base. Keep the final slash on the suffix. For example, if the printed suffix is `/proxy/41235/`, a base ending in `/proxy` will end in `/proxy/proxy/41235/` after editing. The port is allocated at startup.
5. Open the resulting HTTPS address. Enter the value of `DESKTOP_PASSWORD` and click **Connect**. Thunar opens in the temporary home. Use the bottom dock or **Whisker Menu** to launch Firefox, Files, Terminal or Mousepad.

**Keep the entire Kaggle URL secret.** It can grant access to the notebook itself. Never paste it into a cell, screenshot, issue or shared document. The script prints only the route suffix. The desktop password protects the viewer and cannot protect a leaked notebook session.

### What the connection requires

Kaggle documents its [experimental Jupyter Server and browser entry point](https://www.kaggle.com/docs/notebooks). The [standard image requirements](https://github.com/Kaggle/docker-python/blob/main/kaggle_requirements.txt) list Jupyter Server Proxy. The viewer uses its [port forwarding route](https://jupyter-server-proxy.readthedocs.io/en/latest/arbitrary-ports-hosts.html) through the existing session. An installed package does not guarantee that the managed server enables this route or forwards WebSockets. **Live Kaggle connectivity has not been tested here.** If the route is unavailable, stop the desktop. There is no external relay fallback.

The setup expects Python 3.10+, Kaggle Secrets, `aiohttp`, Jupyter Server Proxy and Ubuntu/Debian packages including TigerVNC with Unix socket support. It refuses to provision outside an interactive Kaggle environment, including a batch **Save & Run All**. Keep your trigger out of batch runs.

## Where work goes

At startup, the script creates `/kaggle/temp` if needed and permitted, then checks it and any existing `/kaggle/tmp` with real temporary writes. It prefers the writable Kaggle candidate with the most available bytes. Only when neither works does it choose between `/tmp` and `/var/tmp`. It rejects symlinked paths and input/output locations. It reports free bytes and GiB from the filesystem. Different paths may share one volume, so do not add the numbers together. Quotas and concurrent writes can reduce usable capacity.

The selected location is pinned for the session. If it fills up, clear space there rather than switching homes. These defaults apply to desktop processes. Your notebook's current directory and home stay as they were.

| Path in the desktop | Purpose |
| --- | --- |
| `$HOME` | `<selected scratch>/kaggle-desktop`, Thunar's initial folder |
| `$HOME/Data` | Temporary analysis data, also available as `$KAGGLE_DESKTOP_DATA` |
| `$HOME/Downloads`, `Documents`, `Pictures`, `Desktop` | XDG user folders in scratch |
| `$HOME/.cache`, `.local/share`, `.tmp` | Caches, app data and temporary files, including defaults for pip, PyTorch and Hugging Face |
| `/kaggle/input` | Attached data, normally read-only |
| `/kaggle/working` | Selected results for download or Kaggle output, also `$KAGGLE_DESKTOP_OUTPUT` |

**Scratch disappears when the session ends.** Stopping or restarting the desktop keeps files in that session but closes GUI applications. Save open files first. To keep a result, copy only that file to the **Kaggle working** bookmark in Thunar, or run this in XFCE Terminal after replacing the example filename.

```bash
df -h "$HOME" /kaggle/working
cp -i -- "$HOME/Data/result.csv" /kaggle/working/
```

Refresh the notebook file pane and download the result before ending the session, or use a Kaggle save option that explicitly includes the current output files and verify the saved version. Simply copying into `working` is not a backup. **Save & Run All** executes in a separate session and cannot reproduce manual desktop edits automatically. Never export the entire home, credential files or runtime directory.

## Manage the session

Use the same repository path in each cell.

```python
!python /tmp/desktop-repo/desktop.py status
!python /tmp/desktop-repo/desktop.py doctor
!python /tmp/desktop-repo/desktop.py verify
!python /tmp/desktop-repo/desktop.py resources
```

- `status` reports the active route, display and current free space. It exits nonzero if the desktop is unavailable.
- `doctor` checks Python dependencies, commands, Firefox, storage and container/GPU resources, even before installation. It does not install packages or start a display.
- `verify` checks the XFCE window manager, XDG Downloads, static viewer files, password acceptance and the RFB security type. It connects inside the container. Only a browser check exercises the outer Kaggle proxy.
- `resources` reports CPU cores, cgroup-aware RAM limits, scratch/working disk, every GPU reported by `nvidia-smi` (including dual **Tesla T4 × 2**), CUDA environment variables and PyTorch CUDA visibility.

### ComfyUI auto-installer & dual T4 GPUs

ComfyUI is integrated as an **auto-installing trigger** inside the desktop (keeping normal desktop startup fast):

- Click **ComfyUI** on the bottom dock, desktop or Whisker Menu. On first launch it clones `Comfy-Org/ComfyUI` into `$HOME/ComfyUI` (scratch), installs Python dependencies while preserving Kaggle's preinstalled CUDA `torch`/`torchvision`/`torchaudio`, binds loopback-only on `127.0.0.1:8188`, and opens directly in Firefox.
- Models downloaded in Firefox to `$HOME/Downloads` are automatically registered via `~/.config/kdesktop/comfyui-downloads-paths.yaml` (`--extra-model-paths-config`) across standard ComfyUI model folders (`checkpoints`, `loras`, `vae`, `diffusion_models`, `text_encoders`, `controlnet`, etc.) with no moving or copying needed. After a download finishes, press `R` (or click **Refresh**) in ComfyUI so it appears. (Note: any existing `extra_model_paths.yaml` in `$HOME/ComfyUI` stays untouched; organize files into `$HOME/ComfyUI/models/<type>/` if you prefer narrower dropdown lists.)
- On **GPU T4 × 2** sessions, both GPUs remain visible (`CUDA_DEVICE_ORDER=PCI_BUS_ID`, `CUDA_VISIBLE_DEVICES` preserved untouched). ComfyUI uses one GPU per process: click **ComfyUI** for **GPU 0** (`http://127.0.0.1:8188`) and **ComfyUI (GPU 1)** from Whisker Menu for a second instance on **GPU 1** (`http://127.0.0.1:8189`).
- From a notebook cell you can also pre-install or control it directly:

  ```python
  !python /tmp/desktop-repo/desktop.py start --with-comfyui
  !python /tmp/desktop-repo/desktop.py comfyui --launch --gpu 0 --port 8188
  !python /tmp/desktop-repo/desktop.py comfyui --launch --gpu 1 --port 8189
  !python /tmp/desktop-repo/desktop.py comfyui --stop --port 8188
  ```

### Ollama & LM Studio auto-installers

Both **Ollama** and **LM Studio** have Desktop/Whisker Menu auto-install triggers (installed into scratch on first launch, keeping normal startup fast):

- **Ollama:** Extracts the official Linux tarball (`ollama.com/download/ollama-linux-*.tar.zst`) into `~/.local/opt/ollama` (no `systemd` needed), stores weights in `~/.ollama/models`, binds loopback-only on `127.0.0.1:11434`, and automatically splits large models across **both T4 GPUs (~30 GiB VRAM)**.
- **LM Studio:** Downloads the official Linux x64 AppImage (`lmstudio.ai/download/linux`), verifies the ELF binary header, extracts it into `~/.local/opt/lm-studio/squashfs-root` using `--appimage-extract` (no FUSE required in Docker), and launches with `--no-sandbox --disable-gpu-sandbox --disable-dev-shm-usage` for root container compatibility. *(Same root-container caveat as Firefox: only load trusted models/content inside a private notebook.)*
- Pre-install or launch from a cell:

  ```python
  !python /tmp/desktop-repo/desktop.py start --with-ai        # ComfyUI + Ollama + LM Studio
  !python /tmp/desktop-repo/desktop.py start --with-ollama    # or --with-lmstudio
  !python /tmp/desktop-repo/desktop.py ollama --launch --pull llama3.2:3b
  !python /tmp/desktop-repo/desktop.py ollama --stop
  !python /tmp/desktop-repo/desktop.py lmstudio --launch
  ```

To change the starting resolution, reload a rotated secret or recover from a locked screen, save files and restart. Retrieve the **new** route suffix.

```python
!python /tmp/desktop-repo/desktop.py restart --resolution 1280x800
```

The initial size defaults to 1440×900. **Fit screen** scales the image. **Resize desktop** requests a new remote resolution. **Actual size** preserves pixels with scrolling. For slower links, use a smaller starting resolution and Fit screen. **Clipboard** transfers plain text explicitly. Paste into the box, click **Send to desktop**, then use Paste in the application. For the reverse direction copy text in XFCE and open Clipboard.

**Disconnect** closes only the viewer. To end the desktop, run

```python
!python /tmp/desktop-repo/desktop.py stop
```

Stop closes the managed desktop and its gateway. It leaves container packages and your scratch home in place. Session timeouts, quota limits and Kaggle's idle policies still apply.

## Verify a live session

1. Run `verify`, open the session URL and sign in. Check that a wrong passphrase is refused.
2. Open Terminal and run `echo "$HOME"`, `xdg-user-dir DOWNLOAD` and `df -h "$HOME"`. The paths should match the printed scratch home. Check the input and working bookmarks in Thunar.
3. Run `mousepad "$HOME/Data/check.txt"`. Type and save a line. Close Mousepad, reopen the file from Thunar and check the content. Test Clipboard and Full screen.
4. Restart and reconnect using the new suffix. Check that `Data/check.txt` still exists. Stop, check that `status` reports stopped and confirm the old tab cannot reconnect.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Guard or secret error | Use an interactive Kaggle CPU/GPU notebook. Confirm the secret label, access toggle and length. |
| apt errors | Check Internet permission, available space, distro package availability and the first apt error. Do not disable signature checks. |
| Startup exits early | Run `doctor`. Inspect `/tmp/kaggle-xfce-0/desktop.log` privately in the same session. The log is replaced on the next start. |
| 404, 403, blank viewer or WebSocket failure | Get a fresh session URL. Check the repeated `/proxy`, the current port and final slash. Use a top-level tab. The Kaggle **Colab Compatible URL** can also open the Jupyter file browser. From a working address ending in `/tree`, replace only `/tree` with the printed suffix. If `verify` passes and the route still fails, the managed proxy may be unavailable. |
| Login temporarily blocked | Wait one minute after six failures. If the Kaggle secret changed, run `restart`. |
| No terminal shortcut | Use the bottom dock or Whisker Menu → Terminal Emulator. If Firefox shows blank pages, confirm Kaggle's notebook **Internet** toggle is enabled. |

### Security and implementation

The browser connects over HTTPS/WSS through the notebook's Jupyter service. The in-container gateway binds to `127.0.0.1` on a dynamically assigned port. It serves only viewer assets, checks the Kaggle proxy origin, rate-limits failures and validates the full desktop passphrase before opening the display socket. No desktop credential is added to the URL or command arguments. TigerVNC has no TCP listener. It uses an owner-only Unix socket, a separate random VNC password per launch and a private X authority cookie. Session metadata and logs live under `/tmp/kaggle-xfce-0`.

The desktop runs as the notebook's container user, normally root. Anyone who controls it can modify notebook files and run code. Other code running as that user can also access the desktop. Because root Docker containers without unprivileged user namespaces crash Firefox content processes, `MOZ_DISABLE_CONTENT_SANDBOX=1` is set for Firefox compatibility—only browse trusted sites in a private notebook. Never publish or forward this gateway. The launcher does not install a tunnel, SSH service, background keepalive or system-wide desktop login.

## Project tests and license

From the repository root, with Python and `aiohttp` available, run `python -B -m unittest discover -s tests -v`. These tests use temporary fixtures, a loopback gateway and a simulated RFB peer. They do not run apt or start XFCE. The optional `node tests/viewer.cjs` test uses an existing Playwright and Chromium installation. Set `CHROME_PATH` to an existing Chrome executable if needed. It intercepts requests and checks the bundled noVNC client against a simulated framebuffer.

See [SOURCES.md](SOURCES.md) for upstream code, revisions, changes and notices. The project is distributed under the [GNU GPL v3](LICENSE). Bundled third-party code retains its original licenses.
