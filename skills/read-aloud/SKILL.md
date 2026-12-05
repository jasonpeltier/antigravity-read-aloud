---
name: read-aloud
description: Configure, mute/unmute, change voices, read clipboard or sections, check usage, pause, seek, stop, or replay the Read Aloud Gemini TTS plugin.
---

# Read Aloud Plugin Control

The **Read Aloud** plugin speaks Antigravity replies automatically when a turn finishes using Gemini 3.8 studio voices and your `GEMINI_API_KEY`, and provides a side-pane **Read Aloud** control panel (`sidecars/controls/`) with live **Auto-Read ON/OFF**, an interactive audio timeline scrubber, **Play/Pause**, **±5s / ±10s / ±30s** skip buttons with hover previews, **Stop**, **Replay**, **Test**, plus collapsible **Read Text & Sections** (1-click **Read Clipboard**, paste box, and **Last-Reply Section Picker**), **Voice & Settings**, and **Usage & Account** cards.

## Files & Settings

- **Settings file:** `~/.gemini/config/plugins/read-aloud/settings.json`
  - `muted` (`false` / `true`): Quick mute toggle without disabling the whole plugin (manual reads and section clicks still work via `--force`).
  - `model`: `"gemini-3.8-flash-tts"` (expressive/default) or `"gemini-3.8-flash-lite-tts"` (fastest).
  - `voice`: `"Kore"` (warm default), `"Puck"` (upbeat), `"Charon"` (calm/deep), `"Zephyr"` (bright/neutral), `"Aoede"`, `"Fenrir"`, `"Leda"`, or `"Orus"`.
  - `style`: Natural-language delivery style cue sent in `speech_metadata`.
  - `max_chars`: Spoken character cap (`900` by default, or `0` for unlimited).
  - `billing_tier`: `"free"` (shows daily quota bar) or `"paid"` (shows estimated USD spend).

## Quick Actions

- **Open the side-pane control panel:** Check whether `read-aloud/controls` is enabled/running; if so, surface `[Read Aloud](sidecar://read-aloud/controls/)`, or guide the user to enable/open it from the side pane `+` menu or [Read Aloud](customization://read-aloud).
- **Read a specific text selection or reply section:** Open [Read Aloud](sidecar://read-aloud/controls/), expand **Read Text & Sections**, and either copy text (`Ctrl+C`) + click **Read Clipboard**, paste into the custom text box, or click any heading/section under **Sections from Last Reply**.
- **Speak a text file even while Auto-Read is muted:**
  ```sh
  python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --speak-file path/to/text.txt --force
  ```
- **Change voice, style, length limit, billing tier, or mute state:** Edit `~/.gemini/config/plugins/read-aloud/settings.json`.
- **Stop speaking immediately:**
  ```sh
  python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --stop
  ```
- **Pause playback (saving current position):**
  ```sh
  python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --pause
  ```
- **Seek to an offset in seconds (e.g., 15s):**
  ```sh
  python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --seek 15
  ```
- **Replay the last reply:**
  ```sh
  python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --replay
  ```
- **Test a voice setting:**
  ```sh
  python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --test "Hello, your new voice is ready."
  ```
- **Disable or enable the entire plugin:** Open [Read Aloud](customization://read-aloud) in Antigravity Customizations.
