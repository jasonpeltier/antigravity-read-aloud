#!/usr/bin/env python3
"""Read Antigravity assistant responses out loud using Gemini 3.8 TTS."""

from __future__ import annotations

import argparse
import base64
import ctypes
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
import time
import urllib.error
import urllib.request
import wave

if sys.platform == "win32":
    import winreg
    import winsound

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = PLUGIN_ROOT / "settings.json"
USAGE_PATH = PLUGIN_ROOT / "usage.json"
TEMP_DIR = Path(tempfile.gettempdir())
WAV_PATH = TEMP_DIR / "agy_read_aloud_last.wav"
SEEK_WAV_PATH = TEMP_DIR / "agy_read_aloud_seek.wav"
PID_PATH = TEMP_DIR / "agy_read_aloud.pid"
STATE_PATH = TEMP_DIR / "agy_read_aloud_state.json"
PLAYBACK_PATH = TEMP_DIR / "agy_read_aloud_playback.json"
LAST_REPLY_PATH = TEMP_DIR / "agy_read_aloud_last_reply.json"
LOG_PATH = TEMP_DIR / "agy_read_aloud.log"
MAX_MANUAL_CHARS = 12000

INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"

DEFAULT_SETTINGS = {
    "muted": False,
    "model": "gemini-3.8-flash-tts",
    "voice": "Kore",
    "style": "natural, warm, clear, and conversational",
    "max_chars": 900,
    "billing_tier": "free",
}

TTS_PRICING_PER_1M = {
    2026: {
        "gemini-3.8-flash-tts": {"input": 0.50, "output": 9.00},
        "gemini-3.8-flash-lite-tts": {"input": 0.50, "output": 6.00},
    },
    2027: {
        "gemini-3.8-flash-tts": {"input": 1.00, "output": 18.00},
        "gemini-3.8-flash-lite-tts": {"input": 1.00, "output": 12.00},
    },
}

FREE_TIER_RPD_DEFAULTS = {
    "gemini-3.8-flash-tts": 10,
    "gemini-3.8-flash-lite-tts": 10,
}

KNOWN_TTS_MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")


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

    # Prefer PLANNER_RESPONSE across latest turn first, then entire transcript;
    # never mistake intermediate GENERIC tool-output logs for an assistant reply.
    chosen: dict | None = None
    for pool in (candidates, entries):
        for entry in reversed(pool):
            if entry.get("source") == "MODEL" and entry.get("type") == "PLANNER_RESPONSE":
                content = entry.get("content")
                if isinstance(content, str) and content.strip():
                    chosen = entry
                    break
        if chosen is not None:
            break

    if chosen is None:
        for pool in (candidates, entries):
            for entry in reversed(pool):
                if entry.get("source") == "MODEL" and entry.get("type") != "GENERIC":
                    content = entry.get("content")
                    if isinstance(content, str) and content.strip():
                        chosen = entry
                        break
            if chosen is not None:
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


def _empty_usage_bucket() -> dict:
    return {
        "requests": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "audio_sec": 0.0,
        "cost_usd": 0.0,
    }


def _merge_usage_bucket(dst: dict, src: dict) -> None:
    dst["requests"] += int(src.get("requests") or 0)
    dst["input_tokens"] += int(src.get("input_tokens") or 0)
    dst["output_tokens"] += int(src.get("output_tokens") or 0)
    dst["audio_sec"] = round(float(dst["audio_sec"]) + float(src.get("audio_sec") or 0.0), 3)
    dst["cost_usd"] = round(float(dst["cost_usd"]) + float(src.get("cost_usd") or 0.0), 6)


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    as_of: datetime | None = None,
) -> float:
    """Estimate USD cost for TTS input/output tokens using 2026 vs 2027 published rates."""
    year = 2027 if (as_of or datetime.now()).year >= 2027 else 2026
    rates_for_year = TTS_PRICING_PER_1M[year]
    rates = rates_for_year.get(model, rates_for_year["gemini-3.8-flash-tts"])
    cost = (max(0, int(input_tokens)) / 1_000_000.0) * rates["input"] + (
        max(0, int(output_tokens)) / 1_000_000.0
    ) * rates["output"]
    return round(cost, 6)


