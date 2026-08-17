"""Transcribe a video with LOCAL Whisper, emitting Scribe-shaped JSON.

Local replacement for the ElevenLabs Scribe backend this repo shipped with.
Nothing leaves the machine and there is no API key.

Extracts mono 16kHz audio via ffmpeg, runs Whisper with `word_timestamps=True`,
and writes a Scribe-compatible payload to <edit_dir>/transcripts/<video_stem>.json
so `pack_transcripts.py` and the rest of the pipeline keep working untouched.

TWO BACKENDS, one output shape. Both produce the same `segments[].words[]`
structure that `to_scribe_shape()` reads, so the swap below is invisible to
everything downstream:

  - **mlx**    — `mlx-whisper`, runs on Apple's MLX (GPU/ANE), not torch/CPU.
                 Default when available (this machine: M1 Pro, arm64 Darwin).
  - **openai** — the original `openai-whisper` (torch, CPU by default).
                 Fallback when mlx-whisper isn't installed or isn't Apple
                 Silicon — also selectable explicitly, see Config below.

Adopted from a comparison against `Moh4696/freecut` (a fork of this repo's
upstream that made the same backend pluggable) — 2026-08-17. freecut itself
wasn't installed; its one genuinely portable idea was.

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
    VIDEO_USE_WHISPER_BACKEND  default "auto"   ("mlx" | "openai" | "auto" —
                                                  auto picks mlx on arm64 Darwin
                                                  when mlx-whisper is installed,
                                                  else falls back to openai)
    VIDEO_USE_WHISPER_MODEL    default "small"  (try "turbo" for better accuracy)
    VIDEO_USE_WHISPER_DEVICE   default "cpu"    (openai backend only; "mps" is
                                                  unreliable for openai-whisper —
                                                  that unreliability is exactly
                                                  why the mlx backend exists)
    VIDEO_USE_WHISPER_VERBATIM  "0" disables the filler-preserving prompt

Usage:
    python helpers/transcribe.py <video_path>
    python helpers/transcribe.py <video_path> --edit-dir /custom/edit
    python helpers/transcribe.py <video_path> --language en
    python helpers/transcribe.py <video_path> --model turbo
    python helpers/transcribe.py <video_path> --backend openai
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BACKEND = "whisper-local"

DEFAULT_MODEL = os.environ.get("VIDEO_USE_WHISPER_MODEL", "small")
DEFAULT_DEVICE = os.environ.get("VIDEO_USE_WHISPER_DEVICE", "cpu")
DEFAULT_BACKEND = os.environ.get("VIDEO_USE_WHISPER_BACKEND", "auto")

# mlx-community's Whisper conversions, keyed the same as openai's model names
# so --model turbo/small/etc. means the same thing on either backend. Verified
# against the live HF API 2026-08-17, not guessed.
MLX_MODEL_REPOS = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "turbo": "mlx-community/whisper-turbo",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large": "mlx-community/whisper-large-v3-mlx",
}


def _mlx_available() -> bool:
    try:
        import mlx_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def resolve_backend(explicit: str | None = None) -> str:
    """"auto" -> mlx on arm64 Darwin if mlx-whisper is importable, else openai."""
    backend = explicit or DEFAULT_BACKEND
    if backend != "auto":
        return backend
    if platform.system() == "Darwin" and platform.machine() == "arm64" and _mlx_available():
        return "mlx"
    return "openai"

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
    """openai-whisper only. mlx_whisper.transcribe() loads its own model
    internally per call — see _transcribe_mlx for that tradeoff."""
    key = f"{name}:{device}"
    with _model_lock:
        if key not in _model_cache:
            import whisper  # imported lazily: ~3s and only needed on a cache miss

            _model_cache[key] = whisper.load_model(name, device=device)
        return _model_cache[key]


def _transcribe_openai(audio: Path, model_name: str, device: str,
                        language: str | None, verbatim_prompt: str | None) -> dict:
    model = _get_model(model_name, device)
    opts: dict = {
        "word_timestamps": True,
        "condition_on_previous_text": False,  # stops one take's text bleeding into the next
        "verbose": None,
    }
    if language:
        opts["language"] = language
    if verbatim_prompt:
        opts["initial_prompt"] = verbatim_prompt
    if device == "cpu":
        opts["fp16"] = False  # fp16 on CPU warns and falls back anyway

    # Serialized: whisper is not concurrency-safe and this is compute-bound.
    with _model_lock:
        return model.transcribe(str(audio), **opts)


def _transcribe_mlx(audio: Path, model_name: str,
                     language: str | None, verbatim_prompt: str | None) -> dict:
    """mlx-whisper: runs on MLX (GPU/ANE), not torch — no device/fp16 flags.

    KNOWN TRADEOFF: mlx_whisper.transcribe() loads the model from the local
    HF cache on every call rather than keeping one resident like openai's
    whisper.load_model() does. On a single-video run this is noise; on
    transcribe_batch.py's multi-file loop it's a small, repeated per-file
    reload cost. Not worth fixing here — this swap is a backend change, not
    a batch-pipeline redesign — but recorded per this repo's own discipline
    of writing tradeoffs down instead of papering over them.
    """
    import mlx_whisper  # imported lazily, same reasoning as _get_model's import

    repo = MLX_MODEL_REPOS.get(model_name, model_name)  # "/" in model_name -> pass through as a raw HF repo
    kwargs: dict = {
        "path_or_hf_repo": repo,
        "word_timestamps": True,
        "condition_on_previous_text": False,
        "verbose": None,
    }
    if language:
        kwargs["language"] = language
    if verbatim_prompt:
        kwargs["initial_prompt"] = verbatim_prompt

    # No _model_lock needed: mlx_whisper holds no shared mutable model state
    # across calls the way openai's cached model object does.
    return mlx_whisper.transcribe(str(audio), **kwargs)


def extract_audio(video_path: Path, dest: Path) -> None:
    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        str(dest),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def to_scribe_shape(result: dict, num_speakers: int | None = None, backend: str = BACKEND) -> dict:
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
        # Provenance, so a cached transcript is never mistaken for a Scribe
        # one — or, now, for the *other* local backend's output.
        "_backend": backend,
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
    backend: str | None = None,
) -> Path:
    """Transcribe a single video locally. Returns path to transcript JSON.

    Cached: returns the existing path immediately if the transcript exists.
    `api_key` is accepted and ignored — signature parity with the old backend.
    `device` only applies to the openai backend; mlx has no device flag.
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
    resolved_backend = resolve_backend(backend)
    verbatim_prompt = VERBATIM_PROMPT if os.environ.get("VIDEO_USE_WHISPER_VERBATIM", "1") != "0" else None

    if verbose:
        print(f"  extracting audio from {video.name}", flush=True)

    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        audio = Path(tmp) / f"{video.stem}.wav"
        extract_audio(video, audio)

        if verbose:
            size_mb = audio.stat().st_size / (1024 * 1024)
            where = "mlx" if resolved_backend == "mlx" else f"cpu-torch on {device}"
            print(f"  transcribing {video.stem}.wav ({size_mb:.1f} MB) "
                  f"— whisper:{model_name} via {resolved_backend} ({where})", flush=True)

        if resolved_backend == "mlx":
            result = _transcribe_mlx(audio, model_name, language, verbatim_prompt)
        else:
            result = _transcribe_openai(audio, model_name, device, language, verbatim_prompt)

    payload = to_scribe_shape(result, num_speakers=num_speakers,
                               backend=f"whisper-local-{resolved_backend}")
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
        help=f"torch device (default: {DEFAULT_DEVICE}). openai backend only; "
             "'mps' is unreliable for openai-whisper — that's what the mlx backend is for.",
    )
    ap.add_argument(
        "--backend",
        type=str,
        default=None,
        choices=["auto", "mlx", "openai"],
        help=f"Whisper backend (default: {DEFAULT_BACKEND}). "
             "'auto' picks mlx on Apple Silicon when mlx-whisper is installed, else openai.",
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
        backend=args.backend,
        model_name=args.model,
        device=args.device,
    )


if __name__ == "__main__":
    main()
