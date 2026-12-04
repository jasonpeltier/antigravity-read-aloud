---
name: read-aloud
description: Configure, mute/unmute, change voices, stop, or replay the Read Aloud Gemini TTS plugin.
---

# Read Aloud Plugin Control

The **Read Aloud** plugin speaks Antigravity replies automatically when a turn finishes using Gemini 3.8 studio voices and your `GEMINI_API_KEY`, and provides a side-pane **Read Aloud** control panel (`sidecars/controls/`) with live **Auto-Read ON/OFF**, **Stop**, **Replay Last**, **Test Voice**, and voice controls.

## Files & Settings

- **Settings file:** `~/.gemini/config/plugins/read-aloud/settings.json`
  - `muted` (`false` / `true`): Quick mute toggle without disabling the whole plugin.
  - `model`: `"gemini-3.8-flash-lite-tts"` (fastest/default) or `"gemini-3.8-flash-tts"` (most expressive).
  - `voice`: `"Kore"` (warm default), `"Puck"` (upbeat), `"Charon"` (calm/deep), `"Zephyr"` (bright/neutral), `"Aoede"`, `"Fenrir"`, `"Leda"`, or `"Orus"`.
  - `style`: Natural-language delivery style cue sent in `speech_metadata`.
  - `max_chars`: Spoken character cap (`900` by default, or `0` for unlimited).

## Quick Actions

- **Open the side-pane control panel:** Check whether `read-aloud/controls` is enabled/running; if so, surface `[Read Aloud](sidecar://read-aloud/controls/)`, or guide the user to enable/open it from the side pane `+` menu or [Read Aloud](customization://read-aloud).
- **Change voice, style, length limit, or mute state:** Edit `~/.gemini/config/plugins/read-aloud/settings.json`.
- **Stop speaking immediately:**
  ```sh
  python ~/.gemini/config/plugins/read-aloud/scripts/read_aloud.py --stop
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