def extract_usage_from_response(data: dict, duration_sec: float) -> dict:
    """Extract input/output token counts from Interactions API response or estimate output."""
    usage = data.get("usage")
    if not isinstance(usage, dict):
        interaction = data.get("interaction")
        usage = interaction.get("usage") if isinstance(interaction, dict) else {}
    if not isinstance(usage, dict):
        usage = {}

    def _pick_tokens(direct_keys: tuple[str, ...], modality_key: str) -> int:
        for key in direct_keys:
            val = usage.get(key)
            if isinstance(val, (int, float)) and val > 0:
                return int(val)
        by_mod = usage.get(modality_key)
        if isinstance(by_mod, list):
            total = sum(
                int(item.get("tokens") or 0)
                for item in by_mod
                if isinstance(item, dict) and isinstance(item.get("tokens"), (int, float))
            )
            if total > 0:
                return total
        return 0

    input_tokens = _pick_tokens(
        ("total_input_tokens", "input_tokens", "prompt_token_count"),
        "input_tokens_by_modality",
    )
    output_tokens = _pick_tokens(
        ("total_output_tokens", "output_tokens", "candidates_token_count"),
        "output_tokens_by_modality",
    )

    usage_source = "api"
    if output_tokens <= 0 and duration_sec > 0:
        output_tokens = int(round(duration_sec * 25.0))
        usage_source = "estimated"

    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "usage_source": usage_source,
    }


def _load_usage_store() -> dict:
    """Load local usage ledger from USAGE_PATH with safe defaults."""
    base = {"days": {}, "rate_limits": {}, "last_request": None}
    if not USAGE_PATH.exists():
        return base
    try:
        raw = json.loads(USAGE_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            days = raw.get("days")
            rate_limits = raw.get("rate_limits")
            last_request = raw.get("last_request")
            return {
                "days": days if isinstance(days, dict) else {},
                "rate_limits": rate_limits if isinstance(rate_limits, dict) else {},
                "last_request": last_request if isinstance(last_request, dict) else None,
            }
    except Exception:
        pass
    return base


def _save_usage_store(store: dict) -> None:
    """Persist usage ledger atomically without partial writes."""
    try:
        tmp_path = USAGE_PATH.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, USAGE_PATH)
    except OSError:
        pass


def record_usage(
    model: str,
    input_tokens: int,
    output_tokens: int,
    audio_sec: float,
    usage_source: str = "api",
) -> None:
    """Record a successful TTS synthesis call and clear any active 429 block on that model."""
    now = datetime.now()
    day_key = now.strftime("%Y-%m-%d")
    cost_usd = estimate_cost_usd(model, input_tokens, output_tokens, as_of=now)

    store = _load_usage_store()
    day_models = store["days"].setdefault(day_key, {})
    bucket = day_models.get(model)
    if not isinstance(bucket, dict):
        bucket = _empty_usage_bucket()
        day_models[model] = bucket
    else:
        for k, v in _empty_usage_bucket().items():
            bucket.setdefault(k, v)

    _merge_usage_bucket(
        bucket,
        {
            "requests": 1,
            "input_tokens": int(input_tokens),
            "output_tokens": int(output_tokens),
            "audio_sec": round(float(audio_sec), 3),
            "cost_usd": cost_usd,
        },
    )

    store["rate_limits"].pop(model, None)
    store["last_request"] = {
        "model": model,
        "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens),
        "audio_sec": round(float(audio_sec), 3),
        "cost_usd": cost_usd,
        "usage_source": usage_source,
        "timestamp": time.time(),
    }
    _save_usage_store(store)


