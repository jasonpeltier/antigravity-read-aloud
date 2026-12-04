#!/usr/bin/env python3
"""Lightweight sidecar web UI server for the Read Aloud Antigravity plugin."""

from __future__ import annotations

import ctypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from urllib.parse import urlparse

SIDECAR_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SIDECAR_DIR.parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import read_aloud  # noqa: E402

ALLOWED_VOICES = [
    ("Kore", "Kore (Warm)"),
    ("Puck", "Puck (Upbeat)"),
    ("Charon", "Charon (Calm / Deep)"),
    ("Zephyr", "Zephyr (Bright / Neutral)"),
    ("Aoede", "Aoede (Breezy)"),
    ("Fenrir", "Fenrir (Excitable)"),
    ("Leda", "Leda (Youthful)"),
    ("Orus", "Orus (Firm)"),
]

ALLOWED_MODELS = [
    ("gemini-3.8-flash-lite-tts", "Gemini 3.8 Flash-Lite TTS (Fastest)"),
    ("gemini-3.8-flash-tts", "Gemini 3.8 Flash TTS (Expressive)"),
]

HTML_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Read Aloud Controls</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #0f1419;
    --card: #171e26;
    --border: rgba(148, 163, 184, 0.22);
    --text: #e2e8f0;
    --muted: #94a3b8;
    --teal: #14b8a6;
    --teal-hover: #0d9488;
    --red: #ef4444;
    --red-hover: #dc2626;
    --amber: #f59e0b;
    --btn-bg: rgba(148, 163, 184, 0.14);
    --btn-hover: rgba(148, 163, 184, 0.24);
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f8fafc;
      --card: #ffffff;
      --border: rgba(15, 23, 42, 0.12);
      --text: #0f172a;
      --muted: #64748b;
      --btn-bg: rgba(15, 23, 42, 0.06);
      --btn-hover: rgba(15, 23, 42, 0.12);
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    padding: 16px;
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    font-size: 13px;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }
  .wrap {
    max-width: 460px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .title-row {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .title {
    font-size: 15px;
    font-weight: 700;
    margin: 0;
  }
  .pills {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 9px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--muted);
  }
  .pill.on { color: var(--teal); border-color: rgba(20, 184, 166, 0.4); }
  .pill.speaking { color: #38bdf8; border-color: rgba(56, 189, 248, 0.5); }
  .pill.warn { color: var(--amber); border-color: rgba(245, 158, 11, 0.45); }
  .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: currentColor;
  }
  .pill.speaking .dot {
    animation: pulse 1s infinite ease-in-out;
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.4; transform: scale(0.75); }
  }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .toggle-label strong {
    display: block;
    font-size: 14px;
  }
  .toggle-label span {
    font-size: 12px;
    color: var(--muted);
  }
  .switch {
    position: relative;
    width: 48px;
    height: 26px;
    flex-shrink: 0;
  }
  .switch input {
    opacity: 0;
    width: 0;
    height: 0;
  }
  .slider {
    position: absolute;
    inset: 0;
    cursor: pointer;
    background: rgba(148, 163, 184, 0.35);
    border-radius: 999px;
    transition: background 0.18s;
  }
  .slider::before {
    content: "";
    position: absolute;
    height: 20px;
    width: 20px;
    left: 3px;
    top: 3px;
    border-radius: 50%;
    background: #ffffff;
    transition: transform 0.18s;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
  }
  .switch input:checked + .slider {
    background: var(--teal);
  }
  .switch input:checked + .slider::before {
    transform: translateX(22px);
  }
  .actions {
    display: grid;
    grid-template-columns: 1fr 1fr 1fr;
    gap: 8px;
  }
  button {
    font: inherit;
    font-weight: 600;
    padding: 8px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--btn-bg);
    color: var(--text);
    cursor: pointer;
    transition: background 0.14s, opacity 0.14s;
  }
  button:hover:not(:disabled) { background: var(--btn-hover); }
  button:disabled { opacity: 0.45; cursor: default; }
  button.stop {
    background: var(--red);
    border-color: var(--red);
    color: #ffffff;
  }
  button.stop:hover:not(:disabled) { background: var(--red-hover); }
  button.primary {
    background: var(--teal);
    border-color: var(--teal);
    color: #042f2e;
  }
  button.primary:hover:not(:disabled) { background: var(--teal-hover); color: #ffffff; }
  .field {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .field-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  label {
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
  }
  select, input[type="text"] {
    width: 100%;
    padding: 7px 9px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--bg);
    color: var(--text);
    font: inherit;
  }
  .style-row {
    display: flex;
    gap: 6px;
  }
  .style-row input { flex: 1; }
  .footer-note {
    font-size: 11px;
    color: var(--muted);
    display: flex;
    justify-content: space-between;
    align-items: center;
    min-height: 16px;
  }
  .toast {
    color: var(--teal);
    font-weight: 600;
  }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div class="title-row">
      <h1 class="title">Read Aloud</h1>
    </div>
    <div class="pills">
      <span id="statusPill" class="pill"><span class="dot"></span><span id="statusText">Loading...</span></span>
      <span id="keyPill" class="pill">Key check...</span>
    </div>
  </div>

  <div class="card">
    <div class="toggle-row">
      <div class="toggle-label">
        <strong>Auto-Read Responses</strong>
        <span>Speak new replies automatically when finished</span>
      </div>
      <label class="switch" title="Toggle Auto-Read">
        <input id="autoReadToggle" type="checkbox">
        <span class="slider"></span>
      </label>
    </div>

    <div class="actions">
      <button id="stopBtn" class="stop" type="button">Stop</button>
      <button id="replayBtn" type="button">Replay Last</button>
      <button id="testBtn" class="primary" type="button">Test Voice</button>
    </div>
  </div>

  <div class="card">
    <div class="field">
      <label for="voiceSelect">Voice</label>
      <select id="voiceSelect">
        __VOICE_OPTIONS__
      </select>
    </div>

    <div class="field">
      <label for="modelSelect">Gemini TTS Model</label>
      <select id="modelSelect">
        __MODEL_OPTIONS__
      </select>
    </div>

    <div class="field">
      <label for="maxCharsSelect">Maximum Spoken Length</label>
      <select id="maxCharsSelect">
        <option value="450">Short (~20 sec, 450 chars)</option>
        <option value="900">Medium (~45 sec, 900 chars)</option>
        <option value="1800">Long (~90 sec, 1800 chars)</option>
        <option value="0">Unlimited (read full cleaned reply)</option>
      </select>
    </div>

    <div class="field">
      <div class="field-row">
        <label for="styleInput">Delivery Style Cue</label>
      </div>
      <div class="style-row">
        <input id="styleInput" type="text" placeholder="natural, warm, clear, and conversational">
        <button id="saveStyleBtn" type="button">Save</button>
      </div>
    </div>
  </div>

  <div class="footer-note">
    <span>Settings sync live with settings.json</span>
    <span id="toast" class="toast"></span>
  </div>
</div>

<script>
  const autoReadToggle = document.getElementById("autoReadToggle");
  const stopBtn = document.getElementById("stopBtn");
  const replayBtn = document.getElementById("replayBtn");
  const testBtn = document.getElementById("testBtn");
  const voiceSelect = document.getElementById("voiceSelect");
  const modelSelect = document.getElementById("modelSelect");
  const maxCharsSelect = document.getElementById("maxCharsSelect");
  const styleInput = document.getElementById("styleInput");
  const saveStyleBtn = document.getElementById("saveStyleBtn");
  const statusPill = document.getElementById("statusPill");
  const statusText = document.getElementById("statusText");
  const keyPill = document.getElementById("keyPill");
  const toastEl = document.getElementById("toast");

  let editingStyle = false;
  let toastTimer = null;

  function apiUrl(endpoint) {
    const base = location.href.split("?")[0].split("#")[0];
    const withSlash = base.endsWith("/") ? base : base + "/";
    return new URL(endpoint, withSlash).toString();
  }

  function showToast(msg) {
    toastEl.textContent = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastEl.textContent = ""; }, 2200);
  }

  function ensureOption(selectEl, value) {
    if (!value) return;
    const exists = Array.from(selectEl.options).some(o => o.value === value);
    if (!exists) {
      const opt = document.createElement("option");
      opt.value = value;
      opt.textContent = value;
      selectEl.appendChild(opt);
    }
    selectEl.value = value;
  }

  function renderStatus(data) {
    const s = data.settings || {};
    const muted = Boolean(s.muted);
    autoReadToggle.checked = !muted;

    voiceSelect.value = s.voice || "Kore";
    modelSelect.value = s.model || "gemini-3.8-flash-lite-tts";
    ensureOption(maxCharsSelect, String(s.max_chars ?? 900));
    if (!editingStyle) {
      styleInput.value = s.style || "";
    }

    statusPill.className = "pill";
    if (data.speaking) {
      statusPill.classList.add("speaking");
      statusText.textContent = "Speaking...";
    } else if (muted) {
      statusText.textContent = "Muted";
    } else {
      statusPill.classList.add("on");
      statusText.textContent = "Auto-Read ON";
    }

    keyPill.className = "pill " + (data.api_key_configured ? "on" : "warn");
    keyPill.textContent = data.api_key_configured ? "API Key Ready" : "Missing GEMINI_API_KEY";

    replayBtn.disabled = !data.has_last_audio;
  }

  async function refreshStatus() {
    try {
      const res = await fetch(apiUrl("api/status"), { cache: "no-store" });
      if (res.ok) {
        renderStatus(await res.json());
      }
    } catch (e) {}
  }

  async function updateSettings(patch, message) {
    const res = await fetch(apiUrl("api/settings"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (res.ok) {
      const data = await res.json();
      renderStatus(data);
      if (message) showToast(message);
    }
  }

  autoReadToggle.addEventListener("change", () => {
    const muted = !autoReadToggle.checked;
    updateSettings({ muted }, muted ? "Muted & stopped" : "Auto-Read enabled");
  });

  voiceSelect.addEventListener("change", () => {
    updateSettings({ voice: voiceSelect.value }, "Voice saved");
  });

  modelSelect.addEventListener("change", () => {
    updateSettings({ model: modelSelect.value }, "Model saved");
  });

  maxCharsSelect.addEventListener("change", () => {
    updateSettings({ max_chars: Number(maxCharsSelect.value) }, "Length updated");
  });

  styleInput.addEventListener("focus", () => { editingStyle = true; });
  styleInput.addEventListener("blur", () => { editingStyle = false; });

  saveStyleBtn.addEventListener("click", () => {
    editingStyle = false;
    updateSettings({ style: styleInput.value.trim() }, "Style saved");
  });

  stopBtn.addEventListener("click", async () => {
    await fetch(apiUrl("api/stop"), { method: "POST" });
    showToast("Playback stopped");
    refreshStatus();
  });

  replayBtn.addEventListener("click", async () => {
    const res = await fetch(apiUrl("api/replay"), { method: "POST" });
    showToast(res.ok ? "Replaying last reply" : "No audio recorded yet");
    setTimeout(refreshStatus, 250);
  });

  testBtn.addEventListener("click", async () => {
    await fetch(apiUrl("api/test"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "Read Aloud is working and sounds ready to go." }),
    });
    showToast("Playing test clip");
    setTimeout(refreshStatus, 400);
  });

  refreshStatus();
  setInterval(refreshStatus, 1500);
