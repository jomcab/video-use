---
name: video-use-install
description: Install video-use into the current agent (Claude Code, Codex, Hermes, Openclaw, etc.) and wire up ffmpeg + the ElevenLabs API key so the user can start editing immediately.
---

# video-use install

Use this file only for first-time install or reconnect. For daily editing, read `SKILL.md`. Always read `helpers/` — that's where the scripts live.

## What you're doing

You're setting up a conversation-driven video editor for the user. After install, the user drops raw footage into any folder, runs their agent (`claude`, `codex`, etc.) there, and says "edit these into a launch video." You do the rest by reading `SKILL.md`.

> **This install is modified: transcription is LOCAL.** `helpers/transcribe.py` calls Whisper (mlx-whisper on Apple Silicon by default, openai-whisper as the fallback/explicit choice) instead of ElevenLabs Scribe, and emits the same JSON shape either way. **There is no API key step. Do not ask the user for an ElevenLabs key.**

Three things must exist on this machine:

1. The `video-use` repo cloned somewhere stable.
2. `ffmpeg` on `$PATH` (plus optional `yt-dlp` for online sources).
3. A Whisper backend importable from the same Python that runs the helpers — `mlx_whisper` on Apple Silicon (the default `--backend auto` picks it up automatically), or `whisper` + `torch` (openai-whisper) everywhere else / as a fallback.

And one thing must be true about the current agent:

4. It can discover `SKILL.md` — either via a global skills directory (`~/.claude/skills/`, `~/.codex/skills/`) or via a `CLAUDE.md` / system-prompt import.

## Install prompt contract

- Do everything yourself. The only thing worth asking about is confirmation before `brew install`. **No key, no account, no signup.**
- Prefer a stable clone path like `~/Developer/video-use` (not `/tmp`, not `~/Downloads`).
- The skill references helpers by bare name (`transcribe.py`, `render.py`). That works because SKILL.md and `helpers/` ship together — keep them as siblings when you register the skill.
- After install, verify by running one real command against one real file. Don't declare success on file-existence checks alone.

## Steps

### 1. Clone to a stable path

```bash
test -d ~/Developer/video-use || git clone https://github.com/browser-use/video-use ~/Developer/video-use
cd ~/Developer/video-use
```

If the repo is already there, `git pull --ff-only` and continue.

### 2. Install Python deps

```bash
# Prefer uv if available; fall back to pip.
command -v uv >/dev/null && uv sync || pip install -e .
```

`pyproject.toml` lists `requests`, `librosa`, `matplotlib`, `pillow`, `numpy`. No console scripts — helpers are invoked directly as `python helpers/<name>.py`.

### 3. Install ffmpeg (+ optional yt-dlp)

`ffmpeg` and `ffprobe` are hard requirements. `yt-dlp` is only needed if the user wants to pull sources from URLs. Animation engines such as HyperFrames, Remotion, and Manim are installed lazily the first time a project actually needs them.

```bash
# macOS
command -v ffmpeg >/dev/null || brew install ffmpeg
command -v yt-dlp >/dev/null || brew install yt-dlp     # optional

# Debian / Ubuntu
# sudo apt-get update && sudo apt-get install -y ffmpeg
# pip install yt-dlp

# Arch
# sudo pacman -S ffmpeg yt-dlp
```

If `brew` / `apt` / `pacman` requires a sudo prompt, tell the user the exact command and wait. Do not invent a password.

### 4. Register the skill with the current agent

Figure out which agent you are running under, and register once. A symlink of the whole repo directory is the right shape — helpers/ needs to sit next to SKILL.md.

- **Claude Code** (`~/.claude/` present):

    ```bash
    mkdir -p ~/.claude/skills
    ln -sfn ~/Developer/video-use ~/.claude/skills/video-use
    ```

- **Codex** (`$CODEX_HOME` set, or `~/.codex/` present):

    ```bash
    mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
    ln -sfn ~/Developer/video-use "${CODEX_HOME:-$HOME/.codex}/skills/video-use"
    ```

- **Hermes / Openclaw / another agent with a skills directory**: symlink `~/Developer/video-use` into that agent's skills directory under the name `video-use`. If the agent has no skills directory, add a line to its system prompt / config pointing at `~/Developer/video-use/SKILL.md` (e.g. an `@~/Developer/video-use/SKILL.md` import in a `CLAUDE.md`-equivalent).

If you can't tell which agent you're in, ask the user once: "which agent am I running under — Claude Code, Codex, or something else?" Then pick the right target.

### 5. Local transcription (no API key)

Transcription runs on-device via Whisper — **mlx-whisper on Apple Silicon by default**, openai-whisper as the fallback or explicit choice elsewhere. Nothing uploads, nothing costs money, and there is no key to manage.