def parse_rate_limit_detail(detail: str) -> dict:
    """Parse limit text, daily request cap, tier, and retry duration from a Gemini 429 error."""
    limit_match = re.search(r"\(limit:\s*([^)]+)\)", detail or "")
    limit_text = limit_match.group(1).strip() if limit_match else ""

    rpd_match = re.search(r"(\d+)\s+requests?\s+per\s+day", detail or "", re.IGNORECASE)
    daily_limit = int(rpd_match.group(1)) if rpd_match else None

    lowered = (detail or "").lower()
    if "free tier" in lowered:
        tier = "Free Tier"
    elif "tier " in lowered:
        tier = "Paid Tier"
    else:
        tier = None

    retry_seconds: float | None = None
    retry_match = re.search(
        r"retry in\s*(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?",
        detail or "",
        re.IGNORECASE,
    )
    if retry_match and any(retry_match.groups()):
        hours = int(retry_match.group(1) or 0)
        mins = int(retry_match.group(2) or 0)
        secs = float(retry_match.group(3) or 0.0)
        total = hours * 3600 + mins * 60 + secs
        if total > 0:
            retry_seconds = total

    return {
        "limit_text": limit_text,
        "daily_limit": daily_limit,
        "tier": tier,
        "retry_seconds": retry_seconds,
    }


def record_rate_limit(model: str, detail: str) -> None:
    """Persist an active 429 rate-limit record for model with parsed reset time."""
    parsed = parse_rate_limit_detail(detail)
    now = time.time()
    retry_seconds = parsed.get("retry_seconds")
    store = _load_usage_store()
    store["rate_limits"][model] = {
        "limit_text": parsed.get("limit_text") or "Rate limit exceeded",
        "daily_limit": parsed.get("daily_limit"),
        "tier": parsed.get("tier"),
        "retry_at": (now + retry_seconds) if retry_seconds is not None else None,
        "recorded_at": now,
    }
    _save_usage_store(store)


def get_usage_summary() -> dict:
    """Aggregate today, month, and all-time TTS usage plus active 429 rate-limit countdowns."""
    now_dt = datetime.now()
    today_key = now_dt.strftime("%Y-%m-%d")
    month_prefix = now_dt.strftime("%Y-%m-")
    now_ts = time.time()

    store = _load_usage_store()
    days = store.get("days", {})

    today_total = _empty_usage_bucket()
    month_total = _empty_usage_bucket()
    all_time_total = _empty_usage_bucket()

    by_model_today = {m: _empty_usage_bucket() for m in KNOWN_TTS_MODELS}
    by_model_month = {m: _empty_usage_bucket() for m in KNOWN_TTS_MODELS}

    for day_key, models_map in days.items():
        if not isinstance(models_map, dict):
            continue
        is_today = day_key == today_key
        is_month = isinstance(day_key, str) and day_key.startswith(month_prefix)
        for model_name, bucket in models_map.items():
            if not isinstance(bucket, dict):
                continue
            _merge_usage_bucket(all_time_total, bucket)
            if is_month:
                _merge_usage_bucket(month_total, bucket)
                target_month = by_model_month.setdefault(model_name, _empty_usage_bucket())
                _merge_usage_bucket(target_month, bucket)
            if is_today:
                _merge_usage_bucket(today_total, bucket)
                target_today = by_model_today.setdefault(model_name, _empty_usage_bucket())
                _merge_usage_bucket(target_today, bucket)

    active_rate_limits: dict[str, dict] = {}
    for model_name, info in (store.get("rate_limits") or {}).items():
        if not isinstance(info, dict):
            continue
        retry_at = info.get("retry_at")
        recorded_at = float(info.get("recorded_at") or 0.0)
        if isinstance(retry_at, (int, float)):
            if retry_at <= now_ts:
                continue
            entry = dict(info)
            entry["retry_in_sec"] = max(0, int(round(retry_at - now_ts)))
            active_rate_limits[model_name] = entry
        elif now_ts - recorded_at <= 900:
            entry = dict(info)
            entry["retry_in_sec"] = None
            active_rate_limits[model_name] = entry

    return {
        "today": today_total,
        "month": month_total,
        "all_time": all_time_total,
        "by_model_today": by_model_today,
        "by_model_month": by_model_month,
        "last_request": store.get("last_request"),
        "rate_limits": active_rate_limits,
        "free_tier_rpd_defaults": dict(FREE_TIER_RPD_DEFAULTS),
        "pricing_year": 2027 if now_dt.year >= 2027 else 2026,
    }


