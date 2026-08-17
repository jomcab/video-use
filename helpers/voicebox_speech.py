"""Voicebox speech service — local TTS for manim-voiceover, replacing ElevenLabs.

Voicebox (https://voicebox.sh) runs entirely on this machine and exposes a REST
API on 127.0.0.1:17493. This module wires it into `manim-voiceover` so narrated
Manim scenes get their voiceover locally, with no ElevenLabs key and no upload.

Two layers, so the network half is testable without manim installed:

    synthesize(text, out_path)   -> pure HTTP. Writes a wav. No manim import.
    VoiceboxService(...)         -> manim_voiceover.SpeechService subclass.

Usage in a scene:

    from manim_voiceover import VoiceoverScene
    from voicebox_speech import VoiceboxService

    class NarratedScene(VoiceoverScene):
        def construct(self):
            self.set_speech_service(VoiceboxService(profile="Jomerv2"))
            with self.voiceover(text="Here is a circle.") as tracker:
                self.play(Create(Circle()), run_time=tracker.duration)

Requires the Voicebox app to be RUNNING — it is a desktop app, not a daemon.
`synthesize` raises a clear error rather than hanging if it isn't.

Env:
    VOICEBOX_URL      default http://127.0.0.1:17493
    VOICEBOX_PROFILE  default "Jomerv2" (set 2026-08-17, was "Ryan Qen" for a few
                       hours, before that "Michael kokoro" — Jomerv2 is a cloned
                       profile of the account owner's own voice, cleared for
                       published output per [[voicebox]] ("for public audio use
                       Jomer/Jomerv2... or a preset") — unlike SPD/SPDslow below,
                       it is NOT in BLOCKED_PROFILES
    VOICEBOX_ENGINE   default None (use the profile's own default engine)
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import requests

BASE_URL = os.environ.get("VOICEBOX_URL", "http://127.0.0.1:17493").rstrip("/")
DEFAULT_PROFILE = os.environ.get("VOICEBOX_PROFILE", "Jomerv2")
DEFAULT_ENGINE = os.environ.get("VOICEBOX_ENGINE") or None
CLIENT_ID = "video-use"

# Profiles that are clones of a real person. Local playback only — they must
# never end up in a rendered video, which is exactly what this module produces.
# Guarded here rather than left to memory, because the failure is silent and
# only discovered after publishing.
BLOCKED_PROFILES = {"spd", "spdslow"}

_TERMINAL_OK = {"completed", "complete", "success", "succeeded", "done", "ready"}
_TERMINAL_BAD = {"failed", "error", "cancelled", "canceled"}


class VoiceboxError(RuntimeError):
    pass


def _headers() -> dict:
    return {"X-Voicebox-Client-Id": CLIENT_ID}


def _require_running() -> None:
    try:
        requests.get(f"{BASE_URL}/profiles", headers=_headers(), timeout=4)
    except requests.RequestException as exc:
        raise VoiceboxError(
            f"Voicebox is not reachable at {BASE_URL}. It is a desktop app — open "
            f"/Applications/Voicebox.app and wait for it to finish loading, then retry. "
            f"({exc.__class__.__name__})"
        ) from exc


def resolve_profile(name_or_id: str) -> dict:
    """Look up a profile by name (case-insensitive) or id."""
    if name_or_id.strip().lower() in BLOCKED_PROFILES:
        raise VoiceboxError(
            f"Profile {name_or_id!r} is a clone of a real person and is blocked for "
            f"rendered output — it is local-playback only. Use a preset "
            f"(e.g. 'Michael kokoro', 'Ryan Qen') or your own voice profile."
        )

    resp = requests.get(f"{BASE_URL}/profiles", headers=_headers(), timeout=10)
    resp.raise_for_status()
    payload = resp.json()
    profiles = payload if isinstance(payload, list) else payload.get("profiles", [])

    needle = name_or_id.strip().lower()
    for p in profiles:
        if str(p.get("id", "")).lower() == needle or str(p.get("name", "")).lower() == needle:
            return p

    available = ", ".join(sorted(str(p.get("name")) for p in profiles))
    raise VoiceboxError(f"No Voicebox profile named {name_or_id!r}. Available: {available}")


def synthesize(
    text: str,
    out_path: Path | str,
    profile: str = DEFAULT_PROFILE,
    engine: str | None = DEFAULT_ENGINE,
    language: str = "en",
    instruct: str | None = None,
    timeout: float = 300.0,
) -> Path:
    """Generate speech for `text` and write it to `out_path`. Returns the path.

    Uses /generate (not /speak): /speak plays through the speakers and returns
    only an ACK, which is useless when the audio is the deliverable.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    _require_running()
    prof = resolve_profile(profile)

    body: dict = {
        "profile_id": prof["id"],
        "text": text,
        "language": language,
    }
    # /generate's `engine` field defaults to "qwen" server-side, so OMITTING it does
    # NOT fall back to the profile's own engine — it silently forces qwen, and a
    # preset profile then 400s ("only supports engine 'kokoro'"). Always send an
    # explicit engine, defaulting to whatever the profile was built for.
    #
    # Cloned profiles can have default_engine=None (Jomer/Jomerv2 both do, per a
    # live /profiles check 2026-08-17) — a plain preset fallback of "kokoro" then
    # 400s with "Engine 'kokoro' does not support cloned voice profiles". Found
    # running the first real cloned-voice generation through this module. Per
    # this vault's own voicebox.md ("Qwen is the default for anything published"
    # — Chatterbox was evaluated and demoted, luxtts is the ambient-narration
    # choice for SPD/Jarvis specifically, not the general cloned-voice default),
    # a cloned profile with no explicit engine falls back to "qwen", not "kokoro".
    if engine:
        resolved_engine = engine
    elif prof.get("default_engine"):
        resolved_engine = prof["default_engine"]
    elif prof.get("voice_type") == "cloned":
        resolved_engine = "qwen"
    else:
        resolved_engine = "kokoro"
    body["engine"] = resolved_engine
    if instruct:
        body["instruct"] = instruct

    resp = requests.post(
        f"{BASE_URL}/generate", headers=_headers(), json=body, timeout=60
    )
    if resp.status_code >= 400:
        raise VoiceboxError(f"/generate returned {resp.status_code}: {resp.text[:400]}")

    gen = resp.json()
    gen_id = gen.get("id") or gen.get("generation_id")
    if not gen_id:
        raise VoiceboxError(f"/generate gave no generation id: {json.dumps(gen)[:300]}")

    # Poll /history/{id}, NOT /generate/{id}/status — the latter is an SSE stream,
    # and parsing it as JSON fails silently and spins until timeout.
    deadline = time.time() + timeout
    status = "unknown"
    while time.time() < deadline:
        h = requests.get(f"{BASE_URL}/history/{gen_id}", headers=_headers(), timeout=15)
        if h.status_code == 200:
            rec = h.json()
            status = str(rec.get("status", "")).lower()
            if status in _TERMINAL_OK:
                break
            if status in _TERMINAL_BAD:
                raise VoiceboxError(
                    f"generation {gen_id} failed: {rec.get('error') or status}"
                )
        time.sleep(0.5)
    else:
        raise VoiceboxError(
            f"generation {gen_id} still '{status}' after {timeout:.0f}s. Voicebox runs a "
            f"serial queue — check the app for a stuck or queued job."
        )

    audio = requests.get(f"{BASE_URL}/audio/{gen_id}", headers=_headers(), timeout=120)
    if audio.status_code >= 400:
        raise VoiceboxError(f"/audio/{gen_id} returned {audio.status_code}")

    out_path.write_bytes(audio.content)
    if out_path.stat().st_size == 0:
        raise VoiceboxError(f"/audio/{gen_id} returned an empty body")
    return out_path


