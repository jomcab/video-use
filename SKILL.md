---
name: video-use
description: Edit any video by conversation. Transcribe, cut, color grade, generate overlay animations, burn subtitles — for talking heads, montages, tutorials, travel, interviews. No presets, no menus. Ask questions, confirm the plan, execute, iterate, persist. Production-correctness rules are hard; everything else is artistic freedom.
---

# Video Use

## Principle

1. **LLM reasons from raw transcript + on-demand visuals.** The only derived artifact that earns its keep is a packed phrase-level transcript (`takes_packed.md`). Everything else — filler tagging, retake detection, shot classification, emphasis scoring — you derive at decision time.
2. **Audio is primary, visuals follow.** Cut candidates come from speech boundaries and silence gaps. Drill into visuals only at decision points.
3. **Ask → confirm → execute → iterate → persist.** Never touch the cut until the user has confirmed the strategy in plain English.
4. **Generalize.** Do not assume what kind of video this is. Look at the material, ask the user, then edit.
5. **Artistic freedom is the default.** Every specific value, preset, font, color, duration, pitch structure, and technique in this document is a *worked example* from one proven video — not a mandate. Read them to understand what's possible and why each worked. Then make your own taste calls based on what the material actually is and what the user actually wants. **The only things you MUST do are in the Hard Rules section below.** Everything else is yours.
6. **Invent freely.** If the material calls for a technique not described here — split-screen, picture-in-picture, lower-third identity cards, reaction cuts, speed ramps, freeze frames, crossfades, match cuts, L-cuts, J-cuts, speed ramps over breath, whatever — build it. The helpers are ffmpeg and PIL. They can do anything the format supports. Do not wait for permission.
7. **Verify your own output before showing it to the user.** If you wouldn't ship it, don't present it.

## Hard Rules (production correctness — non-negotiable)

These are the things where deviation produces silent failures or broken output. They are not taste, they are correctness. Memorize them.

1. **Subtitles are applied LAST in the filter chain**, after every overlay. Otherwise overlays hide captions. Silent failure.
2. **Per-segment extract → lossless `-c copy` concat**, not single-pass filtergraph. Otherwise you double-encode every segment when overlays are added.
3. **30ms audio fades at every segment boundary** (`afade=t=in:st=0:d=0.03,afade=t=out:st={dur-0.03}:d=0.03`). Otherwise audible pops at every cut.
4. **Overlays use `setpts=PTS-STARTPTS+T/TB`** to shift the overlay's frame 0 to its window start. Otherwise you see the middle of the animation during the overlay window.
5. **Master SRT uses output-timeline offsets**: `output_time = word.start - segment_start + segment_offset`. Otherwise captions misalign after segment concat.
6. **Never cut inside a word.** Snap every cut edge to a word boundary from the transcript.
7. **Pad every cut edge.** Working window: 30–200ms. **This install transcribes with local Whisper, whose word timestamps drift more than Scribe's — assume 100–200ms rather than 50–100ms.** Start at the wide end and only tighten after checking a `timeline_view` at the actual cut. Tighter for fast-paced, looser for cinematic.
8. **Word-level ASR only.** Never SRT/phrase mode (loses sub-second gap data). Fillers are *editorial signal*, and this install biases Whisper toward transcribing them with a disfluent `initial_prompt` — but it cannot guarantee them. **Do not read "no filler in the transcript" as "no filler in the audio."** Check the waveform before calling a take clean.
9. **Cache transcripts per source.** Never re-transcribe unless the source file itself changed.
10. **Parallel sub-agents for multiple animations.** Never sequential. Spawn N at once via the `Agent` tool; total wall time ≈ slowest one.
11. **Strategy confirmation before execution.** Never touch the cut until the user has approved the plain-English plan.
12. **All session outputs in `<videos_dir>/edit/`.** Never write inside the `video-use/` project directory.
13. **When a visual segment is timed to a narration/audio track, its duration must be ≥ the audio's real, measured length** (`ffprobe -show_entries format=duration`) **— never a remembered, assumed, or target-script number.** A video segment shorter than its audio gets silently truncated by any `-shortest`-flagged mux (or an audio track that outruns its video just holds on a frozen last frame) — no error, no warning, just a cut-off sentence or a dead final frame. Before building or muxing anything duration-driven: `ffprobe` every source audio file fresh, build a table of real durations, and drive every downstream duration/timing decision from that table — never from a duration written down earlier in the session, even a few messages back. Mixing up two similar durations from memory (e.g. transposing two beats' lengths) is exactly how this fails, and it fails silently.
14. **When a generated animation's *internal* timeline is keyed to spoken narration** (a keyword reveal synced to when a word is actually said, a beat matched to a sentence boundary), **derive the reveal timestamps from the audio's actual silence/pause gaps** (`ffmpeg -af silencedetect=noise=-25dB:d=0.15 -f null -`), not from assumed even spacing across the clip's duration. A blind three-even-slices split reads as "close enough" until someone watches it against the real audio and the sync is visibly off.
15. **Clear a frame-output directory before regenerating it at a new duration/frame-count.** Re-running a PIL frame-sequence render into the same `frames/` dir without deleting old frames first leaves stale frames from the previous (often longer) render mixed in — `ffmpeg -i frame_%05d.png` happily encodes all of them, silently producing a video far longer than intended, no error thrown. `shutil.rmtree(frames_dir)` (or equivalent) before every re-render into that path.

**Also worth a listen, not just a look:** a TTS backend can leave a trailing artifact (breath noise, a glitch burst) *after* the real end of speech, separated by a natural pause — it reads as silence in a coarse duration check and only shows up as a `silencedetect` blip or an audible defect on playback. When a generated narration line sounds off at the tail, run `silencedetect` at a moderate threshold (~-20 to -25dB) over the raw generation and look for an isolated blip after the last real speech segment, rather than assuming the file is clean because it decoded without error.

