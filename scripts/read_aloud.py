#!/usr/bin/env python3
"""Read Antigravity assistant responses out loud using Gemini 3.8 TTS."""

from __future__ import annotations

import argparse
import base64
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

if sys.platform == "win32":
    import winreg
    import winsound

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = PLUGIN_ROOT / "settings.json"
TEMP_DIR = Path(tempfile.gettempdir())
WAV_PATH = TEMP_DIR / "agy_read_aloud_last.wav"
PID_PATH = TEMP_DIR / "agy_read_aloud.pid"
STATE_PATH = TEMP_DIR / "agy_read_aloud_state.json"
LOG_PATH = TEMP_DIR / "agy_read_aloud.log"

INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"

DEFAULT_SETTINGS = {
    "muted": False,
    "model": "gemini-3.8-flash-lite-tts",
    "voice": "Kore",
    "style": "natural, warm, clear, and conversational",
    "max_chars": 900,
}


def log_error(message: str) -> None:
    """Append a timestamped diagnostic line without exposing secrets."""
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {message}\n")
    except OSError:
        pass


def load_settings() -> dict:
    """Load plugin settings merged onto safe defaults."""
    settings = dict(DEFAULT_SETTINGS)
    try:
        if SETTINGS_PATH.exists():
            loaded = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                settings.update(loaded)
    except Exception as exc:
        log_error(f"Failed loading settings.json: {type(exc).__name__}: {exc}")
    return settings


def get_api_key() -> str | None:
    """Read GEMINI_API_KEY from environment or Windows HKCU\\Environment."""
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    if sys.platform == "win32":
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                val, _ = winreg.QueryValueEx(key, "GEMINI_API_KEY")
                cleaned = str(val).strip()
                return cleaned or None
        except OSError:
            return None
    return None


def _lookup_full_content(transcript_path: Path, target_step: object) -> str | None:
    """Resolve truncated content from sibling transcript_full.jsonl if available."""
    full_path = transcript_path.with_name("transcript_full.jsonl")
    if not full_path.exists():
        return None
    try:
        with full_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if entry.get("step_index") == target_step:
                    content = entry.get("content")
                    if isinstance(content, str) and content.strip():
                        return content
    except OSError as exc:
        log_error(f"Failed reading transcript_full.jsonl: {exc}")
    return None


def extract_last_assistant_reply(transcript_path_str: str) -> tuple[str | None, str | None]:
    """Return (step_index, content) for the final assistant message of the latest turn."""
    if not transcript_path_str:
        return None, None
    transcript_path = Path(transcript_path_str)
    if not transcript_path.exists():
        return None, None

    entries: list[dict] = []
    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        log_error(f"Failed reading transcript: {exc}")
        return None, None

    if not entries:
        return None, None

    last_user_idx = -1
    for idx, entry in enumerate(entries):
        if entry.get("type") == "USER_INPUT":
            last_user_idx = idx

    candidates = entries[last_user_idx + 1 :] if last_user_idx >= 0 else entries

    # Prefer PLANNER_RESPONSE first; fallback to any MODEL response with text.
    chosen: dict | None = None
    for entry in reversed(candidates):
        if entry.get("source") == "MODEL" and entry.get("type") == "PLANNER_RESPONSE":
            content = entry.get("content")
            if isinstance(content, str) and content.strip():
                chosen = entry
                break

    if chosen is None:
        for entry in reversed(candidates):
            if entry.get("source") == "MODEL":
                content = entry.get("content")
                if isinstance(content, str) and content.strip():
                    chosen = entry
                    break

    if chosen is None:
        return None, None

    step_index = chosen.get("step_index")
    content = chosen.get("content", "")
    truncated = chosen.get("truncated_fields") or []
    if isinstance(truncated, list) and "content" in truncated:
        full_content = _lookup_full_content(transcript_path, step_index)
        if full_content:
            content = full_content

    step_key = str(step_index) if step_index is not None else None
    return step_key, content


