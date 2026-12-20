// Adapted from Jupyter Remote Desktop Proxy js/index.js (BSD-3-Clause,
// Copyright 2019 University of Dundee) and noVNC vnc_lite.html (BSD-2-Clause,
// Copyright 2019 The noVNC authors). Full notices are in third_party/.
import RFB from "./novnc/core/rfb.js";

const $ = (selector) => document.querySelector(selector);
const screenArea = $("#screen");
const status = (text) => { $("#status").textContent = text; };
const pass = $("#password");
const button = $(".primary");
let client;
let socket;

function clipboard(visible) {
    $("#clip").hidden = !visible;
    $("#clipboard").setAttribute("aria-expanded", String(visible));
    if (visible) $("#text").select();
    else client?.focus();
}

function reset(message) {
    const old = socket;
    socket = null;
    client = null;
    old?.close();
    screenArea.replaceChildren();
    $("nav").hidden = true;
    $("#login").hidden = false;
    $("#text").value = "";
    clipboard(false);
    pass.value = "";
    pass.disabled = button.disabled = false;
    pass.focus();
    status("Disconnected");
    $("#hint").textContent = message;
}

function size() {
    client.scaleViewport = $("#mode").value === "fit";
    client.resizeSession = $("#mode").value === "resize";
    client.focus();
}

function attach(channel, credentials) {
    // noVNC takes ownership of the already authenticated WebSocket.
    const rfb = new RFB(screenArea, channel, { credentials });
    client = rfb;
    rfb.background = "#0c121b";
    rfb.qualityLevel = 8;
    rfb.compressionLevel = 2;
    rfb.addEventListener("connect", () => {
        if (rfb !== client) return;
        status("Connected");
        $("#login").hidden = true;
        $("nav").hidden = false;
        size();
    });
    rfb.addEventListener("disconnect", (event) => {
        if (rfb === client) reset(event.detail.clean ? "" : "Connection lost. Check desktop status and reconnect.");
    });
    rfb.addEventListener("clipboard", (event) => {
        if (rfb === client) $("#text").value = event.detail.text;
    });
}

$("form").onsubmit = (event) => {
    event.preventDefault();
    if (socket || !window.isSecureContext || location.protocol !== "https:") return;
    pass.disabled = button.disabled = true;
    status("Connecting…");
    $("#hint").textContent = "";
    const address = new URL("./connect", window.location.href);
    address.protocol = "wss:";
    const channel = new WebSocket(address);
    socket = channel;
    channel.binaryType = "arraybuffer";
    channel.onopen = () => {
        if (channel !== socket) return;
        channel.send(pass.value);
        pass.value = "";
    };
    channel.onclose = (event) => {
        if (channel !== socket) return;
        const code = event?.code && event.code !== 1000 && event.code !== 1005
            ? ` (code ${event.code})` : "";
        reset(`Cannot reach the desktop${code}. Check the session and WebSocket proxy.`);
    };
    channel.onmessage = (event) => {
        if (channel !== socket) return;
        if (event.data === "denied") return reset("Passphrase rejected. Check your Kaggle secret.");
        if (event.data === "busy") return reset("Too many failed attempts. Wait a minute and retry.");
        try {
            attach(channel, JSON.parse(event.data));
        } catch {
            reset("Viewer initialization failed. Check browser support and try again.");
        }
    };
    setTimeout(() => {
        if (channel === socket && !$("#login").hidden) {
            client?.disconnect();
            reset("Connection timed out. Check the Jupyter proxy and desktop status.");
        }
    }, 25000);
};

$("#clipboard").onclick = () => clipboard($("#clip").hidden);
$("#close").onclick = () => clipboard(false);
$("#send").onclick = () => {
    client.clipboardPasteFrom($("#text").value);
    clipboard(false);
};
$("#mode").onchange = size;
$("#disconnect").onclick = () => client.disconnect();
$("#terminal").onclick = () => {
    client.sendKey(0xffe3, "ControlLeft", true);
    client.sendKey(0xffe9, "AltLeft", true);
    client.sendKey(0x74, "KeyT");
    client.sendKey(0xffe9, "AltLeft", false);
    client.sendKey(0xffe3, "ControlLeft", false);
    client.focus();
};
$("#full").onclick = async () => {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
    client?.focus();
};
document.onfullscreenchange = () => {
    $("#full").textContent = document.fullscreenElement ? "Exit full screen" : "Full screen";
};

if (window.isSecureContext && location.protocol === "https:") {
    reset("");
    status("Ready");
} else {
    $("#hint").textContent = "Open through the session’s HTTPS Jupyter Server URL.";
}