**Writing the narration text itself is a separate skill from editing it — read `writing-for-tts.md`** (`wiki/Domains/engineering/writing-for-tts.md` in this vault) before scripting any TTS-driven narration for a Chatterbox-family engine, not just when something already sounds wrong. Failure modes caught late enough to be worth flagging here specifically because they're invisible until you listen for them: (1) a section title or standalone header fed to TTS as its own line, with no terminal punctuation, gets spoken but the engine often does not insert the pause before running into the next line — always append a period to a title/header in the TTS-input text (the on-screen/display text can stay unpunctuated); (2) a plain hyphen inside a compound adjective (`fitness-related`, `data-driven`) reads as an audible mid-word pause, not a joined word — strip it to a space in the TTS-input text before generating (again, leave the display text as-is); (3) sending a very short line (under ~3 words) to Chatterbox alone is unstable — it can hard-crash on a single word, or **hallucinate an extra word** onto a short quoted line (`"I'm lazy."` came back as `"Eureka, I'm lazy."`, `status: completed`, clean-decoding audio) — merge short lines into an adjacent line before synthesis, and gate completeness on a **band** (e.g. 0.93–1.12× the script's word count), not just a floor, or an insertion like this sails through undetected. All three are silent failures: the audio decodes fine and sounds *almost* right, which is exactly what makes them easy to ship unnoticed.

**A word-count completeness gate can itself hallucinate on the audio it's checking — a different bug from any of the above, and it fires on audio that's actually fine.** Whisper (the transcription step used to verify narration) can loop on a few hundred milliseconds of near-silent trailing artifact and repeat one word dozens of times — one case transcribed 58 repeats of the same word inside 0.42 seconds, physically impossible for real speech, inflating a two-sided gate's ratio to 137% on a section whose real narration was correct (confirmed against the word-level alignment: the last real line landed exactly on schedule). Before regenerating audio because a gate failed, sanity-check whether the flagged word count is even physically possible for the clip's duration — if not, the bug is in the transcription step, not the generation, and the fix is to collapse repeated-word runs (cap at ~3) before computing the ratio, not to burn more TTS compute re-rendering audio that was never broken.

**A Manim `Text()` mobject silently drops emoji glyphs** — no error, the character just doesn't render (confirmed 2026-08-26: Poppins/Pango produced a visible gap where an emoji should have been). If a slot calls for emoji (emphasis markers, reaction beats, decorative accents), don't fight the text renderer — rasterize the emoji separately and composite it as an `ImageMobject`. On macOS, native AppKit text drawing (`NSAttributedString` into an `NSImage`, saved as a transparent PNG via `pyobjc`) reliably renders full-color Apple emoji where Pillow's default build usually can't (no `raqm`/color-font support without a special compile). Cache the rendered PNG per (emoji, size) — it's a pure function of the two. One consequence: a stack/group container that mixes plain `VMobject` text with an `ImageMobject` emoji **must be a plain `Group`, not a `VGroup`** — `VGroup` rejects any non-`VMobject` child outright. **Two alignment traps make the emoji sit visibly low next to the text** (a real defect shipped in two lessons before it was caught): (1) the AppKit render draws the glyph using the emoji font's notional metrics, which carry a big descent, so the PNG keeps ~15–20% *uneven* transparent padding — **crop the saved PNG to its alpha bounding box** (`PIL Image.getbbox()`) so the `ImageMobject`'s box equals the visible glyph; (2) then position by **centering the icon's y on the first text line's centre** (`icon.set_y(text.get_top()[1] - line_h/2)`, `line_h` from a `Text("Ag")` probe), *not* top-align-plus-a-fudge-shift. With the PNG cropped, that centering is exact.

Everything else in this document is a worked example. Deviate whenever the material calls for it.

## Directory layout

The skill lives in `video-use/`. User footage lives wherever they put it. All session outputs go into `<videos_dir>/edit/`.

```
<videos_dir>/
├── <source files, untouched>
└── edit/
    ├── project.md               ← memory; appended every session
    ├── takes_packed.md          ← phrase-level transcripts, the LLM's primary reading view
    ├── edl.json                 ← cut decisions
    ├── transcripts/<name>.json  ← cached Scribe-shaped JSON (from local Whisper)
    ├── animations/slot_<id>/    ← per-animation source + render + reasoning
    ├── clips_graded/            ← per-segment extracts with grade + fades
    ├── master.srt               ← output-timeline subtitles
    ├── downloads/               ← yt-dlp outputs
    ├── verify/                  ← debug frames / timeline PNGs
    ├── preview.mp4
    └── final.mp4
```

## Setup

First-time install lives in `install.md` (clone, deps, ffmpeg, skill registration). Don't re-run it every session; on cold start just verify:

- **No API key is needed.** This install runs transcription **locally** — `helpers/transcribe.py` was rewritten to call Whisper and emit Scribe-shaped JSON, on a **pluggable backend** (mlx-whisper or openai-whisper, see below). **Never ask the user for an ElevenLabs key**, and never re-introduce a hosted-ASR call. If a transcript fails, the fix is a Whisper/ffmpeg fix, not a key.
- `python3 -c "import mlx_whisper"` (Apple Silicon default) or `python3 -c "import whisper"` (fallback) succeeds — whichever `--backend auto` will pick on this machine.
- `ffmpeg` + `ffprobe` on PATH.
- Python deps installed (`uv sync` or `pip install -e .` inside the repo).
- Node.js + npm available if the session needs HyperFrames or Remotion slots. HyperFrames currently requires Node.js 22+.
- `yt-dlp`, HyperFrames, Remotion, Manim installed only on first use.
- First-use animation setup happens inside the slot directory, never at the video-use repo root. HyperFrames can be invoked with `npx --yes hyperframes ...`; Remotion can be scaffolded with `npx create-video@latest` or installed as a project-local dependency before using its `remotion render` command.
- This skill vendors `skills/manim-video/`. Read its SKILL.md when building a Manim slot.