def clean_for_speech(text: str, max_chars: int = 900) -> str:
    """Convert rich markdown replies into natural spoken prose."""
    if not text:
        return ""

    # Replace fenced code blocks with a brief spoken cue.
    cleaned = re.sub(
        r"```[\s\S]*?```",
        " I've put a code snippet in the chat. ",
        text,
    )

    # Convert markdown links [label](url) -> label (unless label looks like a bare path/url).
    def _replace_link(match: re.Match[str]) -> str:
        label = match.group(1).strip()
        if re.match(r"^[A-Za-z]:[\\/]|^https?://|^~/", label):
            return ""
        return label

    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", _replace_link, cleaned)

    # Strip bare URLs and custom schemes.
    cleaned = re.sub(r"\b(?:https?|file|customization|conversation)://\S+", "", cleaned)
    # Strip Windows and POSIX file paths inside backticks or inline text.
    cleaned = re.sub(r"`[A-Za-z]:\\[^`\n]+`", "that file", cleaned)
    cleaned = re.sub(r"`~?/[^\s`\n]+`", "that file", cleaned)
    cleaned = re.sub(r"\b[A-Za-z]:\\[^\s,;]+", "", cleaned)

    # Process line by line to drop markdown table rows and heading/blockquote prefixes.
    kept_lines: list[str] = []
    skipped_table = False
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped:
            kept_lines.append("")
            continue
        if stripped.count("|") >= 2:
            if not skipped_table:
                kept_lines.append("There is a table in the chat for reference.")
                skipped_table = True
            continue
        skipped_table = False
        if re.match(r"^[-*_]{3,}$", stripped):
            continue
        stripped = re.sub(r"^#{1,6}\s+", "", stripped)
        stripped = re.sub(r"^>\s*(\[![A-Z]+\]\s*)?", "", stripped)
        stripped = re.sub(r"^[-*+]\s+", "", stripped)
        stripped = re.sub(r"^\d+\.\s+", "", stripped)
        kept_lines.append(stripped)

    cleaned = " ".join(kept_lines)
    # Strip inline markdown emphasis and code ticks.
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"(\*\*|__|\*|_)", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if max_chars > 0 and len(cleaned) > max_chars:
        slice_text = cleaned[:max_chars]
        sentence_end = max(slice_text.rfind(". "), slice_text.rfind("! "), slice_text.rfind("? "))
        if sentence_end > max_chars // 3:
            cleaned = slice_text[: sentence_end + 1].strip()
        else:
            word_end = slice_text.rfind(" ")
            cleaned = (slice_text[:word_end] if word_end > 0 else slice_text).strip()
            if not cleaned.endswith((".", "!", "?")):
                cleaned += "."
        cleaned += " Check the chat for the rest."

    return cleaned


def synthesize_wav(text: str, settings: dict, api_key: str) -> Path:
    """Call Gemini 3.8 TTS Interactions API and write a 24 kHz WAV file."""
    payload = {
        "model": settings.get("model", DEFAULT_SETTINGS["model"]),
        "input": [
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": text,
                        "annotations": [
                            {
                                "type": "speech_metadata",
                                "style": settings.get("style", DEFAULT_SETTINGS["style"]),
                            }
                        ],
                    }
                ],
            }
        ],
        "response_format": {"type": "audio"},
        "generation_config": {
            "speech_config": [{"voice": settings.get("voice", DEFAULT_SETTINGS["voice"])}]
        },
        "store": False,
    }

    req = urllib.request.Request(
        INTERACTIONS_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
            "Api-Revision": API_REVISION,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Gemini TTS HTTP {exc.code}: {detail}") from exc

    for step in data.get("steps", []):
        if step.get("type") != "model_output":
            continue
        for item in step.get("content", []):
            if item.get("type") == "audio" and item.get("data"):
                raw_wav = base64.b64decode(item["data"])
                WAV_PATH.write_bytes(raw_wav)
                return WAV_PATH

    raise RuntimeError("Gemini TTS response did not include audio output.")


def stop_previous_playback() -> None:
    """Terminate any running playback worker and purge active sound."""
    if sys.platform == "win32":
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass

    if PID_PATH.exists():
        try:
            old_pid_str = PID_PATH.read_text(encoding="utf-8").strip()
            if old_pid_str.isdigit():
                old_pid = int(old_pid_str)
                if old_pid != os.getpid():
                    if sys.platform == "win32":
                        subprocess.run(
                            ["taskkill", "/PID", str(old_pid), "/F"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            check=False,
                        )
                    else:
                        try:
                            os.kill(old_pid, signal.SIGTERM)
                        except (ProcessLookupError, PermissionError, OSError):
                            pass
        except Exception:
            pass
        try:
            PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass


def _play_audio_file(wav_path: Path) -> None:
    """Play WAV synchronously using the host OS native audio backend."""
    if sys.platform == "win32":
        winsound.PlaySound(str(wav_path), winsound.SND_FILENAME)
        return

    if sys.platform == "darwin":
        subprocess.run(["afplay", str(wav_path)], check=False)
        return

    # Linux audio fallbacks
    for cmd in (
        ["paplay", str(wav_path)],
        ["aplay", str(wav_path)],
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(wav_path)],
    ):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, check=False)
            return

    log_error("No supported Linux audio player found (install pulseaudio-utils, alsa-utils, or ffmpeg).")


