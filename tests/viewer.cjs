// Optional headless test. All page and WebSocket requests are intercepted in memory.
const { chromium } = require("playwright");
const { strict: assert } = require("node:assert");
const { randomBytes } = require("node:crypto");
const path = require("node:path");
const fs = require("node:fs");

const base = "https://viewer.invalid/k/session/example/proxy/proxy/12345/";
const passphrase = randomBytes(24).toString("base64url");
const failures = [];
let inputs = 0;
let clipboard = "";
let accepted = false;

function simulate(channel) {
    assert.equal(channel.url(), base.replace("https:", "wss:") + "connect");
    let step = 0;
    channel.onMessage((message) => {
        if (process.env.DEBUG_VIEWER) console.log("Message", step, message.length);
        if (step === 0) {
            if (message !== passphrase) {
                channel.send("denied");
                return;
            }
            accepted = true;
            channel.send(JSON.stringify({ password: randomBytes(6).toString("base64url") }));
            channel.send(Buffer.from("RFB 003.008\n"));
        } else if (step === 1) {
            assert.equal(message.toString(), "RFB 003.008\n");
            channel.send(Buffer.from([1, 2]));
        } else if (step === 2) {
            assert.equal(message[0], 2);
            channel.send(randomBytes(16));
        } else if (step === 3) {
            assert.equal(message.length, 16);
            channel.send(Buffer.alloc(4));
        } else if (step === 4) {
            // ServerInit for a single 24-bit true-colour display named XFCE.
            channel.send(Buffer.from("032002582018000100ff00ff00ff1008000000000000000458464345", "hex"));
            // One raw 1x1 coloured rectangle at (0,0).
            channel.send(Buffer.from("0000000100000000000100010000000033445500", "hex"));
        } else if (message[0] === 4) {
            inputs++;
        } else if (message[0] === 6) {
            clipboard = message.subarray(8).toString();
        }
        step++;
    });
}

(async () => {
    const browser = await chromium.launch({
        headless: true,
        executablePath: process.env.CHROME_PATH || undefined,
    });
    try {
        const page = await browser.newPage({ viewport: { width: 1280, height: 760 } });
        if (process.env.DEBUG_VIEWER) {
            page.on("console", msg => console.log(msg.text()));
            await page.addInitScript(() => window.addEventListener("load", () =>
                new MutationObserver(() => console.log(document.querySelector("#status").textContent,
                    document.querySelector("#hint").textContent))
                    .observe(document.body, { subtree: true, childList: true })));
        }
        page.setDefaultTimeout(8000);
        page.on("pageerror", e => { failures.push(e.message); console.error(e.message); });
        await page.route("**/*", async route => {
            const url = route.request().url();
            if (!url.startsWith(base)) return route.abort();
            const file = url.slice(base.length) || "index.html";
            const relative = file.startsWith("novnc/") ? "third_party/" + file : "web/" + file;
            const local = path.resolve(__dirname, "..", relative);
            if (!fs.existsSync(local)) return route.abort();
            await route.fulfill({ path: local, headers: {
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self' wss://viewer.invalid; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; form-action 'none'",
            } });
        });
        await page.routeWebSocket("**/*", simulate);
        // Playwright wraps WebSocket methods on a deeper prototype than native
        // Chromium. Expose the same standard surface to noVNC's feature check.
        await page.addInitScript(() => {
            const Wrapped = window.WebSocket;
            window.WebSocket = class extends Wrapped {
                constructor(...args) {
                    const socket = super(...args);
                    const shape = {};
                    for (const key of ["send", "close", "binaryType", "onerror", "onmessage",
                                      "onopen", "onclose", "protocol", "readyState"]) {
                        if (typeof socket[key] === "function") shape[key] = socket[key].bind(socket);
                        else Object.defineProperty(shape, key, {
                            get: () => socket[key], set: value => { socket[key] = value; }, enumerable: true,
                        });
                    }
                    return shape;
                }
            };
        });
        await page.goto(base);
        await page.waitForFunction(() => document.querySelector("#status").textContent === "Ready");
        await page.fill("#password", passphrase + "wrong");
        await page.click(".primary");
        await page.waitForFunction(() => document.querySelector("#hint").textContent.includes("rejected"));
        assert.equal(accepted, false);
        await page.fill("#password", passphrase);
        await page.click(".primary");
        await page.waitForFunction(() => document.querySelector("#status").textContent === "Connected");
        await page.waitForFunction(() => {
            const context = document.querySelector("canvas").getContext("2d");
            return context.getImageData(0, 0, 1, 1).data.join(",") === "51,68,85,255";
        });
        assert.equal(await page.inputValue("#password"), "");
        await page.click("#terminal");
        await page.click("#clipboard");
        await page.fill("#text", "from browser");
        await page.click("#send");
        await page.selectOption("#mode", "native");
        await page.selectOption("#mode", "fit");
        await page.click("#disconnect");
        await page.waitForSelector("#login");
        assert.ok(inputs >= 6);
        assert.equal(clipboard, "from browser");
        assert.deepEqual(failures, []);
        console.log("PASS  Nested URL, login rejection, VNC handshake, framebuffer, terminal, clipboard, sizing and disconnect");
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