Helpers (`helpers/transcribe.py`, `helpers/render.py`, etc.) live alongside this SKILL.md. Resolve their paths relative to the directory containing this file — the skill is typically symlinked at `~/.claude/skills/video-use/` or `~/.codex/skills/video-use/`.

## Helpers

- **`transcribe.py <video>`** — single-file **local Whisper** call, output in Scribe's JSON shape. `--model` (default `small`; `turbo` is more accurate and slower), `--backend` (`auto`|`mlx`|`openai`, default `auto`), `--language en` to skip detection, `--device` (openai backend only). Cached. `--num-speakers` is accepted but inert — no diarization in either local backend.
- **`transcribe_batch.py <videos_dir>`** — sequential local transcription over a directory. Use for multi-take. Same `--backend` flag as `transcribe.py`. **Workers default to 1 on purpose**: local transcription is compute-bound and shares one model, so more workers only queue.
- **`pack_transcripts.py --edit-dir <dir>`** — `transcripts/*.json` → `takes_packed.md` (phrase-level, break on silence ≥ 0.5s).
- **`timeline_view.py <video> <start> <end>`** — filmstrip + waveform PNG. On-demand visual drill-down. **Not a scan tool** — use it at decision points, not constantly.
- **`render.py <edl.json> -o <out>`** — per-segment extract → concat → overlays (PTS-shifted) → subtitles LAST. `--preview` for 720p fast. `--build-subtitles` to generate master.srt inline.
- **`grade.py <in> -o <out>`** — ffmpeg filter chain grade. Presets + `--filter '<raw>'` for custom.

## Transcription backend (local Whisper — read before trusting a transcript)

Upstream shipped this repo on ElevenLabs Scribe. **This install replaced that with local Whisper**, keeping Scribe's exact JSON shape so `pack_transcripts.py`, `timeline_view.py`, and `render.py` are untouched. Transcripts carry `"_backend": "whisper-local-mlx"` or `"whisper-local-openai"` — check that field before assuming a cached transcript came from Scribe (or from the other local backend).

**Two local backends, picked automatically.** `--backend auto` (the default) uses **mlx-whisper** on Apple Silicon when it's installed — MLX runs on the GPU/ANE, not CPU-bound torch — and falls back to **openai-whisper** otherwise or when explicitly requested with `--backend openai`. Both emit byte-for-byte identical `pack_transcripts.py` output on the same audio (verified 2026-08-17, see below); the swap only changes speed. Adopted from comparing against `Moh4696/freecut`, a fork of upstream that made this same backend pluggable — the fork itself wasn't installed, this one idea from it was.

**What is unchanged:** word-level timestamps, `spacing` entries synthesized from inter-word gaps (so phrase grouping on silence works identically), per-source caching, the `{start, end, text, type, speaker_id}` contract.

**Three capabilities were lost. Plan around them rather than pretending they're there:**

| Lost | Effect on editing | Work around it by |
|---|---|---|
| **Speaker diarization** | Every token is `speaker_0`. The phrase grouper's "break on speaker change" rule never fires, so **two-person interviews pack as one run-on speaker.** | Splitting by content when you can hear the turn-taking, or filming each speaker to a separate source file — then filename *is* the speaker. |
| **Audio-event tags** | No `(laughter)`, `(applause)`, `(sigh)` entries. Reaction beats are invisible in `takes_packed.md`. | `timeline_view` on any suspicious gap — a laugh is obvious in the waveform and invisible in the text. |
| **Guaranteed verbatim fillers** | Whisper trims some "um"/"uh". Biased back with a disfluent `initial_prompt`, which works in testing but isn't a guarantee. | Never claiming a take was clean from the transcript alone. The gaps are still accurate even when the filler word isn't written. |

**Speed:** on a 12.4s fixture, mlx ran **3.1s warm** (~4× realtime) vs. openai-whisper's **6.7s** (~1.8× realtime) on the same CPU — mlx roughly **2.2× faster** on this machine, measured, not assumed. First mlx run per model also pays a one-time download from the mlx-community HF repos (~11s for `small`); cached after that. Budget transcription time in multi-take sessions regardless of backend and transcribe once — Hard Rule 9 matters more here than it did on a hosted API.

**Tuning:** `VIDEO_USE_WHISPER_BACKEND` (default `auto`), `VIDEO_USE_WHISPER_MODEL` (default `small`), `VIDEO_USE_WHISPER_DEVICE` (openai backend only, default `cpu`; `mps` is unreliable for openai-whisper — that unreliability is exactly why the mlx backend exists), `VIDEO_USE_WHISPER_VERBATIM=0` to drop the filler-preserving prompt.

For animations, create `<edit>/animations/slot_<id>/` with `Bash` and spawn a sub-agent via the `Agent` tool.

## The process