def reset_usage() -> dict:
    """Clear local usage history and active rate-limit notices."""
    _save_usage_store({"days": {}, "rate_limits": {}, "last_request": None})
    return get_usage_summary()


def synthesize_wav(text: str, settings: dict, api_key: str) -> Path:
    """Call Gemini 3.8 TTS Interactions API and write a 24 kHz WAV file."""
    model = settings.get("model", DEFAULT_SETTINGS["model"])
    payload = {
        "model": model,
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
        if exc.code == 429:
            try:
                record_rate_limit(model, detail)
            except Exception:
                pass
        raise RuntimeError(f"Gemini TTS HTTP {exc.code}: {detail}") from exc

    for step in data.get("steps", []):
        if step.get("type") != "model_output":
            continue
        for item in step.get("content", []):
            if item.get("type") == "audio" and item.get("data"):
                raw_wav = base64.b64decode(item["data"])
                WAV_PATH.write_bytes(raw_wav)
                try:
                    audio_sec = round(get_wav_duration(WAV_PATH), 3)
                    extracted = extract_usage_from_response(data, audio_sec)
                    record_usage(
                        model,
                        extracted["input_tokens"],
                        extracted["output_tokens"],
                        audio_sec,
                        usage_source=extracted["usage_source"],
                    )
                except Exception:
                    pass
                return WAV_PATH

    raise RuntimeError("Gemini TTS response did not include audio output.")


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


def get_wav_duration(wav_path: Path) -> float:
    """Return WAV duration in seconds, or 0.0 when missing or unreadable."""
    if not wav_path.exists():
        return 0.0
    try:
        with wave.open(str(wav_path), "rb") as wf:
            framerate = wf.getframerate()
            if framerate <= 0:
                return 0.0
            return wf.getnframes() / float(framerate)
    except (wave.Error, OSError, EOFError):
        return 0.0


def slice_wav_from_offset(src_path: Path, dst_path: Path, offset_sec: float) -> tuple[Path, float]:
    """Write a WAV slice starting at offset_sec and return (path_to_play, total_duration)."""
    try:
        with wave.open(str(src_path), "rb") as src:
            nframes = src.getnframes()
            framerate = src.getframerate()
            if nframes == 0 or framerate == 0:
                return src_path, 0.0
            duration = nframes / float(framerate)
            clamped = max(0.0, min(float(offset_sec), duration))
            if clamped <= 0.02:
                return src_path, duration
            start_frame = min(nframes, int(round(clamped * framerate)))
            src.setpos(start_frame)
            frames = src.readframes(nframes - start_frame)
            params = src.getparams()
    except (wave.Error, OSError, EOFError):
        return src_path, 0.0

    tmp_path = dst_path.with_suffix(".wav.tmp")
    with wave.open(str(tmp_path), "wb") as dst:
        dst.setnchannels(params.nchannels)
        dst.setsampwidth(params.sampwidth)
        dst.setframerate(params.framerate)
        dst.writeframes(frames)
    os.replace(tmp_path, dst_path)
    return dst_path, duration


def write_playback_state(state: dict) -> None:
    """Persist playback timeline state atomically."""
    try:
        tmp_path = PLAYBACK_PATH.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp_path, PLAYBACK_PATH)
    except OSError:
        pass


