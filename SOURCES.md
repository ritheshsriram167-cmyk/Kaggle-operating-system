# Sources and licensing

This adaptation was prepared on 2026-12-20 and is distributed under the [GNU General Public License version 3](LICENSE). Preserve this file and the license notices when redistributing the source. Third-party files retain their own terms.

## Adapted code

- [M5Devs / Cloud-Desktop-Colab-kaggle](https://github.com/M5Devs/Cloud-Desktop-Colab-kaggle/blob/a85e2e34efc6ca9c844f64359b3d1d78fb4eec4f/kaggle_desktop.ipynb), revision `a85e2e34efc6ca9c844f64359b3d1d78fb4eec4f`, [GPL v3](https://github.com/M5Devs/Cloud-Desktop-Colab-kaggle/blob/a85e2e34efc6ca9c844f64359b3d1d78fb4eec4f/LICENSE). The notebook package install and XFCE launch sequence in cells 1 and 3–5 informed the adapted commands in [desktop.py](desktop.py) and [supervisor.py](kdesktop/supervisor.py). This version uses selected applications, a combined TigerVNC X server, private authentication, readiness checks, session-owned process groups and Jupyter access. It omits the public SSH reverse tunnel, fixed password, global process cleanup, shell-downloaded installer and browser sandbox override.
- [JupyterHub / Jupyter Remote Desktop Proxy](https://github.com/jupyterhub/jupyter-remote-desktop-proxy/tree/d57fcfa500018ef5c10d54b94d967711735d8154), revision `d57fcfa500018ef5c10d54b94d967711735d8154`. Copyright 2019 University of Dundee. [BSD 3-Clause notice](third_party/jupyter-remote-desktop-proxy.LICENSE). Adapted the Unix socket and disabled TCP arguments from [setup_websockify.py](https://github.com/jupyterhub/jupyter-remote-desktop-proxy/blob/d57fcfa500018ef5c10d54b94d967711735d8154/jupyter_remote_desktop_proxy/setup_websockify.py) for direct Xtigervnc startup with VNC authentication. Adapted the relative WebSocket URL, RFB events, screen resizing and clipboard handling from [js/index.js](https://github.com/jupyterhub/jupyter-remote-desktop-proxy/blob/d57fcfa500018ef5c10d54b94d967711735d8154/js/index.js) in [viewer.js](web/viewer.js). Our gateway authenticates before handing the open channel to noVNC.
- [noVNC lightweight viewer example](https://github.com/novnc/noVNC/blob/v1.7.0/vnc_lite.html). Copyright 2019 The noVNC authors. [BSD 2-Clause notice](third_party/noVNC-example.LICENSE). Adapted the screen container, connection lifecycle and event handling in [web](web). The form, toolbar, transport login and layout are specific to this project.

## Bundled browser library

[noVNC v1.7.0](https://github.com/novnc/noVNC/tree/63107bd06d9e1f6136ff21aeda8cd62cbf0d433e), revision `63107bd06d9e1f6136ff21aeda8cd62cbf0d433e`. The unmodified [core](third_party/novnc/core) and [vendor](third_party/novnc/vendor) source trees, [AUTHORS](third_party/novnc/AUTHORS), [license overview](third_party/novnc/LICENSE.txt) and license texts were taken from the [v1.7.0 source archive](https://codeload.github.com/novnc/noVNC/tar.gz/refs/tags/v1.7.0). The archive SHA-256 at import was `b1003a11b6e6e8d8f7f5e5586daae7f8ca651d8aee0aa155ff9ac841c48f52c6`.

The core uses [MPL 2.0](third_party/novnc/docs/LICENSE.MPL-2.0), with file-specific notices. Bundled [pako](third_party/novnc/vendor/pako/LICENSE) uses the MIT license. The viewer imports readable source directly, without a build step or external CDN.

Linux packages (including XFCE, Whisker Menu, Arc-Dark, Papirus-Dark and Noto fonts) are obtained through the Kaggle container's configured apt repositories at runtime. Firefox is installed from [Mozilla's official APT repository](https://support.mozilla.org/en-US/kb/install-firefox-linux#w_install-firefox-deb-package-for-debian-based-distributions) (`packages.mozilla.org`) with signing key fingerprint verification (`35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3`). When launched from the desktop or CLI, ComfyUI is cloned at runtime from [Comfy-Org/ComfyUI](https://github.com/Comfy-Org/ComfyUI). No Linux images, binaries, apt packages or ComfyUI code are distributed in this repository.

## Operational references

- [Kaggle Notebook documentation](https://www.kaggle.com/docs/notebooks) covers interactive sessions, scratch space, output versions and Jupyter Server URLs.
- [Kaggle acceptable use policy](https://www.kaggle.com/aup) and [staff guidance](https://www.kaggle.com/product-feedback/766456) describe permitted compute use.
- [Kaggle Docker Python requirements](https://github.com/Kaggle/docker-python/blob/4ebc24efd6890a2c24d63a644c01a18187e15ad7/kaggle_requirements.txt) list Jupyter Server Proxy. Its [route documentation](https://jupyter-server-proxy.readthedocs.io/en/latest/arbitrary-ports-hosts.html) describes the appended path.
- [Ubuntu Xtigervnc manual](https://manpages.ubuntu.com/manpages/noble/man1/Xtigervnc.1.html) documents the server flags. [noVNC's API](https://novnc.com/noVNC/docs/API.html) describes RFB, resizing, clipboard and input.