1. **Inventory.** `ffprobe` every source. `transcribe_batch.py` on the directory. `pack_transcripts.py` to produce `takes_packed.md`. Sample one or two `timeline_view`s for a visual first impression.
2. **Pre-scan for problems.** One pass over `takes_packed.md` to note verbal slips, obvious mis-speaks, or phrasings to avoid. Plain list, feed into the editor brief.
3. **Converse.** Describe what you see in plain English. Ask questions *shaped by the material*. Collect: content type, target length/aspect, aesthetic/brand direction, pacing feel, must-preserve moments, must-cut moments, animation and grade preferences, subtitle needs. Do not use a fixed checklist — the right questions are different every time.
4. **Propose strategy.** 4–8 sentences: shape, take choices, cut direction, animation plan, grade direction, subtitle style, length estimate. **Wait for confirmation.**
5. **Execute.** Produce `edl.json` via the editor sub-agent brief. Drill into `timeline_view` at ambiguous moments. Build animations in parallel sub-agents. Apply grade per-segment. Compose via `render.py`.
6. **Preview.** `render.py --preview`.
7. **Self-eval (before showing the user).** Run `timeline_view` on the **rendered output** (not the sources) at every cut boundary (±1.5s window). Check each image for:
   - Visual discontinuity / flash / jump at the cut
   - Waveform spike at the boundary (audio pop that slipped past the 30ms fade)
   - Subtitle hidden behind an overlay (Rule 1 violation)
   - Overlay misaligned or showing wrong frames (Rule 4 violation)

   Also sample: first 2s, last 2s, and 2–3 mid-points — check grade consistency, subtitle readability, overall coherence. Run `ffprobe` on the output to verify duration matches the EDL expectation.

   If anything fails: fix → re-render → re-eval. **Cap at 3 self-eval passes** — if issues remain after 3, flag them to the user rather than looping forever. Only present the preview once the self-eval passes.

   **For any TTS-generated narration, self-eval MUST also check what was actually SAID, not just word counts.** A user found five distinct content defects by ear (2026-08-27) in a video whose every section had already passed a two-sided word-count band check — the aggregate ratio hides a single wrong line when other lines run slightly long and absorb the deficit. Listening to the whole thing yourself before presenting it doesn't scale (the video itself is 5-10+ minutes), so this has to be mechanical. Four checks, and none of them substitutes for another:
   - **Per-line content fidelity.** Re-transcribe the final narration and, for each SCRIPT line, measure what fraction of that line's own words are actually found in the spoken audio (sequence-match script tokens against spoken tokens; a single matched token is enough to place the line in time, but the fraction is the correctness signal). A line under ~85% is either garbled ("Stop Wearing Your Old Failure Costumes." spoken as "One of the most year old failure costumes."), replaced with a nearby line's audio ("We're describing them more accurately." spoken as a verbatim repeat of the previous sentence), or fully dropped (a near-zero-duration window squeezed between two correctly-matched neighbours is the signature of a dropped line, not a fast one).
   - **Per-line insertion/stutter.** Content fidelity alone misses a duplicated PHRASE, because every real word is still technically present — "trains regularly, understands their" said twice still contains every script word, so a presence-only check reads 100%. Catch it by counting how many words were actually spoken inside that line's own time window and comparing to the line's script word count; a line running >1.2x its expected word density is a stutter, independent of whether every individual word matched.
   - **Single-word stutter.** The density check above still misses a *one-word* doubling ("…the same time. time. Those…") — +1 word is under every ratio/insertion floor and the word is in the script once. Scan the spoken transcript for adjacent same-token pairs with a sub-350 ms gap. **Transcribe this scan with `medium`, not `small`** — `small` both mis-hears words and hallucinates a lone doubling on longer files, so a `small`-based stutter hit must be re-checked against `medium` on the same audio before you believe it (one M1 L1 "stutter" was purely a `small` transcription artifact; the audio was clean). A genuine echo persists across models; fix it by regenerating (stochastic) or splicing.
   - **Rushed sentence boundaries.** Measure the gap between every sentence-ending `.`/`!`/`?` and the next word. Chatterbox sometimes swallows the pause a period is supposed to buy — a healthy full-stop gap in a given take runs a few hundred ms; anything under ~150ms reads as the narrator not breathing. Don't try to fix this by regenerating and hoping for a better take (prosody is stochastic and there's no lever to request "more pause here" — see `writing-for-tts.md`); splice in silence deterministically at the exact short-gap timestamp instead.
   - **Two-sided aggregate band** (kept from the generation-time check, e.g. 0.93–1.12× script word count) as a fast first pass, not a substitute for the per-line checks above.

   Run this pass on the FINAL narration used in the FINAL render, after any line-level fixes or splices — a fix applied to raw narration and never re-verified is exactly how a defect survives to the next build. Treat it as gating: don't present a TTS-narrated video to the user until every section clears it.
8. **Iterate + persist.** Natural-language feedback, re-plan, re-render. Never re-transcribe. Final render on confirmation. Append to `project.md`.

## Cut craft (techniques)

- **Audio-first.** Candidate cuts from word boundaries and silence gaps.
- **Preserve peaks.** Laughs, punchlines, emphasis beats. Extend past punchlines to include reactions — the laugh IS the beat.
- **Speaker handoffs** benefit from air between utterances. Common values: 400–600ms. Less for fast-paced, more for cinematic. Taste call.
- **Audio events as signals.** `(laughs)`, `(sighs)`, `(applause)` mark beats. Extend past them.
- **Silence gaps are cut candidates.** Silences ≥400ms are usually the cleanest. 150–400ms phrase boundaries are usable with a visual check. <150ms is unsafe (mid-phrase).
- **Example cut padding** (the launch video shipped with this): 50ms before the first kept word, 80ms after the last. Tighter for montage energy, looser for documentary. Stay in the 30–200ms working window (Hard Rule 7).
- **Never reason audio and video independently.** Every cut must work on both tracks.

## The packed transcript (primary reading view)

