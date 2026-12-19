"""End-to-end: headless QtWebEngine loads a stub site through the ``niimblue://`` scheme and drives the
QWebChannel bridge against a pty-backed fake serial printer. Slow (~10 s); needs PyQt6-WebEngine."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("serial")
pty = pytest.importorskip("pty")
pytest.importorskip("PyQt6.QtWebEngineWidgets")

ROOT = Path(__file__).resolve().parent.parent

INDEX = """<!doctype html><html><head><meta charset="utf-8"></head><body><div id="app"></div>
<script type="module">
const EXPECT_PERSISTED = __PERSISTED__;
const PTY = "__PTY__";
try {
  const mod = await import('./mod.js');                       // ES module over the custom scheme
  if (mod.value !== 42) throw new Error('module import');
  const w = new Worker('./worker.js');                         // web worker (pdf.js uses one)
  const wr = await new Promise((res, rej) => { w.onmessage = e => res(e.data); w.onerror = () => rej(new Error('worker')); w.postMessage('ping'); });
  if (wr !== 'pong') throw new Error('worker reply ' + wr);
  const j = await (await fetch('./data.json')).json();        // fetch() over the custom scheme
  if (j.ok !== true) throw new Error('fetch');
  if (!window.isSecureContext) throw new Error('not a secure context');
  const prev = localStorage.getItem('marker');                // origin must be stable across launches
  if (EXPECT_PERSISTED && prev !== 'yes') throw new Error('localStorage not persisted: ' + prev);
  if (!EXPECT_PERSISTED && prev !== null) throw new Error('unexpected marker ' + prev);
  localStorage.setItem('marker', 'yes');

  const bridge = await window.__niimblueBridgeReady;
  const info = JSON.parse(await new Promise(r => bridge.info(r)));
  if (info.app !== 'niimblue-linux') throw new Error('info ' + JSON.stringify(info));

  let n = 0;
  const call = (method, args) => new Promise((resolve, reject) => {
    const id = 'q' + (++n);
    const h = (rid, ok, payload) => {
      if (rid !== id) return;
      bridge.response.disconnect(h);
      (ok ? resolve : reject)(JSON.parse(payload));
    };
    bridge.response.connect(h);
    bridge.call(id, method, JSON.stringify(args));
  });
  let got = '';
  bridge.rx.connect(b64 => { got += atob(b64); });

  try { await call('nope', {}); throw new Error('unknown method accepted'); }
  catch (e) { if (!/Unknown method/.test(e.message || '')) throw new Error('bad error ' + JSON.stringify(e)); }

  const c = await call('serial.connect', { path: PTY });
  if (c.path !== PTY) throw new Error('connect ' + JSON.stringify(c));
  await call('transport.write', { data: btoa('ping') });
  for (let i = 0; i < 100 && !got.includes('pong'); i++) await new Promise(r => setTimeout(r, 50));
  if (!got.includes('pong')) throw new Error('no rx, got=' + got);
  await call('transport.disconnect', {});
  document.getElementById('app').appendChild(document.createElement('div'));
} catch (e) {
  document.body.dataset.smokeFail = String((e && e.message) || e);
}
</script></body></html>"""


def _need_display_flags():
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = (env.get("QTWEBENGINE_CHROMIUM_FLAGS", "") + " --no-sandbox").strip()
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = (env.get("QTWEBENGINE_CHROMIUM_FLAGS", "") + " --disable-gpu").strip()
    return env


@pytest.fixture
def fake_printer():
    master, slave = pty.openpty()
    stop = threading.Event()
    buf = bytearray()

    def run():
        os.set_blocking(master, False)
        while not stop.is_set():
            try:
                data = os.read(master, 4096)
            except BlockingIOError:
                time.sleep(0.01)
                continue
            except OSError:
                return
            buf.extend(data)
            if buf.endswith(b"ping"):
                os.write(master, b"pong")

    th = threading.Thread(target=run, daemon=True)
    th.start()
    yield os.ttyname(slave)
    stop.set()
    th.join(1)
    os.close(master)
    os.close(slave)


def _run_app(www, data, cache, extra_env=None):
    env = _need_display_flags()
    env.update(NIIMBLUE_WWW_DIR=str(www), NIIMBLUE_DATA_DIR=str(data), XDG_CACHE_HOME=str(cache))
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--smoke-test"],
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


def test_stub_site_scheme_modules_storage_and_bridge(tmp_path, fake_printer):
    data, cache = tmp_path / "data", tmp_path / "cache"
    for launch, persisted in enumerate(("false", "true")):  # second launch must see the first one's localStorage
        www = tmp_path / f"www{launch}"
        www.mkdir()
        (www / "index.html").write_text(INDEX.replace("__PERSISTED__", persisted).replace("__PTY__", fake_printer))
        (www / "mod.js").write_text("export const value = 42;")
        (www / "worker.js").write_text("onmessage = (e) => postMessage(e.data === 'ping' ? 'pong' : 'bad');")
        (www / "data.json").write_text('{"ok": true}')
        proc = _run_app(www, data, cache)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0 and "SMOKE OK" in proc.stdout, f"launch {launch}:\n{out[-3000:]}"


def test_missing_bundle_exits_2(tmp_path):
    proc = _run_app(tmp_path / "empty", tmp_path / "d", tmp_path / "c")
    assert proc.returncode == 2
    assert "npm run build:app" in proc.stderr