def get_playback_state() -> dict:
    """Return current playback status, clamped position_sec, duration_sec, and audio_mtime."""
    if not WAV_PATH.exists():
        return {"status": "idle", "position_sec": 0.0, "duration_sec": 0.0, "audio_mtime": None}

    try:
        audio_mtime = round(WAV_PATH.stat().st_mtime, 3)
    except OSError:
        return {"status": "idle", "position_sec": 0.0, "duration_sec": 0.0, "audio_mtime": None}

    duration_sec = round(get_wav_duration(WAV_PATH), 3)

    loaded: dict | None = None
    if PLAYBACK_PATH.exists():
        try:
            raw = json.loads(PLAYBACK_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                loaded = raw
        except Exception:
            loaded = None

    if not loaded or abs(float(loaded.get("audio_mtime") or 0.0) - audio_mtime) > 0.05:
        return {"status": "idle", "position_sec": 0.0, "duration_sec": duration_sec, "audio_mtime": audio_mtime}

    active_pid: int | None = None
    if PID_PATH.exists():
        try:
            pid_str = PID_PATH.read_text(encoding="utf-8").strip()
            if pid_str.isdigit():
                active_pid = int(pid_str)
        except OSError:
            active_pid = None
    if active_pid is None and isinstance(loaded.get("pid"), int):
        active_pid = loaded["pid"]

    pid_alive = is_pid_alive(active_pid) if active_pid else False
    status = loaded.get("status")

    if status == "playing":
        started_at = loaded.get("started_at")
        offset_sec = float(loaded.get("offset_sec") or 0.0)
        now = time.time()
        recently_spawned = isinstance(started_at, (int, float)) and (now - float(started_at)) <= 0.75
        elapsed = max(0.0, now - float(started_at)) if isinstance(started_at, (int, float)) else 0.0
        pos = min(duration_sec, max(0.0, offset_sec + elapsed))
        if pid_alive or recently_spawned:
            return {
                "status": "playing",
                "position_sec": round(pos, 3),
                "duration_sec": duration_sec,
                "audio_mtime": audio_mtime,
            }
        ended = duration_sec > 0 and pos >= duration_sec - 0.5
        return {
            "status": "ended" if ended else "stopped",
            "position_sec": round(duration_sec if ended else pos, 3),
            "duration_sec": duration_sec,
            "audio_mtime": audio_mtime,
        }

    if status in ("paused", "stopped", "ended"):
        offset_sec = float(loaded.get("offset_sec") or 0.0)
        pos = min(duration_sec, max(0.0, offset_sec))
        return {
            "status": status,
            "position_sec": round(pos, 3),
            "duration_sec": duration_sec,
            "audio_mtime": audio_mtime,
        }

    return {"status": "idle", "position_sec": 0.0, "duration_sec": duration_sec, "audio_mtime": audio_mtime}


def stop_previous_playback(reset_state: bool = False) -> None:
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

    if reset_state and WAV_PATH.exists():
        try:
            audio_mtime = round(WAV_PATH.stat().st_mtime, 3)
        except OSError:
            audio_mtime = None
        write_playback_state(
            {
                "status": "stopped",
                "pid": None,
                "offset_sec": 0.0,
                "started_at": None,
                "duration_sec": round(get_wav_duration(WAV_PATH), 3),
                "audio_mtime": audio_mtime,
            }
        )


def pause_playback() -> dict:
    """Pause active playback, preserving the current playhead offset."""
    state = get_playback_state()
    if state["status"] == "playing":
        stop_previous_playback(reset_state=False)
        write_playback_state(
            {
                "status": "paused",
                "pid": None,
                "offset_sec": state["position_sec"],
                "started_at": None,
                "duration_sec": state["duration_sec"],
                "audio_mtime": state["audio_mtime"],
            }
        )
    return get_playback_state()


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


def play_wav(wav_path: Path, offset_sec: float = 0.0) -> None:
    """Replace any active speech worker and play wav_path synchronously from offset_sec."""
    stop_previous_playback(reset_state=False)
    duration_sec = round(get_wav_duration(wav_path), 3)
    try:
        audio_mtime = round(wav_path.stat().st_mtime, 3) if wav_path.exists() else None
    except OSError:
        audio_mtime = None

    start_sec = max(0.0, min(float(offset_sec), duration_sec))
    if duration_sec > 0 and start_sec >= duration_sec - 0.05:
        write_playback_state(
            {
                "status": "ended",
                "pid": None,
                "offset_sec": duration_sec,
                "started_at": None,
                "duration_sec": duration_sec,
                "audio_mtime": audio_mtime,
            }
        )
        return

    if start_sec > 0.02:
        play_target, _ = slice_wav_from_offset(wav_path, SEEK_WAV_PATH, start_sec)
    else:
        play_target = wav_path

    try:
        PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
        write_playback_state(
            {
                "status": "playing",
                "pid": os.getpid(),
                "offset_sec": round(start_sec, 3),
                "started_at": time.time(),
                "duration_sec": duration_sec,
                "audio_mtime": audio_mtime,
            }
        )
        _play_audio_file(play_target)
    finally:
        try:
            if PID_PATH.exists() and PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                write_playback_state(
                    {
                        "status": "ended",
                        "pid": None,
                        "offset_sec": duration_sec,
                        "started_at": None,
                        "duration_sec": duration_sec,
                        "audio_mtime": audio_mtime,
                    }
                )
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


def read_clipboard_text() -> str:
    """Read plain text from the OS clipboard without external packages."""
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_bool
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.restype = ctypes.c_bool
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_bool

        CF_UNICODETEXT = 13
        if not user32.OpenClipboard(None):
            return ""
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr) or ""
            finally:
                kernel32.GlobalUnlock(handle)
        except Exception:
            return ""
        finally:
            user32.CloseClipboard()

    if sys.platform == "darwin":
        try:
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3, check=False)
            return res.stdout if res.returncode == 0 else ""
        except Exception:
            return ""

    for cmd in (
        ["wl-paste", "--no-newline"],
        ["xclip", "-o", "-selection", "clipboard"],
        ["xsel", "-ob"],
    ):
        if shutil.which(cmd[0]):
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=False)
                if res.returncode == 0:
                    return res.stdout or ""
            except Exception:
                continue
    return ""