</script>
</body>
</html>
"""


def _build_html() -> str:
    voice_opts = "\n        ".join(
        f'<option value="{val}">{label}</option>' for val, label in ALLOWED_VOICES
    )
    model_opts = "\n        ".join(
        f'<option value="{val}">{label}</option>' for val, label in ALLOWED_MODELS
    )
    return (
        HTML_PAGE.replace("__VOICE_OPTIONS__", voice_opts).replace("__MODEL_OPTIONS__", model_opts)
    )


def is_pid_alive(pid: int) -> bool:
    """Check whether pid is alive without spawning a subprocess."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_speaking() -> bool:
    """Return True if an active Read Aloud playback worker is running."""
    if not read_aloud.PID_PATH.exists():
        return False
    try:
        pid_str = read_aloud.PID_PATH.read_text(encoding="utf-8").strip()
        if not pid_str.isdigit():
            return False
        alive = is_pid_alive(int(pid_str))
        if not alive:
            read_aloud.PID_PATH.unlink(missing_ok=True)
        return alive
    except OSError:
        return False


def write_settings_atomic(settings: dict) -> None:
    """Persist settings.json cleanly without partial writes."""
    tmp_path = PLUGIN_ROOT / "settings.json.tmp"
    tmp_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, read_aloud.SETTINGS_PATH)


