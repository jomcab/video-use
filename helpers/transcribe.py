"""Transcribe a video with LOCAL Whisper, emitting Scribe-shaped JSON.

Local replacement for the ElevenLabs Scribe backend this repo shipped with.
Nothing leaves the machine and there is no API key.

Extracts mono 16kHz audio via ffmpeg, runs openai-whisper with
`word_timestamps=True`, and writes a Scribe-compatible payload to
<edit_dir>/transcripts/<video_stem>.json so `pack_transcripts.py` and the
rest of the pipeline keep working untouched.

Output shape (the subset pack_transcripts.py actually reads):

    {"words": [{"text", "start", "end", "type", "speaker_id"}, ...]}

where `type` is "word" or "spacing". Spacing entries are synthesized from
the gaps between consecutive words, which is what Scribe does and what the
phrase grouper keys on.

WHAT THIS BACKEND DOES NOT DO (see PARITY notes below):
  - speaker diarization  -> every token is tagged "speaker_0"
  - audio event tagging   -> no "(laughter)" / "(applause)" entries
  - guaranteed verbatim   -> Whisper trims some fillers; biased back with
                             an initial_prompt, but it is not Scribe-exact

Config (env):
    VIDEO_USE_WHISPER_MODEL   default "small"  (try "turbo" for better accuracy)
    VIDEO_USE_WHISPER_DEVICE  default "cpu"    ("mps" is unreliable for Whisper)
    VIDEO_USE_WHISPER_VERBATIM  "0" disables the filler-preserving prompt

Usage:
    python helpers/transcribe.py <video_path>
    python helpers/transcribe.py <video_path> --edit-dir /custom/edit
    python helpers/transcribe.py <video_path> --language en
    python helpers/transcribe.py <video_path> --model turbo
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BACKEND = "whisper-local"

DEFAULT_MODEL = os.environ.get("VIDEO_USE_WHISPER_MODEL", "small")
DEFAULT_DEVICE = os.environ.get("VIDEO_USE_WHISPER_DEVICE", "cpu")

# Whisper is trained on clean, punctuated text and will happily drop "um" and
# "uh" — which is a problem here, because removing fillers is a decision the
# editor is supposed to make from the transcript, not something the transcript
# should silently pre-make. Seeding the decoder with a disfluent prompt biases
# it toward writing them down. It reduces the loss; it does not eliminate it.
VERBATIM_PROMPT = "Um, uh, so... you know, like, I mean, hmm, right, okay so, yeah."

# One process-wide model, guarded by a lock. Whisper models are not safe to
# call concurrently, and four workers each holding their own copy would blow
# out RAM for no gain — a local model is compute-bound, not latency-bound.
_model_lock = threading.Lock()
_model_cache: dict[str, object] = {}


def load_api_key() -> str:
    """Compat shim. The local backend needs no key; kept so transcribe_batch.py
    and any external caller keep working without edits."""
    return ""


def _get_model(name: str, device: str):
    key = f"{name}:{device}"
    with _model_lock:
        if key not in _model_cache:
            import whisper  # imported lazily: ~3s and only needed on a cache miss

            _model_cache[key] = whisper.load_model(name, device=device)
        return _model_cache[key]


def extract_audio(video_path: Path, dest: Path) -> None:
    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        str(dest),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def to_scribe_shape(result: dict, num_speakers: int | None = None) -> dict:
    """Convert a whisper result into the Scribe response shape.

    Scribe interleaves 'word' and 'spacing' entries; the phrase grouper in
    pack_transcripts.py breaks on spacing gaps >= its silence threshold, so
    the spacing entries have to be present for phrasing to work at all.
    """
    words: list[dict] = []
    prev_end: float | None = None

    for segment in result.get("segments", []):
        for w in segment.get("words", []) or []:
            text = (w.get("word") or "").strip()
            start = w.get("start")
            end = w.get("end")
            if not text or start is None or end is None:
                continue

            # Synthesize the gap that Scribe would have sent as a spacing token.
            if prev_end is not None and start > prev_end:
                words.append({
                    "text": " ",
                    "start": round(float(prev_end), 3),
                    "end": round(float(start), 3),
                    "type": "spacing",
                    "speaker_id": "speaker_0",
                })

            words.append({
                "text": text,
                "start": round(float(start), 3),
                "end": round(float(end), 3),
                "type": "word",
                # PARITY: Whisper has no diarization. Everything is one speaker.
                # pack_transcripts.py only breaks phrases on speaker *change*,
                # so a constant value is safe — it just never fires that rule.
                "speaker_id": "speaker_0",
            })
            prev_end = float(end)

    return {
        "language_code": result.get("language"),
        "text": (result.get("text") or "").strip(),
        "words": words,
        # Provenance, so a cached transcript is never mistaken for a Scribe one.
        "_backend": BACKEND,
        "_diarization": False,
        "_audio_events": False,
        "_num_speakers_requested": num_speakers,
    }


def transcribe_one(
    video: Path,
    edit_dir: Path,
    api_key: str | None = None,
    language: str | None = None,
    num_speakers: int | None = None,
    verbose: bool = True,
    model_name: str | None = None,
    device: str | None = None,
) -> Path:
    """Transcribe a single video locally. Returns path to transcript JSON.

    Cached: returns the existing path immediately if the transcript exists.
    `api_key` is accepted and ignored — signature parity with the old backend.
    """
    transcripts_dir = edit_dir / "transcripts"
    transcripts_dir.mkdir(parents=True, exist_ok=True)
    out_path = transcripts_dir / f"{video.stem}.json"

    if out_path.exists():
        if verbose:
            print(f"cached: {out_path.name}")
        return out_path

    model_name = model_name or DEFAULT_MODEL
    device = device or DEFAULT_DEVICE

    if verbose:
        print(f"  extracting audio from {video.name}", flush=True)

    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        audio = Path(tmp) / f"{video.stem}.wav"
        extract_audio(video, audio)

        if verbose:
            size_mb = audio.stat().st_size / (1024 * 1024)
            print(f"  transcribing {video.stem}.wav ({size_mb:.1f} MB) "
                  f"— whisper:{model_name} on {device}", flush=True)

        model = _get_model(model_name, device)

        opts: dict = {
            "word_timestamps": True,
            "condition_on_previous_text": False,  # stops one take's text bleeding into the next
            "verbose": None,
        }
        if language:
            opts["language"] = language
        if os.environ.get("VIDEO_USE_WHISPER_VERBATIM", "1") != "0":
            opts["initial_prompt"] = VERBATIM_PROMPT
        if device == "cpu":
            opts["fp16"] = False  # fp16 on CPU warns and falls back anyway

        # Serialized: whisper is not concurrency-safe and this is compute-bound.
        with _model_lock:
            result = model.transcribe(str(audio), **opts)

    payload = to_scribe_shape(result, num_speakers=num_speakers)
    out_path.write_text(json.dumps(payload, indent=2))
    dt = time.time() - t0

    if verbose:
        kb = out_path.stat().st_size / 1024
        n_words = sum(1 for w in payload["words"] if w["type"] == "word")
        print(f"  saved: {out_path.name} ({kb:.1f} KB) in {dt:.1f}s")
        print(f"    words: {n_words}  language: {payload.get('language_code')}")

    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Transcribe a video with local Whisper (Scribe-shaped output)"
    )
    ap.add_argument("video", type=Path, help="Path to video file")
    ap.add_argument(
        "--edit-dir",
        type=Path,
        default=None,
        help="Edit output directory (default: <video_parent>/edit)",
    )
    ap.add_argument(
        "--language",
        type=str,
        default=None,
        help="Optional ISO language code (e.g., 'en'). Omit to auto-detect.",
    )
    ap.add_argument(
        "--num-speakers",
        type=int,
        default=None,
        help="Accepted for CLI parity. This backend has no diarization; it is recorded, not used.",
    )
    ap.add_argument(
        "--model",
        type=str,
        default=None,
        help=f"Whisper model (default: {DEFAULT_MODEL}). tiny|base|small|medium|turbo|large-v3",
    )
    ap.add_argument(
        "--device",
        type=str,
        default=None,
        help=f"torch device (default: {DEFAULT_DEVICE}). 'mps' is unreliable for Whisper.",
    )
    args = ap.parse_args()

    video = args.video.resolve()
    if not video.exists():
        sys.exit(f"video not found: {video}")

    edit_dir = (args.edit_dir or (video.parent / "edit")).resolve()

    transcribe_one(
        video=video,
        edit_dir=edit_dir,
        language=args.language,
        num_speakers=args.num_speakers,
        model_name=args.model,
        device=args.device,
    )


if __name__ == "__main__":
    main()