def save_last_reply(
    raw_reply: str,
    conversation_id: str | None = None,
    step_index: str | None = None,
    transcript_path: str | None = None,
) -> None:
    """Persist the latest raw assistant reply for the section picker."""
    if not raw_reply or not raw_reply.strip():
        return
    transcript_mtime: float | None = None
    if transcript_path:
        try:
            tp = Path(transcript_path)
            if tp.exists():
                transcript_mtime = round(tp.stat().st_mtime, 3)
        except OSError:
            transcript_mtime = None

    payload = {
        "conversationId": conversation_id,
        "step_index": step_index,
        "transcriptPath": transcript_path,
        "transcript_mtime": transcript_mtime,
        "raw_reply": raw_reply,
        "updated_at": time.time(),
    }
    try:
        tmp_path = LAST_REPLY_PATH.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp_path, LAST_REPLY_PATH)
    except OSError:
        pass


def discover_latest_transcript() -> Path | None:
    """Find the most recently updated Antigravity transcript.jsonl under ~/.gemini/antigravity/brain."""
    brain_dir = Path.home() / ".gemini" / "antigravity" / "brain"
    if not brain_dir.exists():
        return None
    latest_path: Path | None = None
    latest_mtime = -1.0
    try:
        for tp in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                mtime = tp.stat().st_mtime
                if mtime > latest_mtime:
                    latest_mtime = mtime
                    latest_path = tp
            except OSError:
                continue
    except OSError:
        return None
    return latest_path


