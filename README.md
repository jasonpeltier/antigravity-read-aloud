# Read Aloud for Google Antigravity

> **Temporary Community Stopgap:** This is a lightweight open-source stopgap plugin that adds automatic text-to-speech and a native side-pane control panel to Antigravity until built-in read-aloud ships in the app.

Read Aloud uses a native Antigravity `Stop` lifecycle hook, a lightweight Sidecar Control Panel, and Python's standard library (**zero `pip install` or `npm` packages required**) to read finished responses out loud with Gemini 3.8 studio voices (`gemini-3.8-flash-tts` by default).

![Read Aloud Sidecar Control Panel](assets/panel-screenshot.png?v=3)

## Features

- **Playback & Timeline:** Toggle **Auto-Read ON/OFF** live, scrub the interactive audio timeline (click/drag/keyboard), click **Play/Pause**, jump with **±5s / ±10s / ±30s** skip buttons (with live hover previews showing the exact target on the timeline), or click **Stop**, **Replay**, and **Test**.
- **Read Text & Sections (Collapsible):** 1-click **Read Clipboard** after copying any snippet, a pasteable custom text box (**Read Text**), and an automatic **Sections from Last Reply** picker (headings/paragraphs + **Full Reply** with estimated duration) — works even when **Auto-Read** is OFF.
- **Voice & Settings (Collapsible):** Choose your Gemini voice, TTS model (`gemini-3.8-flash-tts` default or `gemini-3.8-flash-lite-tts`), maximum spoken length, and delivery style cue.
- **Usage & Account (Collapsible):** Tracks local requests, audio duration, tokens, and estimated USD spend from live Gemini API responses (`2026` & `2027` rates), includes a **Free / Paid** plan toggle, shows a live `429` rate-limit banner with reset countdown + 1-click model switch, and links directly to Google AI Studio Usage and Rate Limits.
- **Zero external dependencies:** Uses built-in Python `urllib`, `http.server`, `wave` (for instant offset seeking), `ctypes` (Win32 clipboard), `winreg`/`winsound` (Windows), `afplay` (macOS), and `paplay`/`aplay`/`ffplay` (Linux).
- **Non-blocking:** The `Stop` hook spawns a detached audio worker and returns immediately (`< 0.3s`), so Antigravity never hangs waiting for speech playback.
- **Speech-friendly markdown cleanup:** Automatically skips fenced code blocks, raw URLs, file paths, and long tables, and trims cleanly at sentence boundaries after `max_chars`.
- **Single active voice:** Starting a new reply or clicking **Stop** / muting immediately cancels prior playback so responses never talk over each other.
- **Native plugin toggle:** Enable or disable it live from Antigravity's **Skills & Customizations** panel with no restart required.

## Control Panel Cards

### Read Text & Sections
Read highlighted text straight from your clipboard (`Ctrl+C` → **Read Clipboard**), paste/edit custom text, or click any heading/paragraph from the last assistant reply:

![Read Text & Sections Card](assets/panel-read-sections.png)

### Voice & Settings
Switch Gemini voices, TTS models, maximum spoken character cap, and natural-language delivery style cues live:

![Voice & Settings Card](assets/panel-voice-settings.png)

### Usage & Account
Monitor daily Free Tier reply limits or Paid Tier estimated spend, inspect the last reply's token/audio breakdown, and jump to Google AI Studio:

![Usage & Account Card](assets/panel-usage-account.png)

## Installation

Clone directly into your global Antigravity plugins folder:

### Windows (PowerShell)
```powershell
git clone https://github.com/jasonpeltier/antigravity-read-aloud.git "$env:USERPROFILE\.gemini\config\plugins\read-aloud"
```

### macOS / Linux
```bash
git clone https://github.com/jasonpeltier/antigravity-read-aloud.git ~/.gemini/config/plugins/read-aloud
```

*(macOS/Linux note: If `python` is not mapped on your system and only `python3` exists, change `"command": "python"` to `"python3"` in `hooks.json` and `sidecars/controls/sidecar.json`. On Linux, ensure `paplay`, `aplay`, or `ffplay` is installed.)*

## Set Your `GEMINI_API_KEY`

1. Create an API key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Save it in your environment:

**Windows (PowerShell):**
```powershell
[Environment]::SetEnvironmentVariable("GEMINI_API_KEY", "YOUR_KEY_HERE", "User")
```
*(No restart needed on Windows: the plugin checks your current environment first and falls back to the Windows User registry.)*

**macOS / Linux (`~/.zshrc` or `~/.bashrc`):**
```bash
export GEMINI_API_KEY="YOUR_KEY_HERE"
```

## Quick Test

```bash
python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --test "Read Aloud is installed and ready."
```

## Using the Control Panel & Settings

- **Side Pane Panel:** Click `+` in Antigravity's right-hand side pane and select **Read Aloud** (or click the sidecar pill in chat once enabled). Turning **Auto-Read Responses** off also silences any audio currently playing.
- **Direct Config File (`settings.json`):** Edit `~/.gemini/config/plugins/read-aloud/settings.json` (or ask Antigravity in chat):

| Option | Default | Description |
|---|---|---|
| `muted` | `false` | Pause automatic voice playback while keeping the plugin enabled |
| `model` | `"gemini-3.8-flash-tts"` | `"gemini-3.8-flash-tts"` (expressive, default) or `"gemini-3.8-flash-lite-tts"` (fastest) |
| `voice` | `"Kore"` | Prebuilt Gemini voice (`Kore`, `Puck`, `Charon`, `Zephyr`, `Aoede`, `Fenrir`, `Leda`, `Orus`) |
| `style` | `"natural, warm, clear, and conversational"` | Style direction passed in `speech_metadata` |
| `max_chars` | `900` | Maximum characters read aloud (`0` for unlimited) |
| `billing_tier` | `"free"` | `"free"` (shows daily reply quota bar) or `"paid"` (shows estimated USD spend) |

## Useful CLI Commands

```bash
python scripts/read_aloud.py --stop
python scripts/read_aloud.py --pause
python scripts/read_aloud.py --seek 15
python scripts/read_aloud.py --replay
python scripts/read_aloud.py --speak-file clip.txt --force
python scripts/read_aloud.py --test "Testing voice output"
```

## Privacy & Security

- Your `GEMINI_API_KEY` is never written into plugin files, API responses, or diagnostic logs.
- Every TTS request sets `"store": false`.
- Local usage telemetry (`usage.json`) is stored strictly on your machine and git-ignored.
- Your clipboard is only read on demand when you explicitly click **Read Clipboard**.
- Diagnostics are written locally only when needed to your OS temp directory (`agy_read_aloud.log`).

## License

MIT