`pack_transcripts.py` reads all `transcripts/*.json` and produces one markdown file where each take is a list of phrase-level lines, each prefixed with its `[start-end]` time range. Phrases break on any silence ≥ 0.5s OR speaker change. This is the artifact the editor sub-agent reads to pick cuts — it gives word-boundary precision from text alone at 1/10 the tokens of raw JSON.

Example line:
```
## C0103  (duration: 43.0s, 8 phrases)
  [002.52-005.36] S0 Ninety percent of what a web agent does is completely wasted.
  [006.08-006.74] S0 We fixed this.
```

## Editor sub-agent brief (for multi-take selection)

When the task is "pick the best take of each beat across many clips," spawn a dedicated sub-agent with a brief shaped like this. The structure is load-bearing; the pitch-shape example is not.

```
You are editing a <type> video. Pick the best take of each beat and 
assemble them chronologically by beat, not by source clip order.

INPUTS:
  - takes_packed.md (time-annotated phrase-level transcripts of all takes)
  - Product/narrative context: <2 sentences from the user>
  - Speaker(s): <name, role, delivery style note>
  - Expected structure: <pick an archetype or invent one>
  - Verbal slips to avoid: <list from the pre-scan pass>
  - Target runtime: <seconds>

Common structural archetypes (pick, adapt, or invent):
  - Tech launch / demo:   HOOK → PROBLEM → SOLUTION → BENEFIT → EXAMPLE → CTA
  - Tutorial:             INTRO → SETUP → STEPS → GOTCHAS → RECAP
  - Interview:            (QUESTION → ANSWER → FOLLOWUP) repeat
  - Travel / event:       ARRIVAL → HIGHLIGHTS → QUIET MOMENTS → DEPARTURE
  - Documentary:          THESIS → EVIDENCE → COUNTERPOINT → CONCLUSION
  - Music / performance:  INTRO → VERSE → CHORUS → BRIDGE → OUTRO
  - Or invent your own.

RULES:
  - Start/end times must fall on word boundaries from the transcript.
  - Pad cut boundaries (working window 30–200ms).
  - Prefer silences ≥ 400ms as cut targets.
  - Unavoidable slips are kept if no better take exists. Note them in "reason".
  - If over budget, revise: drop a beat or trim tails. Report total and self-correct.

OUTPUT (JSON array, no prose):
  [{"source": "C0103", "start": 2.42, "end": 6.85, "beat": "HOOK",
    "quote": "...", "reason": "..."}, ...]

Return the final EDL and a one-line total runtime check.
```

## Color grade (when requested)

Your job is to **reason about the image**, not apply a preset. Look at a frame (via `timeline_view`), decide what's wrong, adjust one thing, look again.

Mental model is ASC CDL. Per channel: `out = (in * slope + offset) ** power`, then global saturation. `slope` → highlights, `offset` → shadows, `power` → midtones.

**Example filter chains** (`grade.py` has `--list-presets`; use them as starting points or mix your own):

- **`warm_cinematic`** — retro/technical, subtle teal/orange split, desaturated. Shipped in a real launch video. Safe for talking heads.
- **`neutral_punch`** — minimal corrective: contrast bump + gentle S-curve. No hue shifts.
- **`none`** — straight copy. Default when the user hasn't asked.

For anything else — portraiture, nature, product, music video, documentary — invent your own chain. `grade.py --filter '<raw ffmpeg>'` accepts any filter string.

Hard rules: apply **per-segment during extraction** (not post-concat, which re-encodes twice). Never go aggressive without testing skin tones.

## Subtitles (when requested)

Subtitles have three dimensions worth reasoning about: **chunking** (1/2/3/sentence per line), **case** (UPPER/Title/Natural), and **placement** (margin from bottom). The right combo depends on content.

**Worked styles** — pick, adapt, or invent:

**`bold-overlay`** — short-form tech launch, fast-paced social. 2-word chunks, UPPERCASE, break on punctuation, Helvetica 18 Bold, white-on-outline, `MarginV=35`. `render.py` ships with this as `SUB_FORCE_STYLE`.

```
FontName=Helvetica,FontSize=18,Bold=1,
PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BackColour=&H00000000,
BorderStyle=1,Outline=2,Shadow=0,
Alignment=2,MarginV=35
```

**`natural-sentence`** (if you invent this mode) — narrative, documentary, education. 4–7 word chunks, sentence case, break on natural pauses, `MarginV=60–80`, larger font for readability, slightly wider max-width. No shipped force_style — design one if you need it.

Invent a third style if neither fits. Hard rules: subtitles LAST (Rule 1), output-timeline offsets (Rule 5).

## Animations (when requested)

Animations match the content and the brand. **Get the palette, font, and visual language from the conversation** — never assume a default. If the user hasn't told you, propose a palette in the strategy phase and wait for confirmation before building anything.

**Tool options:**

Pick the engine per animation slot. Do not default to Remotion just because the animation is web-adjacent.

- **HyperFrames** — Browser-native HTML/CSS/GSAP video compositions: product UI motion, website-to-video or mockup-to-video captures, kinetic typography, landing-page/storyboard promos, data-driven UI states, transparent WebM overlays, and clips that need deterministic frame capture plus HyperFrames lint/validate/render checks. Best when the animation should be authored and verified like a web composition instead of a React component tree.
- **Remotion** — React/CSS compositions with component state, reusable React primitives, or an existing Remotion brand system. Best when the user specifically asks for React/Remotion or when React composition is the simpler authoring model.
- **Manim** — formal diagrams, state machines, equation derivations, graph morphs. Read `skills/manim-video/SKILL.md` and its references for depth.
- **PIL + PNG sequence + ffmpeg** — simple overlay cards: counters, typewriter text, single bar reveals, progressive draws. Fast to iterate, any aesthetic you want. The launch video used this.