def load_last_reply(force_rescan: bool = False) -> dict | None:
    """Load the cached last assistant reply, refreshing from transcript.jsonl when needed."""
    cached: dict | None = None
    if not force_rescan and LAST_REPLY_PATH.exists():
        try:
            raw = json.loads(LAST_REPLY_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("raw_reply"), str):
                cached = raw
        except Exception:
            cached = None

    if cached and not force_rescan:
        tp_str = cached.get("transcriptPath")
        if isinstance(tp_str, str) and tp_str:
            tp = Path(tp_str)
            try:
                if tp.exists():
                    cur_mtime = round(tp.stat().st_mtime, 3)
                    old_mtime = cached.get("transcript_mtime")
                    if old_mtime is None or abs(cur_mtime - float(old_mtime)) > 0.05:
                        step_idx, content = extract_last_assistant_reply(tp_str)
                        if content and content.strip():
                            save_last_reply(
                                content,
                                conversation_id=cached.get("conversationId"),
                                step_index=step_idx,
                                transcript_path=tp_str,
                            )
                            return json.loads(LAST_REPLY_PATH.read_text(encoding="utf-8"))
            except Exception:
                pass
        return cached

    latest_tp = discover_latest_transcript()
    if latest_tp is not None:
        step_idx, content = extract_last_assistant_reply(str(latest_tp))
        if content and content.strip():
            conv_id = latest_tp.parent.parent.parent.name
            save_last_reply(
                content,
                conversation_id=conv_id,
                step_index=step_idx,
                transcript_path=str(latest_tp),
            )
            try:
                return json.loads(LAST_REPLY_PATH.read_text(encoding="utf-8"))
            except Exception:
                return {
                    "conversationId": conv_id,
                    "step_index": step_idx,
                    "transcriptPath": str(latest_tp),
                    "raw_reply": content,
                    "updated_at": time.time(),
                }
    return cached


def _clean_heading_title(raw: str) -> str:
    """Normalize a markdown heading into a concise section label."""
    title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw or "")
    title = title.replace("`", "")
    title = re.sub(r"(\*\*|__|\*|_)", "", title)
    title = re.sub(r"\s+", " ", title).strip(" -:\t")
    if len(title) > 72:
        title = title[:69].rstrip() + "..."
    return title or "Section"


def _estimate_spoken_sec(cleaned_text: str) -> int:
    """Estimate spoken playback duration in seconds (~150 words per minute)."""
    words = len((cleaned_text or "").split())
    if words <= 0:
        return 0
    return max(1, int(round(words / 2.5)))


def parse_reply_sections(raw_reply: str) -> list[dict]:
    """Split a markdown reply into clickable sections (headings or paragraphs) plus Full Reply."""
    if not raw_reply or not raw_reply.strip():
        return []

    lines = raw_reply.splitlines()
    headings: list[tuple[int, int, str]] = []
    in_fence = False
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if match:
            headings.append((idx, len(match.group(1)), match.group(2)))

    parsed: list[dict] = []

    if headings:
        first_idx = headings[0][0]
        if first_idx > 0:
            intro_raw = "\n".join(lines[:first_idx]).strip()
            intro_clean = clean_for_speech(intro_raw, max_chars=0)[:MAX_MANUAL_CHARS].strip()
            if intro_clean:
                parsed.append(
                    {
                        "title": "Intro",
                        "level": 1,
                        "is_full": False,
                        "text": intro_clean,
                        "chars": len(intro_clean),
                        "est_sec": _estimate_spoken_sec(intro_clean),
                    }
                )

        for i, (start_idx, level, raw_title) in enumerate(headings):
            next_any_idx = headings[i + 1][0] if i + 1 < len(headings) else len(lines)
            direct_body = "\n".join(lines[start_idx + 1 : next_any_idx]).strip()
            direct_clean = clean_for_speech(direct_body, max_chars=0).strip()

            if direct_clean:
                end_idx = next_any_idx
            else:
                # Empty parent heading immediately followed by subheadings: capture entire subtree.
                end_idx = len(lines)
                for j in range(i + 1, len(headings)):
                    if headings[j][1] <= level:
                        end_idx = headings[j][0]
                        break

            section_raw = "\n".join(lines[start_idx:end_idx]).strip()
            section_clean = clean_for_speech(section_raw, max_chars=0)[:MAX_MANUAL_CHARS].strip()
            if not section_clean:
                continue

            parsed.append(
                {
                    "title": _clean_heading_title(raw_title),
                    "level": level,
                    "is_full": False,
                    "text": section_clean,
                    "chars": len(section_clean),
                    "est_sec": _estimate_spoken_sec(section_clean),
                }
            )
    else:
        # Paragraph fallback when there are no markdown headings.
        outside_lines: list[str] = []
        in_fence = False
        for line in lines:
            if line.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if not in_fence:
                outside_lines.append(line)
        blocks = re.split(r"\n\s*\n+", "\n".join(outside_lines).strip())
        for block in blocks:
            cleaned = clean_for_speech(block, max_chars=0)[:MAX_MANUAL_CHARS].strip()
            if not cleaned:
                continue
            label = cleaned[:54].rstrip() + ("..." if len(cleaned) > 54 else "")
            parsed.append(
                {
                    "title": label,
                    "level": 1,
                    "is_full": False,
                    "text": cleaned,
                    "chars": len(cleaned),
                    "est_sec": _estimate_spoken_sec(cleaned),
                }
            )

    full_clean = clean_for_speech(raw_reply, max_chars=0)[:MAX_MANUAL_CHARS].strip()
    result: list[dict] = []
    if full_clean and (len(parsed) >= 2 or len(parsed) == 0):
        result.append(
            {
                "title": "Full Reply",
                "level": 0,
                "is_full": True,
                "text": full_clean,
                "chars": len(full_clean),
                "est_sec": _estimate_spoken_sec(full_clean),
            }
        )
    result.extend(parsed)

    for idx, item in enumerate(result):
        item["index"] = idx
    return result


