# Read Aloud for Google Antigravity

> **Temporary Community Stopgap:** This is a lightweight open-source stopgap plugin that adds automatic text-to-speech to Antigravity replies until native read-aloud ships built into the app.

Read Aloud uses a native Antigravity `Stop` lifecycle hook and Python's standard library (**zero `pip install` packages required**) to read finished responses out loud with Gemini 3.8 studio voices (`gemini-3.8-flash-lite-tts` by default).

## Features

- **Zero external dependencies:** Uses built-in Python `urllib`, `winreg`/`winsound` (Windows), `afplay` (macOS), and `paplay`/`aplay`/`ffplay` (Linux).
- **Non-blocking:** The hook spawns a detached audio worker and returns immediately (`< 0.3s`), so Antigravity never hangs waiting for speech playback.
- **Speech-friendly markdown cleanup:** Automatically skips fenced code blocks, raw URLs, file paths, and long tables, and trims cleanly at sentence boundaries after `max_chars`.
- **Single active voice:** Starting a new reply automatically stops any previous playback so responses never talk over each other.
- **Native plugin toggle:** Enable or disable it live from Antigravity's **Skills & Customizations** panel with no restart required.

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

*(macOS/Linux note: If `python` is not mapped on your system and only `python3` exists, update `"command"` in `hooks.json` from `python ./scripts/read_aloud.py` to `python3 ./scripts/read_aloud.py`. On Linux, ensure `paplay`, `aplay`, or `ffplay` is installed.)*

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

## Configuration (`settings.json`)

Edit `~/.gemini/config/plugins/read-aloud/settings.json` (or ask Antigravity in chat):

| Option | Default | Description |
|---|---|---|
| `muted` | `false` | Pause voice playback while keeping the plugin enabled |
| `model` | `"gemini-3.8-flash-lite-tts"` | `"gemini-3.8-flash-lite-tts"` (fast) or `"gemini-3.8-flash-tts"` (expressive) |
| `voice` | `"Kore"` | Prebuilt Gemini voice (`Kore`, `Puck`, `Charon`, `Zephyr`, `Aoede`, `Fenrir`, `Leda`, `Orus`) |
| `style` | `"natural, warm, clear, and conversational"` | Style direction passed in `speech_metadata` |
| `max_chars` | `900` | Maximum characters read aloud (`0` for unlimited) |

## Useful CLI Commands

```bash
python scripts/read_aloud.py --stop
python scripts/read_aloud.py --replay
python scripts/read_aloud.py --test "Testing voice output"
```

## Privacy & Security

- Your `GEMINI_API_KEY` is never written into plugin files or diagnostic logs.
- Every TTS request sets `"store": false`.
- Diagnostics are written locally only when needed to your OS temp directory (`agy_read_aloud.log`).

## License

MIT