```bash
# Apple Silicon (what --backend auto picks):
python3 -c "import mlx_whisper" || python3 -m pip install mlx-whisper

# Fallback / explicit --backend openai / non-Apple-Silicon machines:
python3 -c "import whisper, torch; print('whisper ok', torch.__version__)" \
  || python3 -m pip install openai-whisper
```

Both are safe to have installed at once — `--backend auto` prefers mlx when it's importable and the machine is arm64 Darwin, otherwise it falls back to openai automatically. The first transcription per backend downloads the chosen model (mlx: from the `mlx-community` org on Hugging Face, into the HF cache; openai: into `~/.cache/whisper`; `small` ≈ 460 MB either way). Pre-warm if you'd rather not have that happen mid-session:

```bash
# mlx:
python3 -c "import mlx_whisper; mlx_whisper.transcribe('/dev/null', path_or_hf_repo='mlx-community/whisper-small-mlx')" 2>/dev/null  # triggers the download; the transcribe call itself will error on /dev/null, that's fine
# openai:
python3 -c "import whisper; whisper.load_model('small')"
```

Config lives in the environment, not a `.env`:

| Var | Default | Notes |
|---|---|---|
| `VIDEO_USE_WHISPER_BACKEND` | `auto` | `mlx` \| `openai` \| `auto` — auto picks mlx on Apple Silicon when installed |
| `VIDEO_USE_WHISPER_MODEL` | `small` | `turbo` is notably more accurate and slower, both backends |
| `VIDEO_USE_WHISPER_DEVICE` | `cpu` | **openai backend only** — mlx has no device flag (it always uses GPU/ANE). `mps` is unreliable for openai-whisper specifically |
| `VIDEO_USE_WHISPER_VERBATIM` | `1` | `0` drops the filler-preserving `initial_prompt`, both backends |

### 6. Verify end-to-end

Run one real thing. Prefer the lightest verification that still proves the pipeline is wired up:

```bash
python3 ~/Developer/video-use/helpers/timeline_view.py --help >/dev/null && echo "helpers OK"
ffprobe -version | head -1
```

**Run a real transcription too.** The old advice was to skip it because Scribe cost money per call; local transcription is free, so there is no reason not to prove the pipeline end to end. Generate a throwaway clip and check that `takes_packed.md` comes out with sane phrase boundaries:

```bash
say -o /tmp/vu.aiff "Okay so here is a test take. Um, this is the second sentence."
ffmpeg -y -f lavfi -i color=c=navy:s=640x360:r=25 -i /tmp/vu.aiff -shortest \
  -c:v libx264 -pix_fmt yuv420p -c:a aac /tmp/vu-test/take1.mp4 -loglevel error
python3 ~/Developer/video-use/helpers/transcribe.py /tmp/vu-test/take1.mp4 --language en
python3 ~/Developer/video-use/helpers/pack_transcripts.py --edit-dir /tmp/vu-test/edit
```

### 7. Hand off

Tell the user, in one short message:

- Where the skill is installed (`~/Developer/video-use`).
- That they should `cd` into their footage folder and start their agent there (e.g. `claude`).
- That a good first message is: *"edit these into a launch video"* or *"inventory these takes and propose a strategy."*
- That all outputs land in `<videos_dir>/edit/` — the repo stays clean.

## Keeping the skill current

- `cd ~/Developer/video-use && git pull --ff-only` pulls the latest code. The symlink auto-picks it up on the next run.
- If `pyproject.toml` changed deps, re-run `uv sync` / `pip install -e .` after pulling.

## Cold-start reminders

- Symlink the **whole directory**, not just `SKILL.md`. The helpers need to sit next to it.
- **There is no `.env` and no key.** If you find yourself about to ask for an ElevenLabs key, you are reading upstream docs, not this install.
- `ffmpeg` from static builds works fine. Any modern (≥ 4.x) build is enough.
- `yt-dlp` is optional. Don't block install on it; install lazily the first time a user asks to pull from a URL.
- Node.js/npm are only needed for HyperFrames or Remotion slots. HyperFrames currently requires Node.js 22+.
- HyperFrames, Remotion, and Manim are optional animation engines. Don't install or prefer one globally during setup; pick the engine per animation slot in `SKILL.md`. HyperFrames can run through `npx --yes hyperframes ...` in the slot directory. Remotion can be scaffolded with `npx create-video@latest` or installed inside the slot before rendering.
- Do run transcription as part of install verification — it's local and free. The old "costs real money" caution applied to Scribe and no longer holds.
- If the user is on Linux without a package manager Claude recognizes, print the manual `ffmpeg` install URL and wait rather than guessing.