def get_last_reply_sections(include_text: bool = False, force_rescan: bool = False) -> dict:
    """Return clickable sections parsed from the latest assistant reply."""
    cached = load_last_reply(force_rescan=force_rescan)
    if not cached or not cached.get("raw_reply"):
        return {"updated_at": None, "sections": []}
    sections = parse_reply_sections(cached["raw_reply"])
    if not include_text:
        sections = [
            {k: v for k, v in item.items() if k != "text"}
            for item in sections
        ]
    return {
        "updated_at": cached.get("updated_at"),
        "sections": sections,
    }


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
        transcript_path = payload.get("transcriptPath", "")
        step_index, raw_reply = extract_last_assistant_reply(transcript_path)
        conv_id = payload.get("conversationId")

        if raw_reply and raw_reply.strip():
            save_last_reply(
                raw_reply,
                conversation_id=conv_id,
                step_index=step_index,
                transcript_path=transcript_path,
            )

        if settings.get("muted"):
            print(json.dumps({"decision": "stop"}))
            return 0

        if payload.get("terminationReason") != "NO_TOOL_CALL":
            print(json.dumps({"decision": "stop"}))
            return 0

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


def speak_text(text: str, ignore_mute: bool = False) -> int:
    """Synthesize text with Gemini TTS and play it."""
    settings = load_settings()
    if not ignore_mute and settings.get("muted"):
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
    parser.add_argument("--force", action="store_true", help="Speak even if Auto-Read is muted")
    parser.add_argument("--test", help="Speak a test phrase synchronously")
    parser.add_argument("--replay", action="store_true", help="Replay last synthesized audio")
    parser.add_argument("--seek", type=float, default=None, help="Play last synthesized audio starting at the given offset in seconds")
    parser.add_argument("--pause", action="store_true", help="Pause active audio playback and save position")
    parser.add_argument("--stop", action="store_true", help="Stop any active audio playback")
    args = parser.parse_args()

    if args.stop:
        stop_previous_playback(reset_state=True)
        return 0

    if args.pause:
        pause_playback()
        return 0

    if args.seek is not None:
        if WAV_PATH.exists():
            play_wav(WAV_PATH, offset_sec=args.seek)
            return 0
        print("No previous Read Aloud audio file found.", file=sys.stderr)
        return 1

    if args.replay:
        if WAV_PATH.exists():
            play_wav(WAV_PATH, offset_sec=0.0)
            return 0
        print("No previous Read Aloud audio file found.", file=sys.stderr)
        return 1

    if args.test is not None:
        cleaned = clean_for_speech(args.test, max_chars=0)
        return speak_text(cleaned or args.test, ignore_mute=True)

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
            return speak_text(text, ignore_mute=args.force)
        except Exception as exc:
            log_error(f"Worker failure: {type(exc).__name__}: {exc}")
            return 1

    return handle_hook()


if __name__ == "__main__":
    sys.exit(main())