def play_wav(wav_path: Path) -> None:
    """Replace any active speech worker and play wav_path synchronously."""
    stop_previous_playback()
    try:
        PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
        _play_audio_file(wav_path)
    finally:
        try:
            if PID_PATH.exists() and PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass


def already_spoke(conversation_id: str | None, step_index: str | None) -> bool:
    """Prevent duplicate playback of the same conversation step."""
    if not conversation_id or not step_index or not STATE_PATH.exists():
        return False
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return state.get("conversationId") == conversation_id and state.get("step_index") == step_index
    except Exception:
        return False


def record_spoke(conversation_id: str | None, step_index: str | None) -> None:
    """Persist the last spoken conversation/step marker."""
    if not conversation_id or not step_index:
        return
    try:
        STATE_PATH.write_text(
            json.dumps({"conversationId": conversation_id, "step_index": step_index}),
            encoding="utf-8",
        )
    except OSError:
        pass


def handle_hook() -> int:
    """Handle Antigravity Stop lifecycle hook fast without blocking the UI."""
    try:
        raw_stdin = sys.stdin.read()
        payload = json.loads(raw_stdin) if raw_stdin.strip() else {}
    except Exception as exc:
        log_error(f"Invalid Stop hook stdin: {exc}")
        print(json.dumps({"decision": "stop"}))
        return 0

    try:
        settings = load_settings()
        if settings.get("muted"):
            print(json.dumps({"decision": "stop"}))
            return 0

        if payload.get("terminationReason") != "NO_TOOL_CALL":
            print(json.dumps({"decision": "stop"}))
            return 0

        transcript_path = payload.get("transcriptPath", "")
        step_index, raw_reply = extract_last_assistant_reply(transcript_path)
        conv_id = payload.get("conversationId")

        if not raw_reply or already_spoke(conv_id, step_index):
            print(json.dumps({"decision": "stop"}))
            return 0

        max_chars = int(settings.get("max_chars", DEFAULT_SETTINGS["max_chars"]))
        spoken = clean_for_speech(raw_reply, max_chars=max_chars)
        if not spoken:
            print(json.dumps({"decision": "stop"}))
            return 0

        record_spoke(conv_id, step_index)

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix="agy_tts_",
            suffix=".txt",
            delete=False,
        ) as tf:
            tf.write(spoken)
            tmp_txt = Path(tf.name)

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

        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--speak-file", str(tmp_txt)],
            **popen_kwargs,
        )
    except Exception as exc:
        log_error(f"Hook failure: {type(exc).__name__}: {exc}")

    print(json.dumps({"decision": "stop"}))
    return 0


def speak_text(text: str) -> int:
    """Synthesize text with Gemini TTS and play it."""
    settings = load_settings()
    if settings.get("muted"):
        return 0
    api_key = get_api_key()
    if not api_key:
        log_error("GEMINI_API_KEY not found in environment (or Windows HKCU\\Environment).")
        return 1
    wav_path = synthesize_wav(text, settings, api_key)
    play_wav(wav_path)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Antigravity Read Aloud helper")
    parser.add_argument("--speak-file", help="Path to UTF-8 text file to speak and delete")
    parser.add_argument("--test", help="Speak a test phrase synchronously")
    parser.add_argument("--replay", action="store_true", help="Replay last synthesized audio")
    parser.add_argument("--stop", action="store_true", help="Stop any active audio playback")
    args = parser.parse_args()

    if args.stop:
        stop_previous_playback()
        return 0

    if args.replay:
        if WAV_PATH.exists():
            play_wav(WAV_PATH)
            return 0
        print("No previous Read Aloud audio file found.", file=sys.stderr)
        return 1

    if args.test is not None:
        cleaned = clean_for_speech(args.test, max_chars=0)
        return speak_text(cleaned or args.test)

    if args.speak_file:
        txt_path = Path(args.speak_file)
        try:
            text = txt_path.read_text(encoding="utf-8") if txt_path.exists() else ""
        finally:
            try:
                txt_path.unlink(missing_ok=True)
            except OSError:
                pass
        if not text.strip():
            return 0
        try:
            return speak_text(text)
        except Exception as exc:
            log_error(f"Worker failure: {type(exc).__name__}: {exc}")
            return 1

    return handle_hook()


if __name__ == "__main__":
    sys.exit(main())