def _to_mp3(src: Path, dest: Path) -> Path:
    """Transcode via ffmpeg. manim-voiceover's tracker hardcodes mutagen.MP3()
    to read duration (services/base.py -> tracker.py get_duration), regardless
    of what extension a SpeechService actually writes. Voicebox's /audio
    endpoint returns wav, so every generation must be converted or every
    scene's `tracker.duration` throws HeaderNotFoundError. Found the hard way
    running the first real scene through this integration (2026-08-17) — the
    standalone synthesize()->wav round-trip was verified back on 2026-08-13,
    but never through manim_voiceover's own duration path until now."""
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(src), "-codec:a", "libmp3lame", "-qscale:a", "2", str(dest)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return dest


# --------------------------------------------------------------------------
# manim-voiceover integration (imported lazily so this module stays usable
# — and testable — without manim installed)
# --------------------------------------------------------------------------

def _speech_service_base():
    try:
        from manim_voiceover.services.base import SpeechService
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "manim-voiceover is not installed. Install it inside the animation slot:\n"
            '    pip install "manim-voiceover"\n'
            "(the [elevenlabs] extra is NOT needed — this service is local)"
        ) from exc
    return SpeechService


def VoiceboxService(*args, **kwargs):  # noqa: N802 — reads as a class at call sites
    """Factory returning a manim-voiceover SpeechService backed by Voicebox.

    A factory rather than a module-level class so that importing this module
    never requires manim to be installed.
    """
    SpeechService = _speech_service_base()

    class _VoiceboxService(SpeechService):
        def __init__(
            self,
            profile: str = DEFAULT_PROFILE,
            engine: str | None = DEFAULT_ENGINE,
            language: str = "en",
            instruct: str | None = None,
            **kw,
        ):
            self.profile = profile
            self.engine = engine
            self.language = language
            self.instruct = instruct
            super().__init__(**kw)

        def generate_from_text(self, text: str, cache_dir: str | None = None,
                               path: str | None = None) -> dict:
            if cache_dir is None:
                cache_dir = self.cache_dir

            input_data = {
                "input_text": text,
                "service": "voicebox",
                "profile": self.profile,
                "engine": self.engine or "",
                "language": self.language,
                "instruct": self.instruct or "",
            }

            cached = self.get_cached_result(input_data, cache_dir)
            if cached is not None:
                return cached

            basename = Path(path).stem if path is not None else self.get_audio_basename(input_data)
            wav_path = Path(cache_dir) / f"{basename}.wav"
            mp3_name = f"{basename}.mp3"

            synthesize(
                text=text,
                out_path=wav_path,
                profile=self.profile,
                engine=self.engine,
                language=self.language,
                instruct=self.instruct,
            )
            # manim-voiceover's tracker always reads duration via mutagen.MP3(),
            # regardless of the extension a service writes — see _to_mp3's docstring.
            _to_mp3(wav_path, Path(cache_dir) / mp3_name)
            wav_path.unlink()

            return {
                "input_text": text,
                "input_data": input_data,
                "original_audio": mp3_name,
            }

    return _VoiceboxService(*args, **kwargs)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Generate speech with local Voicebox")
    ap.add_argument("text")
    ap.add_argument("-o", "--out", default="voicebox_out.wav")
    ap.add_argument("--profile", default=DEFAULT_PROFILE)
    ap.add_argument("--engine", default=DEFAULT_ENGINE)
    ap.add_argument("--language", default="en")
    args = ap.parse_args()

    p = synthesize(
        args.text, args.out, profile=args.profile,
        engine=args.engine, language=args.language,
    )
    print(f"wrote {p} ({p.stat().st_size / 1024:.1f} KB)")
