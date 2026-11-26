// Starts the Python backend (dev: python backend/app.py; packaged: the PyInstaller exe), waits for it, opens a window.
const { app, BrowserWindow, shell, dialog } = require("electron");
const { spawn } = require("child_process");
const path = require("path");
const http = require("http");
const net = require("net");

let proc = null, win = null;
const isWin = process.platform === "win32";

// Spotify only accepts a registered redirect URI, so prefer the fixed port 5000 and fall back to a random one.
function freePort() {
  const tryPort = p => new Promise(res => { const s = net.createServer(); s.once("error", () => res(null)); s.listen(p, "127.0.0.1", () => s.close(() => res(p))); });
  return tryPort(5000).then(p => p || tryRandom());
}
function tryRandom() {
  return new Promise((res, rej) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); }); s.on("error", rej); });
}
function waitFor(port, tries = 120) {
  return new Promise((res, rej) => {
    const t = () => http.get({ host: "127.0.0.1", port, path: "/api/health", timeout: 1000 }, r => { r.resume(); res(); })
      .on("error", () => (--tries > 0 ? setTimeout(t, 500) : rej(new Error("The backend did not start."))));
    t();
  });
}
function startBackend(port) {
  const data = app.getPath("userData");
  const env = { ...process.env, PORT: String(port), MASHUP_DATA: path.join(data, "data"), SPOTIFY_REDIRECT_URI: `http://127.0.0.1:${port}/auth/spotify/callback` };
  let cmd, args, cwd;
  if (app.isPackaged) {
    const res = process.resourcesPath;
    cmd = path.join(res, "backend", isWin ? "mashup-backend.exe" : "mashup-backend"); args = []; cwd = path.join(res, "backend");
    env.MASHUP_FFMPEG_DIR = path.join(res, "ffmpeg");
  } else {
    cmd = process.env.PYTHON || (isWin ? "python" : "python3"); args = [path.join(__dirname, "..", "backend", "app.py")]; cwd = path.join(__dirname, "..");
  }
  proc = spawn(cmd, args, { env, cwd, stdio: ["ignore", "pipe", "pipe"] });
  proc.stdout.on("data", d => process.stdout.write(d)); proc.stderr.on("data", d => process.stderr.write(d));
  proc.on("exit", code => { if (!app.isQuitting && code) dialog.showErrorBox("MashupAI", `The backend stopped (code ${code}).`); });
}
async function main() {
  const port = await freePort();
  startBackend(port);
  try { await waitFor(port); } catch (e) { dialog.showErrorBox("MashupAI", e.message + "\nIs Python (with flask, numpy, scipy) installed?"); app.quit(); return; }
  win = new BrowserWindow({ width: 1440, height: 900, minWidth: 1000, minHeight: 640, backgroundColor: "#12141a", title: "MashupAI", autoHideMenuBar: true,
    webPreferences: { contextIsolation: true, nodeIntegration: false } });
  win.loadURL(`http://127.0.0.1:${port}/`);
  win.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: "deny" }; });   // Spotify login opens in the real browser
  win.webContents.session.setPermissionRequestHandler((wc, perm, cb) => cb(["midi", "midiSysex", "media"].includes(perm)));
}
app.whenReady().then(main);
app.on("before-quit", () => { app.isQuitting = true; if (proc) proc.kill(); });
app.on("window-all-closed", () => app.quit());
