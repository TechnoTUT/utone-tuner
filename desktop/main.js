// utone-tuner as a desktop app: start `utone-tuner gui` with uv and show its page in a window.

const {app, BrowserWindow, dialog, shell} = require('electron');
const {spawn, execFile} = require('node:child_process');
const crypto = require('node:crypto');
const net = require('node:net');
const path = require('node:path');

const REPO = process.env.UTONE_TUNER_DIR || path.resolve(__dirname, '..');
const PROFILE = process.env.UTONE_TUNER_PROFILE || 'venue.toml';
const UV = process.env.UTONE_TUNER_UV || 'uv';
const START_TIMEOUT_MS = 120_000; // the first `uv run` may install dependencies
const STOP_TIMEOUT_MS = 60_000; // the server cancels a running tune and restores the mixer before it exits
const OUTPUT_LINES = 40;

const LOADING_PAGE =
  'data:text/html;charset=utf-8,' +
  encodeURIComponent(`<!doctype html><html lang="ja"><head><title>utone-tuner</title>
<style>html{color-scheme:light dark;font-family:system-ui,sans-serif}body{display:grid;place-items:center;height:100vh;margin:0}</style>
</head><body><p>utone-tuner を起動しています…</p></body></html>`);

let server = null; // {child, url, token, output}
let win = null;
let isQuitting = false;

function freePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.once('error', reject);
    s.listen(0, '127.0.0.1', () => {
      const {port} = s.address();
      s.close(() => resolve(port));
    });
  });
}

function exited(child) {
  return child.exitCode !== null || child.signalCode !== null;
}

async function startServer() {
  const port = await freePort();
  const token = crypto.randomBytes(24).toString('hex');
  const args = ['run', 'utone-tuner', '--profile', PROFILE, 'gui', '--no-browser', '--port', String(port)];
  const child = spawn(UV, args, {
    cwd: REPO,
    env: {...process.env, UTONE_TUNER_SHUTDOWN_TOKEN: token},
    windowsHide: true,
  });
  const output = [];
  const keep = chunk => {
    output.push(...chunk.toString().split(/\r?\n/).filter(Boolean));
    output.splice(0, Math.max(0, output.length - OUTPUT_LINES));
  };
  child.stdout.on('data', keep);
  child.stderr.on('data', keep);
  server = {child, url: `http://127.0.0.1:${port}/`, token, output};

  const spawnError = new Promise((_, reject) => child.once('error', reject));
  await Promise.race([waitReady(server), spawnError]);
  return server;
}

async function waitReady(s) {
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (exited(s.child)) {
      throw new Error(`utone-tuner gui が終了しました (終了コード ${s.child.exitCode})`);
    }
    try {
      const r = await fetch(s.url);
      if (r.ok) {
        return;
      }
      if (r.status === 503) {
        throw new Error(await r.text()); // the page is not built
      }
    } catch (e) {
      if (!(e instanceof TypeError)) {
        throw e; // TypeError: not listening yet
      }
    }
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  throw new Error(`utone-tuner gui が ${START_TIMEOUT_MS / 1000} 秒以内に応答しませんでした`);
}

function waitExit(child, ms) {
  if (exited(child)) {
    return Promise.resolve(true);
  }
  return new Promise(resolve => {
    const timer = setTimeout(() => resolve(false), ms);
    child.once('exit', () => {
      clearTimeout(timer);
      resolve(true);
    });
  });
}

function kill(child) {
  if (process.platform === 'win32') {
    execFile('taskkill', ['/pid', String(child.pid), '/T', '/F'], () => {});
  } else {
    child.kill('SIGTERM');
  }
}

/** Ask the server to stop (it puts the mixer back first), and kill it only if it does not. */
async function stopServer() {
  const s = server;
  server = null;
  if (!s || exited(s.child)) {
    return;
  }
  try {
    await fetch(`${s.url}api/shutdown`, {method: 'POST', headers: {'X-Shutdown-Token': s.token}});
  } catch {
    // not answering: fall through to kill
  }
  if (!(await waitExit(s.child, STOP_TIMEOUT_MS))) {
    kill(s.child);
    if (!(await waitExit(s.child, 5_000)) && process.platform !== 'win32') {
      s.child.kill('SIGKILL');
    }
  }
}

function lockNavigation(contents, origin) {
  contents.on('will-navigate', (event, url) => {
    if (new URL(url).origin !== origin) {
      event.preventDefault();
    }
  });
  contents.setWindowOpenHandler(({url}) => {
    if (/^https?:\/\//.test(url)) {
      setImmediate(() => shell.openExternal(url));
    }
    return {action: 'deny'};
  });
}

async function main() {
  win = new BrowserWindow({
    width: 1440,
    height: 960,
    minWidth: 900,
    minHeight: 600,
    title: 'utone-tuner',
    autoHideMenuBar: true,
    webPreferences: {contextIsolation: true, sandbox: true},
  });
  win.on('closed', () => {
    win = null;
  });
  await win.loadURL(LOADING_PAGE);

  let s;
  try {
    s = await startServer();
  } catch (e) {
    const output = server ? server.output.join('\n') : '';
    await stopServer();
    dialog.showErrorBox(
      'utone-tuner を起動できません',
      `${e.message}\n\nリポジトリ: ${REPO}\nプロファイル: ${PROFILE}${output ? `\n\n${output}` : ''}`,
    );
    app.quit();
    return;
  }
  s.child.once('exit', code => {
    if (!isQuitting) {
      dialog.showErrorBox('utone-tuner gui が終了しました', `終了コード ${code}\n\n${s.output.join('\n')}`);
      app.quit();
    }
  });
  if (win) {
    lockNavigation(win.webContents, new URL(s.url).origin);
    await win.loadURL(s.url);
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (win) {
      if (win.isMinimized()) {
        win.restore();
      }
      win.focus();
    }
  });
  app.whenReady().then(main);
  // the server belongs to the window: closing it quits on every platform, macOS included
  app.on('window-all-closed', () => app.quit());
  app.on('before-quit', event => {
    if (isQuitting) {
      return;
    }
    event.preventDefault();
    isQuitting = true;
    stopServer().finally(() => app.quit());
  });
}