For HyperFrames slots, scaffold the slot inside `edit/animations/slot_<id>/` with `npx --yes hyperframes init . --example blank --non-interactive --skip-skills`, build the HTML composition there, run the HyperFrames checks that fit the slot (`lint`, `validate`, and a draft render when practical), then produce the final overlay video with `npx --yes hyperframes render . -o render.mp4` or `--format webm -o render.webm` when alpha is required. Point the EDL overlay `file` at the actual rendered path.

For Remotion slots, keep the Remotion project isolated inside the same slot directory, scaffold with `npx create-video@latest` or install Remotion locally there, render the composition to `render.mp4` with the project-local `remotion render` command, and verify duration and dimensions with `ffprobe`.

None is mandatory. Invent hybrids if useful (e.g., PIL background with a HyperFrames or Remotion layer on top).

**Duration rules of thumb, context-dependent:**

- **Sync-to-narration explanations.** A viewer needs to parse the content at 1×. Rough floor 3s, typical 5–7s for simple cards, 8–14s for complex diagrams. The launch video shipped at 5–7s per simple card.
- **Beat-synced accents** (music video, fast montage). 0.5–2s is fine — they're visual accents, not information. The "readable at 1×" rule becomes *"recognizable at 1×"*, not *"fully parseable."*
- **Hold the final frame ≥ 1s** before the cut (universal).
- **Over voiceover:** total duration ≥ `narration_length + 1s` (universal).
- **Never parallel-reveal independent elements** — the eye can't track two new things at once. One thing, pause, next thing.

**Animation payoff timing (rule for sync-to-narration):** get the payoff word's timestamp. Start the overlay `reveal_duration` seconds earlier so the landing frame coincides with the spoken payoff word. Without this sync the animation feels disconnected.

**Easing** (universal — never `linear`, it looks robotic):

```python
def ease_out_cubic(t):    return 1 - (1 - t) ** 3
def ease_in_out_cubic(t):
    if t < 0.5: return 4 * t ** 3
    return 1 - (-2 * t + 2) ** 3 / 2
```

`ease_out_cubic` for single reveals (slow landing). `ease_in_out_cubic` for continuous draws.

**Typing text anchor trick:** center on the FULL string's width, not the partial-string width — otherwise text slides left during reveal.

**Text/Manim engines don't wrap on their own — a long line overflows the frame or a chip/card sideways, silently.** `Text()` (Manim), and most PIL/HyperFrames text draws, render one line unless you insert the newlines yourself. Two symptoms this produces if unhandled: (1) a long line clipped off both edges of the frame, (2) shrinking a long line down to fit — which makes every line on screen a different font size and reads as unpolished, since it's usually applied inconsistently across lines of different lengths. Fix both by **wrapping the string yourself** (e.g. Python `textwrap.wrap(text, width=N)` → join with `\n`) at one fixed font size, never by rescaling. `N` (characters per row) is font/size/frame-specific — measure it for your actual font+size+safe-width combo rather than assuming a number; **~45 chars/row was the measured cap for Poppins body text at font_size 34 inside a ~1.6-unit-margin card** on a 14.2-unit-wide frame in one project — a reusable *data point* to sanity-check against, not a constant to hardcode elsewhere. When any on-screen text element (title, card, chip, subtitle) is driven by real content of unknown/variable length rather than a fixed short label, check the longest string in your actual dataset against the frame *before* rendering everything — a smoke test on one element beats discovering the clip on line 200 of a rendered video.

**Example palette** (the launch video — one aesthetic among infinite):
- Background `(10, 10, 10)` near-black
- Accent `#FF5A00` / `(255, 90, 0)` orange
- Labels `(110, 110, 110)` dim gray
- Font: Menlo Bold at `/System/Library/Fonts/Menlo.ttc` (index 1)
- ≤ 2 accent colors, ~40% empty space, minimal chrome
- Result: terminal / retro tech feel

This is one style. If the brand is warm and serif, use that. If it's colorful and playful, use that. If the user handed you a style guide, follow it. If they didn't, propose one and confirm.

**Parallel sub-agent brief** — each animation is one sub-agent spawned via the `Agent` tool. Each prompt is self-contained (sub-agents have no parent context). Include:

1. One-sentence goal: *"Build ONE animation: [spec]. Nothing else."*
2. Absolute output path (`<edit>/animations/slot_<id>/render.mp4`)
3. Exact technical spec: resolution, fps, codec, pix_fmt, CRF, duration
4. Style palette as concrete values (RGB tuples, hex, or reference to a design system)
5. Font path with index
6. Frame-by-frame timeline (what happens when, with easing)
7. Anti-list ("no chrome, no extras, no titles unless specified")
8. Code pattern reference (copy helpers inline, don't import across slots)
9. Deliverable checklist (script, render, verify duration via ffprobe, report)
10. **"Do not ask questions. If anything is ambiguous, pick the most obvious interpretation and proceed."**

One sub-agent = one file (unique filenames, parallel agents don't overwrite each other).

## Narrated lesson videos (script → TTS → word-synced Manim, no footage)

A recurring job that is **not** footage editing: turn a written course lesson (or any
script) into a narrated explainer where every on-screen line appears at the moment it
is spoken. No filming. Narration is the spine; Manim scenes follow it. Done ≥3 times
(Chiron welcome script; "Built By How You Live" M1 L2 then L1).

**Do not reverse-engineer this from a finished `final.mp4`.** The pipeline is a
committed, reusable engine plus one small config per lesson:

```
<videos_dir>/edit/
  lesson-narration/     ← the engine, lesson-agnostic (split, generate, fix_gaps,
                          align, scenes, build + brand/qa/emoji helpers). Never put
                          lesson data here. Has its own README.md + lesson.template.py.
  <lesson-id>/          ← one hermetic lesson: lesson.py (config) + raw.md + its own
                          narration/ transcripts/ media/ alignment.json final.mp4
```

Each stage is run **from inside the lesson dir** so `import lesson` picks up that
lesson's config:

```
cd <edit>/<lesson-id>
python3 ../lesson-narration/split.py      # raw.md -> narration/*.txt, *.emphasis.json (rides **bold**), manifest.json
python3 ../lesson-narration/generate.py   # Voicebox TTS (Jomerv2/Chatterbox); escalating chunks + per-line content QA
python3 ../lesson-narration/fix_gaps.py   # splice silence into <150ms sentence-boundary gaps — BEFORE the final align
python3 ../lesson-narration/align.py      # local-Whisper word timestamps -> alignment.json (one real start/end per line)
python3 ../lesson-narration/build.py      # full QA gate -> Manim (missing scenes only) -> mux (30ms fades, apad) -> lossless concat
```

**Scene model** (`scenes.py`, `brand.py`): per section — Bebas Neue title card →
parks as a UL header → Poppins body lines stack in (newest primary, up to ~4 prior
dimmed to `OP_CONTEXT`), each revealed against `renderer.time` (never a running
clock — it drifts) ~0.15s before its spoken word. Emphasis-flagged body lines get one
natively-rasterized emoji (Manim silently drops emoji glyphs — see Hard Rules).
**The palette is the argument:** `WARM_CORAL` = an "old" framing (vague/unrealistic
goal, old identity label, wrong question); every reframe resolves to `SLATE_BLUE`;
neutral example quotes are `ASH_GRAY`. What counts as "old" vs "new" is per-lesson —
lead-in cue lists (`OLD_CUES`/`NEW_CUES`/`NEW_LINE_CUES`/`UNATTRIBUTED_QUOTE`) live in
`lesson.py`, not the engine.

**`lesson.py` carries:** `SLUGS`, `BOUNDS` (1-indexed section-start lines in `raw.md`
+ EOF+1 sentinel), `PROFILE`, the cue lists, `EMPHASIS_EMOJI_MAP`, and any
`KNOWN_FALSE_POSITIVES` for the QA gate. Start from `lesson.template.py`.

**Chatterbox input length — the reliability cliff** (measured across the M1 L2 + L1
builds; `_legacy/gen_v2.log` / `gen_v3.log`). The dominant TTS failure is a
**silently dropped contiguous run of lines** (`ratio` falls to 0.55–0.87, a span of
lines transcribes as zero-match), and it scales with how much text is in one
`/generate` call:

| words in one call | behaviour |
|---|---|
| **≤ ~60** | passes first try. Every chunk that verified first-try in the M1 L2 run was ≤ 66 w |
| ~90–120 | rerolls, sometimes several — m1l1 kept dropping/duplicating lines at a **121 w** chunk |
| ~170–210 | 1–3 rerolls on a whole-section attempt |
| ~230–280 | **almost always exhausts all 4 retries**, then falls back to chunks anyway. 245 w failed 4/4 on two separate runs; 277 w scraped through on attempt 3 |
| < ~10 (a line alone) | separate instability — hard-crash or a hallucinated prepended word |

List-heavy sections (many short quoted lines) drop worse than flowing prose at the
same word count. **Keep every call small.** `generate.py` enforces it:
`WHOLE_MAX_WORDS = 90` skips the whole-section attempt above that; the chunker caps at
`CHUNK_MAX_WORDS = 55` **and** `CHUNK_MAX_LINES = 4` (a first cut at 168 / 110 wasn't
enough — halved after m1l1), and folds a trailing < 10 w chunk back into its
neighbour. Also **author `raw.md` sections at ≲ 120 words** so more of them still take
the (faster) whole path. Don't reach for a hosted TTS to dodge this; shorten the
input.

**Gotchas** (all silent failures — full list in `lesson-narration/README.md`):
`fix_gaps` before the final `align`; QA is per-line not per-section (TTS garbles or
substitutes single lines and still reports `completed`); `build.py` re-runs the whole
QA gate so a hand-spliced wav can't sneak through; only missing
`media/videos/scenes/1080p60/S0N.mp4` are re-rendered; rewrite numbered lists in
`raw.md` as sentences (TTS reads "1. 2. 3." aloud); an ASR-flaky short line
(`"…Lesson 2."` → "lesson two", 0.83 match) should be added to `lesson.py`
`KNOWN_FALSE_POSITIVES` — both `generate.py` and `build.py` honour it, and
`generate.py`'s last-resort line pass keeps the best take rather than aborting the
run. **Number-word compounds** (`"20-minute"`, `"six-month"`) are one script
token but Whisper writes two (`"20 minute"`), costing ~0.17 off `match_frac` and
failing the gate on every such line — the windowed adjudicator can't clear it
either. `qa._toks` splits `"20minute"→["20","minute"]` AND collapses any run of
number-ish tokens (digits or number-words) to one `#num` sentinel on both
sides — so `"Level 1"`≡`"level one"` and `"Seven thousand"`≡`"7,000"` too. No
per-line allowlist needed for any number-representation mismatch.

**Single-word stutters** (`"…at the same time. time. Those…"`) are a TTS defect that
**every content-fidelity signal misses** — the word is in the script once (match_frac
1.00), it's +1 word (under the insertion floor of 3, inside the band), and
`dedupe_hallucination_runs` only collapses runs > 3. `qa.find_stutter_dups` (adjacent
same-token, gap < 350 ms) is a hard-fail in `generate.py` and `build.py`. §01's
`"time. time."` was real (an ~80 ms echo); regenerating the section cleared it.

**FULL-FILE Whisper transcription fabricates at EVERY model size** — each model a
different way, worst around short punchy lines and fast function words. One M1 L1
build hit all three:
- `small` **hallucinated** a lone word-doubling (`"understanding understanding"`)
- `medium` **elided** fast unstressed words from its transcript (`"they're"`, `"get"`)
- `large-v3` on the full file **also hallucinated** a doubling (`"Try. Try."`)

Every one was resolved by transcribing a **narrow 3–4 s window** around the suspect
spot. So `build.py`'s gate is **windowed two-tier**:
1. Run every signal on a `medium` full transcript (`QA_MODEL`, cached
   `transcripts/<slug>.qa.json`).
2. For each flagged line/stutter, clip its ±`QA_WIN_PAD` (1.8 s) window and
   re-transcribe *just that* with `large-v3` (cached `…​.win_<t0>_<t1>.json`); keep the
   flag only if the window still shows it.
3. **Loop guard:** `large-v3` loops on a short/quiet clip (`"LEARN LEARN LEARN…"`) — a
   clip with any word repeated > 5× or > 4 words/s is treated as *inconclusive* (clears
   the flag, doesn't ABORT). Never burn a re-render on a malfunctioning adjudicator.
4. **Band-ratio recheck:** the aggregate word-count band runs on the `medium`
   transcript and is *not* windowed — and `medium` can drop a whole phrase from its
   transcript (§07's entire reworded template line vanished, ratio 0.91, audio
   complete per `large-v3`). If the band is the *only* thing still failing, recompute
   it on a full `large-v3` transcript (`…​.adjfull.json`) and use that — a real drop
   still reads low there; `large-v3`'s own hallucinations only inflate.

`align.py` still uses `small` for scene timing (its per-word gaps are fine). `rm
transcripts/<slug>.{qa,win_*}.json` when you regenerate a section. Apply the same
window discipline to the step-7 self-eval by hand.

## Output spec

Match the source unless the user asked for something specific. Common targets: `1920×1080@24` cinematic, `1920×1080@30` screen content, `1080×1920@30` vertical social, `3840×2160@24` 4K cinema, `1080×1080@30` square. `render.py` defaults the scale to 1080p from any source; pass `--filter` or edit the extract command for other targets. Worth asking the user which delivery format matters.

## EDL format

```json
{
  "version": 1,
  "sources": {"C0103": "/abs/path/C0103.MP4", "C0108": "/abs/path/C0108.MP4"},
  "ranges": [
    {"source": "C0103", "start": 2.42, "end": 6.85,
     "beat": "HOOK", "quote": "...", "reason": "Cleanest delivery, stops before slip at 38.46."},
    {"source": "C0108", "start": 14.30, "end": 28.90,
     "beat": "SOLUTION", "quote": "...", "reason": "Only take without the false start."}
  ],
  "grade": "warm_cinematic",
  "overlays": [
    {"file": "edit/animations/slot_1/render.mp4", "start_in_output": 0.0, "duration": 5.0}
  ],
  "subtitles": "edit/master.srt",
  "total_duration_s": 87.4
}
```

`grade` is a preset name or raw ffmpeg filter. `overlays` are rendered animation clips. `subtitles` is optional and applied LAST.

## Memory — `project.md`

Append one section per session at `<edit>/project.md`:

```markdown
## Session N — YYYY-MM-DD

**Strategy:** one paragraph describing the approach
**Decisions:** take choices, cuts, grades, animations + why
**Reasoning log:** one-line rationale for non-obvious decisions
**Outstanding:** deferred items
```

On startup, read `project.md` if it exists and summarize the last session in one sentence before asking whether to continue.

## Anti-patterns

Things that consistently fail regardless of style:

- **Hierarchical pre-computed codec formats** with USABILITY / tone tags / shot layers. Over-engineering. Derive from the transcript at decision time.
- **Hand-tuned moment-scoring functions.** The LLM picks better than any heuristic you'll write.
- **Whisper SRT / phrase-level output.** Loses sub-second gap data. Always word-level.
- ~~**Running Whisper locally on CPU.** Slow and it normalizes fillers. Use hosted Scribe.~~ **Overridden deliberately in this install — this is now the backend.** Upstream's objection is real and unrefuted for the openai/CPU path specifically (~1.1× realtime on `small`/CPU) and it *does* trim fillers unless prompted. It was accepted anyway, for a local-only, key-free, zero-cost pipeline. ~~**2026-08-17 update:**~~ the CPU-slowness half of the objection no longer applies on Apple Silicon — `--backend auto` now defaults to mlx-whisper (GPU/ANE, not CPU-bound torch), measured ~2.2× faster than the openai path on the same machine. The filler-trimming tradeoff is unchanged; it's a Whisper-model property, not a backend-speed property. **Do not "fix" either by reaching for a hosted API.** Mitigate within the local backend instead: `--model turbo` for accuracy, wider cut padding for timestamp drift, and the waveform for anything the transcript won't tell you. See *Transcription backend* below for exactly what was given up.
- **Burning subtitles into base before compositing overlays.** Overlays hide them. (Hard Rule 1.)
- **Single-pass filtergraph when you have overlays.** Double re-encodes. Use per-segment extract → concat.
- **Linear animation easing.** Looks robotic. Always cubic.
- **Hard audio cuts at segment boundaries.** Audible pops. (Hard Rule 3.)
- **Typing text centered on the partial string.** Text slides left as it grows.
- **Sequential sub-agents for multiple animations.** Always parallel.
- **Editing before confirming the strategy.** Never.
- **Re-transcribing cached sources.** Immutable outputs of immutable inputs.
- **Assuming what kind of video it is.** Look first, ask second, edit last.
