"use strict";

const { app, BrowserWindow, Menu, dialog } = require("electron");
const { spawn } = require("node:child_process");
const { join } = require("node:path");

let server;

function launchServer() {
  const runtime = app.isPackaged ? join(process.resourcesPath, "stockdesk-runtime") : __dirname;
  const python = process.env.STOCKDESK_PYTHON || (process.platform === "win32" ? "python" : "python3");
  server = spawn(python, ["-u", "app.py", "--desktop"], {
    cwd: runtime,
    env: { ...process.env, STOCKDESK_DATABASE: JSON.stringify(join(app.getPath("userData"), "stockdesk.sqlite3")),
      STOCKDESK_INSTANCE_PATH: join(app.getPath("userData"), "instance") },
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });
  server.stderr.pipe(process.stderr);
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error("等待 Flask 启动超时。")), 30000);
    let pending = "";
    function fail(error) {
      clearTimeout(timeout);
      reject(error);
    }
    server.once("error", fail);
    server.once("exit", (code) => fail(new Error(`Flask 已退出（${code}）。`)));
    server.stdout.on("data", (chunk) => {
      pending += chunk.toString();
      const ready = pending.match(/^STOCKDESK_READY (\d+)\r?$/m);
      if (ready) {
        clearTimeout(timeout);
        resolve(`http://127.0.0.1:${ready[1]}`);
      } else if (pending.length > 8192) {
        pending = pending.slice(-4096);
      }
    });
  });
}

app.whenReady().then(async () => {
  Menu.setApplicationMenu(null);
  try {
    const origin = await launchServer();
    const window = new BrowserWindow({
      width: 1350, height: 900, minWidth: 370, minHeight: 520,
      webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
    });
    window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    window.webContents.on("will-navigate", (event, url) => {
      if (new URL(url).origin !== origin) event.preventDefault();
    });
    await window.loadURL(origin);
  } catch (error) {
    dialog.showErrorBox("股吧观察无法启动", error.message + "\n请检查 Python 路径和 requirements.txt 依赖。");
    app.quit();
  }
});
app.on("window-all-closed", () => app.quit());
app.on("before-quit", () => server?.kill());