def spawn_detached(args: list[str]) -> None:
    """Run scripts/read_aloud.py detached so HTTP actions return immediately."""
    cmd = [sys.executable, str(SCRIPTS_DIR / "read_aloud.py"), *args]
    popen_kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.CREATE_NO_WINDOW
        )
    else:
        popen_kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **popen_kwargs)


def build_status_payload() -> dict:
    """Assemble safe status payload without ever returning API secrets."""
    return {
        "settings": read_aloud.load_settings(),
        "speaking": is_speaking(),
        "has_last_audio": read_aloud.WAV_PATH.exists(),
        "api_key_configured": bool(read_aloud.get_api_key()),
    }


class SidecarHandler(BaseHTTPRequestHandler):
    """HTTP handler for the Read Aloud sidecar panel."""

    rendered_html = _build_html().encode("utf-8")

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, status: int, data: dict) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _normalized_route(self) -> str:
        path = urlparse(self.path).path.strip("/")
        return path

    def do_GET(self) -> None:
        route = self._normalized_route()
        if route == "" or route == "index.html":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(self.rendered_html)))
            self.end_headers()
            self.wfile.write(self.rendered_html)
            return

        if route == "api/status" or route.endswith("/api/status"):
            self._send_json(HTTPStatus.OK, build_status_payload())
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        route = self._normalized_route()

        if route == "api/settings" or route.endswith("/api/settings"):
            patch = self._read_json_body()
            current = read_aloud.load_settings()

            if "muted" in patch and isinstance(patch["muted"], bool):
                current["muted"] = patch["muted"]
                if patch["muted"]:
                    read_aloud.stop_previous_playback()

            if "model" in patch and isinstance(patch["model"], str) and patch["model"].strip():
                current["model"] = patch["model"].strip()

            if "voice" in patch and isinstance(patch["voice"], str) and patch["voice"].strip():
                current["voice"] = patch["voice"].strip()

            if "style" in patch and isinstance(patch["style"], str):
                cleaned_style = patch["style"].strip()
                if cleaned_style:
                    current["style"] = cleaned_style

            if "max_chars" in patch:
                try:
                    val = int(patch["max_chars"])
                    if val >= 0:
                        current["max_chars"] = val
                except (TypeError, ValueError):
                    pass

            write_settings_atomic(current)
            self._send_json(HTTPStatus.OK, build_status_payload())
            return

        if route == "api/stop" or route.endswith("/api/stop"):
            read_aloud.stop_previous_playback()
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if route == "api/replay" or route.endswith("/api/replay"):
            if not read_aloud.WAV_PATH.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "No previous audio clip"})
                return
            spawn_detached(["--replay"])
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if route == "api/test" or route.endswith("/api/test"):
            body = self._read_json_body()
            text = str(body.get("text") or "Testing your Read Aloud voice settings.")
            spawn_detached(["--test", text[:400]])
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})


def main() -> int:
    port = int(os.environ.get("ANTIGRAVITY_SIDECAR_WEB_PORT", "0"))
    server = ThreadingHTTPServer(("127.0.0.1", port), SidecarHandler)

    def _shutdown(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _shutdown)
        except (ValueError, OSError):
            pass

    actual_port = server.server_address[1]
    print(f"Read Aloud sidecar listening on http://127.0.0.1:{actual_port}", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
