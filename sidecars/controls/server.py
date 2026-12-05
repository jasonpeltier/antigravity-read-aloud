#!/usr/bin/env python3
"""Lightweight sidecar web UI server for the Read Aloud Antigravity plugin."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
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
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
  }
  .timeline-block {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding-top: 2px;
  }
  .time-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: 11px;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    height: 18px;
    line-height: 18px;
  }
  .timeline-track {
    position: relative;
    width: 100%;
    height: 28px;
    display: flex;
    align-items: center;
    cursor: pointer;
    touch-action: none;
    user-select: none;
    outline: none;
  }
  .timeline-track.disabled {
    opacity: 0.45;
    cursor: default;
  }
  .timeline-track:focus-visible .timeline-rail {
    box-shadow: 0 0 0 2px rgba(20, 184, 166, 0.45);
  }
  .timeline-rail {
    position: relative;
    width: 100%;
    height: 8px;
    border-radius: 999px;
    background: rgba(148, 163, 184, 0.24);
    overflow: hidden;
  }
  .timeline-fill {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    width: 0%;
    background: var(--teal);
    border-radius: 999px;
  }
  .timeline-preview-range {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 0%;
    width: 0%;
    display: none;
    pointer-events: none;
    border-radius: 999px;
  }
  .timeline-preview-range.visible { display: block; }
  .timeline-preview-range.rewind {
    background: rgba(245, 158, 11, 0.45);
    border: 1px solid rgba(245, 158, 11, 0.9);
  }
  .timeline-preview-range.forward {
    background: rgba(56, 189, 248, 0.42);
    border: 1px solid rgba(56, 189, 248, 0.9);
  }
  .timeline-preview-pin {
    position: absolute;
    top: 50%;
    width: 4px;
    height: 18px;
    border-radius: 999px;
    transform: translate(-50%, -50%);
    display: none;
    pointer-events: none;
    z-index: 2;
  }
  .timeline-preview-pin.visible { display: block; }
  .timeline-preview-pin.rewind {
    background: var(--amber);
    box-shadow: 0 0 8px rgba(245, 158, 11, 0.75);
  }
  .timeline-preview-pin.forward {
    background: #38bdf8;
    box-shadow: 0 0 8px rgba(56, 189, 248, 0.75);
  }
  .timeline-preview-pin.scrub {
    background: var(--teal);
    box-shadow: 0 0 8px rgba(20, 184, 166, 0.75);
  }
  .timeline-tooltip {
    position: absolute;
    bottom: 22px;
    transform: translateX(-50%);
    padding: 2px 7px;
    border-radius: 6px;
    font-size: 10px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--text);
    box-shadow: 0 4px 10px rgba(0, 0, 0, 0.28);
    display: none;
    pointer-events: none;
    z-index: 4;
  }
  .timeline-tooltip.visible { display: block; }
  .timeline-tooltip.rewind { border-color: rgba(245, 158, 11, 0.7); color: var(--amber); }
  .timeline-tooltip.forward { border-color: rgba(56, 189, 248, 0.7); color: #38bdf8; }
  .timeline-tooltip.scrub { border-color: rgba(20, 184, 166, 0.7); color: var(--teal); }
  .timeline-thumb {
    position: absolute;
    top: 50%;
    left: 0%;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: #ffffff;
    border: 2px solid var(--teal);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);
    transform: translate(-50%, -50%);
    pointer-events: none;
    z-index: 3;
    transition: transform 0.1s ease;
  }
  .timeline-track:not(.disabled):hover .timeline-thumb,
  .timeline-track.scrubbing .timeline-thumb {
    transform: translate(-50%, -50%) scale(1.18);
  }
  .skip-row {
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 5px;
  }
  .skip-btn {
    padding: 5px 4px;
    font-size: 11px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    border-radius: 7px;
  }
  .skip-btn.rewind:hover:not(:disabled),
  .skip-btn.rewind:focus-visible:not(:disabled) {
    border-color: rgba(245, 158, 11, 0.7);
    color: var(--amber);
    outline: none;
  }
  .skip-btn.forward:hover:not(:disabled),
  .skip-btn.forward:focus-visible:not(:disabled) {
    border-color: rgba(56, 189, 248, 0.7);
    color: #38bdf8;
    outline: none;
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

    <div class="timeline-block">
      <div class="time-row">
        <span id="currentTime">0:00</span>
        <span id="durationTime">0:00</span>
      </div>
      <div id="timelineTrack" class="timeline-track disabled" role="slider" tabindex="0" aria-label="Audio playback timeline" aria-valuemin="0" aria-valuemax="0" aria-valuenow="0">
        <div class="timeline-rail">
          <div id="timelineFill" class="timeline-fill"></div>
          <div id="timelinePreviewRange" class="timeline-preview-range"></div>
        </div>
        <div id="timelinePreviewPin" class="timeline-preview-pin"></div>
        <div id="timelineTooltip" class="timeline-tooltip"></div>
        <div id="timelineThumb" class="timeline-thumb"></div>
      </div>
      <div class="skip-row">
        <button class="skip-btn rewind" type="button" data-delta="-30" title="Rewind 30 seconds">-30s</button>
        <button class="skip-btn rewind" type="button" data-delta="-10" title="Rewind 10 seconds">-10s</button>
        <button class="skip-btn rewind" type="button" data-delta="-5" title="Rewind 5 seconds">-5s</button>
        <button class="skip-btn forward" type="button" data-delta="5" title="Forward 5 seconds">+5s</button>
        <button class="skip-btn forward" type="button" data-delta="10" title="Forward 10 seconds">+10s</button>
        <button class="skip-btn forward" type="button" data-delta="30" title="Forward 30 seconds">+30s</button>
      </div>
    </div>

    <div class="actions">
      <button id="playPauseBtn" type="button">Play</button>
      <button id="stopBtn" class="stop" type="button">Stop</button>
      <button id="replayBtn" type="button">Replay</button>
      <button id="testBtn" class="primary" type="button">Test</button>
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
  const playPauseBtn = document.getElementById("playPauseBtn");
  const stopBtn = document.getElementById("stopBtn");
  const replayBtn = document.getElementById("replayBtn");
  const testBtn = document.getElementById("testBtn");
  const timelineTrack = document.getElementById("timelineTrack");
  const timelineFill = document.getElementById("timelineFill");
  const timelineThumb = document.getElementById("timelineThumb");
  const timelinePreviewRange = document.getElementById("timelinePreviewRange");
  const timelinePreviewPin = document.getElementById("timelinePreviewPin");
  const timelineTooltip = document.getElementById("timelineTooltip");
  const currentTimeEl = document.getElementById("currentTime");
  const durationTimeEl = document.getElementById("durationTime");
  const skipButtons = Array.from(document.querySelectorAll(".skip-btn"));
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
  let hasLastAudio = false;
  let isScrubbing = false;
  let scrubPos = 0;
  let hoverTrackPos = null;
  let hoverDeltaSec = null;
  let seekLockUntil = 0;

  let playbackState = {
    status: "idle",
    basePos: 0,
    syncedAt: performance.now(),
    duration: 0,
    audioMtime: null,
  };

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function formatTime(sec) {
    const safe = Math.max(0, Math.floor(sec || 0));
    const mins = Math.floor(safe / 60);
    const secs = safe % 60;
    return mins + ":" + String(secs).padStart(2, "0");
  }

  function formatDelta(delta) {
    const rounded = Math.round(delta);
    return (rounded > 0 ? "+" : "") + rounded + "s";
  }

  function getDisplayPosition() {
    const dur = playbackState.duration || 0;
    if (dur <= 0) return 0;
    if (isScrubbing) return clamp(scrubPos, 0, dur);
    if (playbackState.status === "playing") {
      const elapsed = Math.max(0, (performance.now() - playbackState.syncedAt) / 1000);
      return clamp(playbackState.basePos + elapsed, 0, dur);
    }
    return clamp(playbackState.basePos, 0, dur);
  }

  function syncPlaybackFromPayload(data) {
    hasLastAudio = Boolean(data.has_last_audio);
    const pb = data.playback || {};
    const dur = Number(pb.duration_sec || 0);
    const pos = clamp(Number(pb.position_sec || 0), 0, dur || 0);
    const status = pb.status || (data.speaking ? "playing" : "idle");

    if (!isScrubbing && performance.now() >= seekLockUntil) {
      playbackState = {
        status,
        basePos: pos,
        syncedAt: performance.now(),
        duration: dur,
        audioMtime: pb.audio_mtime ?? null,
      };
    }

    const noAudio = !hasLastAudio || dur <= 0;
    timelineTrack.classList.toggle("disabled", noAudio);
    timelineTrack.setAttribute("aria-valuemax", String(Math.round(dur)));
    playPauseBtn.disabled = noAudio;
    replayBtn.disabled = !hasLastAudio;
    skipButtons.forEach((btn) => { btn.disabled = noAudio; });

    playPauseBtn.textContent = status === "playing" ? "Pause" : "Play";
    renderTimeline();
  }

  function renderTimeline() {
    const dur = playbackState.duration || 0;
    const pos = getDisplayPosition();
    const pct = dur > 0 ? clamp((pos / dur) * 100, 0, 100) : 0;

    currentTimeEl.textContent = formatTime(pos);
    durationTimeEl.textContent = formatTime(dur);
    timelineFill.style.width = pct + "%";
    timelineThumb.style.left = pct + "%";
    timelineTrack.setAttribute("aria-valuenow", String(Math.round(pos)));

    timelinePreviewRange.className = "timeline-preview-range";
    timelinePreviewPin.className = "timeline-preview-pin";
    timelineTooltip.className = "timeline-tooltip";

    if (dur <= 0 || !hasLastAudio) return;

    if (hoverDeltaSec !== null && !isScrubbing) {
      const target = clamp(pos + hoverDeltaSec, 0, dur);
      const targetPct = clamp((target / dur) * 100, 0, 100);
      const dirClass = hoverDeltaSec < 0 ? "rewind" : "forward";
      const minPct = Math.min(pct, targetPct);
      const spanPct = Math.abs(targetPct - pct);
      const deltaLabel = formatDelta(hoverDeltaSec);
      const targetLabel = formatTime(target);

      timelinePreviewRange.style.left = minPct + "%";
      timelinePreviewRange.style.width = spanPct + "%";
      timelinePreviewRange.classList.add("visible", dirClass);

      timelinePreviewPin.style.left = targetPct + "%";
      timelinePreviewPin.classList.add("visible", dirClass);

      timelineTooltip.style.left = clamp(targetPct, 19, 81) + "%";
      timelineTooltip.textContent = deltaLabel + " \u00b7 " + targetLabel;
      timelineTooltip.classList.add("visible", dirClass);
      return;
    }

    const trackTarget = isScrubbing ? scrubPos : hoverTrackPos;
    if (trackTarget !== null) {
      const target = clamp(trackTarget, 0, dur);
      const targetPct = clamp((target / dur) * 100, 0, 100);
      const targetLabel = formatTime(target);

      timelinePreviewPin.style.left = targetPct + "%";
      timelinePreviewPin.classList.add("visible", "scrub");

      timelineTooltip.style.left = clamp(targetPct, 19, 81) + "%";
      timelineTooltip.textContent = targetLabel;
      timelineTooltip.classList.add("visible", "scrub");
    }
  }

  function clientXToSec(clientX) {
    const rect = timelineTrack.getBoundingClientRect();
    if (!rect.width || playbackState.duration <= 0) return 0;
    const ratio = clamp((clientX - rect.left) / rect.width, 0, 1);
    return ratio * playbackState.duration;
  }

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

    syncPlaybackFromPayload(data);

    statusPill.className = "pill";
    if (data.speaking) {
      statusPill.classList.add("speaking");
      statusText.textContent = "Speaking...";
    } else if (playbackState.status === "paused") {
      statusText.textContent = "Paused";
    } else if (muted) {
      statusText.textContent = "Muted";
    } else {
      statusPill.classList.add("on");
      statusText.textContent = "Auto-Read ON";
    }

    keyPill.className = "pill " + (data.api_key_configured ? "on" : "warn");
    keyPill.textContent = data.api_key_configured ? "API Key Ready" : "Missing GEMINI_API_KEY";
  }

  async function refreshStatus() {
    try {
      const res = await fetch(apiUrl("api/status"), { cache: "no-store" });
      if (res.ok) {
        renderStatus(await res.json());
      }
    } catch (e) {}
  }

  async function postAction(endpoint, bodyObj) {
    const opts = { method: "POST" };
    if (bodyObj !== undefined) {
      opts.headers = { "Content-Type": "application/json" };
      opts.body = JSON.stringify(bodyObj);
    }
    const res = await fetch(apiUrl(endpoint), opts);
    if (res.ok) {
      const data = await res.json();
      renderStatus(data);
      return data;
    }
    return null;
  }

  async function seekTo(targetSec) {
    if (!hasLastAudio || playbackState.duration <= 0) return;
    const clamped = clamp(targetSec, 0, playbackState.duration);
    seekLockUntil = performance.now() + 600;
    playbackState.basePos = clamped;
    playbackState.syncedAt = performance.now();
    renderTimeline();
    await postAction("api/seek", { position_sec: clamped });
  }

  async function updateSettings(patch, message) {
    const data = await postAction("api/settings", patch);
    if (data && message) showToast(message);
  }

  timelineTrack.addEventListener("pointerdown", (e) => {
    if (!hasLastAudio || playbackState.duration <= 0) return;
    isScrubbing = true;
    timelineTrack.classList.add("scrubbing");
    timelineTrack.setPointerCapture(e.pointerId);
    scrubPos = clientXToSec(e.clientX);
    renderTimeline();
  });

  timelineTrack.addEventListener("pointermove", (e) => {
    if (!hasLastAudio || playbackState.duration <= 0) return;
    const pos = clientXToSec(e.clientX);
    if (isScrubbing) {
      scrubPos = pos;
    } else {
      hoverTrackPos = pos;
    }
    renderTimeline();
  });

  function finishScrub(e) {
    if (!isScrubbing) return;
    isScrubbing = false;
    timelineTrack.classList.remove("scrubbing");
    if (timelineTrack.hasPointerCapture(e.pointerId)) {
      timelineTrack.releasePointerCapture(e.pointerId);
    }
    const target = clientXToSec(e.clientX);
    seekTo(target);
  }

  timelineTrack.addEventListener("pointerup", finishScrub);
  timelineTrack.addEventListener("pointercancel", finishScrub);
  timelineTrack.addEventListener("pointerleave", () => {
    hoverTrackPos = null;
    if (!isScrubbing) renderTimeline();
  });

  timelineTrack.addEventListener("keydown", (e) => {
    if (!hasLastAudio || playbackState.duration <= 0) return;
    const step = e.shiftKey ? 10 : 5;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      seekTo(getDisplayPosition() - step);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      seekTo(getDisplayPosition() + step);
    } else if (e.key === "Home") {
      e.preventDefault();
      seekTo(0);
    } else if (e.key === "End") {
      e.preventDefault();
      seekTo(playbackState.duration);
    }
  });

  skipButtons.forEach((btn) => {
    const delta = Number(btn.dataset.delta || "0");
    btn.addEventListener("mouseenter", () => {
      hoverDeltaSec = delta;
      renderTimeline();
    });
    btn.addEventListener("focus", () => {
      hoverDeltaSec = delta;
      renderTimeline();
    });
    btn.addEventListener("mouseleave", () => {
      if (hoverDeltaSec === delta) hoverDeltaSec = null;
      renderTimeline();
    });
    btn.addEventListener("blur", () => {
      if (hoverDeltaSec === delta) hoverDeltaSec = null;
      renderTimeline();
    });
    btn.addEventListener("click", () => {
      if (!hasLastAudio || playbackState.duration <= 0) return;
      const target = clamp(getDisplayPosition() + delta, 0, playbackState.duration);
      seekTo(target);
    });
  });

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

  playPauseBtn.addEventListener("click", async () => {
    if (playbackState.status === "playing") {
      await postAction("api/pause");
      showToast("Paused");
    } else {
      await postAction("api/play");
      showToast("Playing");
    }
  });

  stopBtn.addEventListener("click", async () => {
    await postAction("api/stop");
    showToast("Playback stopped");
  });

  replayBtn.addEventListener("click", async () => {
    const data = await postAction("api/replay");
    showToast(data ? "Replaying last reply" : "No audio recorded yet");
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
  setInterval(renderTimeline, 100);
  setInterval(refreshStatus, 1000);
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
    """Delegate process liveness check to read_aloud."""
    return read_aloud.is_pid_alive(pid)


def is_speaking() -> bool:
    """Return True if an active Read Aloud playback worker is running."""
    return read_aloud.get_playback_state().get("status") == "playing"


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


def _start_detached_playback(offset_sec: float, duration_sec: float, audio_mtime: float | None) -> None:
    """Stop any active speaker, record optimistic playing state, and spawn detached worker."""
    read_aloud.stop_previous_playback(reset_state=False)
    clamped = round(max(0.0, min(float(offset_sec), float(duration_sec))), 3)
    read_aloud.write_playback_state(
        {
            "status": "playing",
            "pid": None,
            "offset_sec": clamped,
            "started_at": time.time(),
            "duration_sec": round(float(duration_sec), 3),
            "audio_mtime": audio_mtime,
        }
    )
    spawn_detached(["--seek", f"{clamped:.3f}"])


def build_status_payload() -> dict:
    """Assemble safe status payload without ever returning API secrets."""
    playback = read_aloud.get_playback_state()
    return {
        "settings": read_aloud.load_settings(),
        "speaking": playback.get("status") == "playing",
        "playback": playback,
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
                    read_aloud.stop_previous_playback(reset_state=True)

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
            read_aloud.stop_previous_playback(reset_state=True)
            self._send_json(HTTPStatus.OK, build_status_payload())
            return

        if route == "api/pause" or route.endswith("/api/pause"):
            read_aloud.pause_playback()
            self._send_json(HTTPStatus.OK, build_status_payload())
            return

        if route == "api/play" or route.endswith("/api/play"):
            if not read_aloud.WAV_PATH.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "No previous audio clip"})
                return
            state = read_aloud.get_playback_state()
            dur = float(state.get("duration_sec") or 0.0)
            pos = float(state.get("position_sec") or 0.0)
            start_sec = pos if (state.get("status") == "paused" and pos < dur - 0.1) else 0.0
            _start_detached_playback(start_sec, dur, state.get("audio_mtime"))
            self._send_json(HTTPStatus.OK, build_status_payload())
            return

        if route == "api/replay" or route.endswith("/api/replay"):
            if not read_aloud.WAV_PATH.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "No previous audio clip"})
                return
            state = read_aloud.get_playback_state()
            _start_detached_playback(0.0, float(state.get("duration_sec") or 0.0), state.get("audio_mtime"))
            self._send_json(HTTPStatus.OK, build_status_payload())
            return

        if route == "api/seek" or route.endswith("/api/seek"):
            if not read_aloud.WAV_PATH.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "No previous audio clip"})
                return
            body = self._read_json_body()
            state = read_aloud.get_playback_state()
            dur = float(state.get("duration_sec") or 0.0)
            if dur <= 0:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Audio duration unavailable"})
                return

            pos_val = body.get("position_sec")
            delta_val = body.get("delta_sec")
            if isinstance(pos_val, (int, float)) and not isinstance(pos_val, bool):
                target = max(0.0, min(dur, float(pos_val)))
            elif isinstance(delta_val, (int, float)) and not isinstance(delta_val, bool):
                target = max(0.0, min(dur, float(state.get("position_sec") or 0.0) + float(delta_val)))
            else:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing position_sec or delta_sec"})
                return

            if target >= dur - 0.08:
                read_aloud.stop_previous_playback(reset_state=False)
                read_aloud.write_playback_state(
                    {
                        "status": "ended",
                        "pid": None,
                        "offset_sec": round(dur, 3),
                        "started_at": None,
                        "duration_sec": round(dur, 3),
                        "audio_mtime": state.get("audio_mtime"),
                    }
                )
                self._send_json(HTTPStatus.OK, build_status_payload())
                return

            autoplay = body.get("autoplay")
            if isinstance(autoplay, bool):
                should_play = autoplay
            else:
                should_play = state.get("status") != "paused"

            if should_play:
                _start_detached_playback(target, dur, state.get("audio_mtime"))
            else:
                read_aloud.write_playback_state(
                    {
                        "status": "paused",
                        "pid": None,
                        "offset_sec": round(target, 3),
                        "started_at": None,
                        "duration_sec": round(dur, 3),
                        "audio_mtime": state.get("audio_mtime"),
                    }
                )
            self._send_json(HTTPStatus.OK, build_status_payload())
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
