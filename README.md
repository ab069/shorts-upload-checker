# Shorts Upload Checker

> Your video has an audio track. Why is the punchline silent? Drop in an MP4 and its `.srt` captions—find the exact second to review before publishing.

![Shorts Upload Checker 12-second demo](docs/demo.gif)

Local, read-only FFmpeg preflight for vertical 9:16 MP4 Shorts/Reels and their
UTF-8 `.srt` caption files. Never modifies media, needs no account or API key,
and never uploads anything.

## Quickstart

Install Python 3.10+ and FFmpeg (with `ffmpeg` and `ffprobe` on `PATH`).

**Option A — Run directly from GitHub (`uvx` or `pipx`):**

~~~powershell
uvx --from git+https://github.com/ab069/shorts-upload-checker shorts-upload-checker clip.mp4 clip.srt --check-silence --report review.html
~~~

**Option B — Run locally from a clone:**

~~~powershell
py .\shorts_check.py "C:\Videos\clip.mp4" "C:\Videos\clip.srt" --check-silence --report review.html
~~~

Add `--json` for machine-readable results. On macOS/Linux use `python3 shorts_check.py ./clip.mp4 ./clip.srt`.
If `ffprobe` or `ffmpeg` is not on `PATH`, pass `--ffprobe` / `--ffmpeg`.

## Optional silence check (`--check-silence`)

Passing `--check-silence` runs FFmpeg `silencedetect` locally and flags any SRT
caption cue that overlaps a silent interval by at least `--min-overlap` seconds
(default `0.5s`, threshold `-35dB`, minimum silence `0.5s`):

~~~powershell
py .\shorts_check.py "C:\Videos\clip.mp4" "C:\Videos\clip.srt" --check-silence
~~~

Silent-caption findings are reported as **review warnings** (`status: "review"`
in JSON) and preserve exit code `0` by default. Silence detection cannot
distinguish deliberate pauses or detect missing narration under background
music; always listen to flagged timestamps before publishing.

## Local clickable review report (`--report`)

Generate a self-contained, offline HTML report with a visual timeline and
clickable timestamps:

~~~powershell
py .\shorts_check.py "C:\Videos\clip.mp4" "C:\Videos\clip.srt" --check-silence --report review.html
~~~

Open `review.html` in any browser and use the local file picker to load your
MP4—nothing is uploaded, no personal file paths are embedded, and caption text
is omitted by default (pass `--include-captions` to include HTML-escaped
caption text locally).

## Agent Skill (`SKILL.md`) & CI Recipes

- **Agent Skill:** [`SKILL.md`](./SKILL.md) lets coding agents run the checker,
  explain the first silent-caption warning, and recheck a separate corrected
  copy without modifying source media.
- **Post-render & CI recipes:** See
  [`examples/post-render-recipes.md`](./examples/post-render-recipes.md)
  (HyperFrames, Remotion, PowerShell) and
  [`examples/github-actions-preflight.yml`](./examples/github-actions-preflight.yml).

## What passes

- The file has an audio stream. This does not mean the stream is audible or
  mixed well; listen before posting.
- The primary picture displays at 9:16, within 1% relative tolerance for
  export rounding. Pixel aspect ratio and 90-degree rotation are considered.
- Caption cues end within the video duration (1 ms boundary tolerance).
  Container duration is used only as a fallback when video duration is absent.

This expects a UTF-8 SRT with numbered cues, timing lines, and text. It does not
check caption readability, sync by ear, platform overlays, licensing, or
platform eligibility. Preview the video yourself before uploading.

Exit codes: **0** passed; **1** completed and found issues;
**2** bad input, unavailable metadata, or ffprobe failure.

## Edge cases & known limitations

| Scenario | Behavior with `--check-silence` | Notes |
|---|---|---|
| Muted voiceover line (≥ 0.5s) | `REVIEW` warning (`caption_overlaps_silence`) | Reports exact cue, timestamp, and overlap |
| Completely silent audio track | `REVIEW` warning on all overlapping cues | Distinguished from `missing_audio` |
| Brief intentional pause (< 0.5s) | `PASS` (ignored) | Configurable via `--min-silence` / `--min-overlap` |
| Partial overlap / cue near end | `REVIEW` warning when overlap ≥ `--min-overlap` | Trailing silence closed at video duration |
| Background music under missing speech | **Not detected** (`PASS`) | Continuous music above `--silence-db` masks absent speech |
| Multiple audio streams | Scans primary default audio stream | Secondary tracks are not scanned separately |

## Tests

Run `py -m unittest -v` on Windows, or `python3 -m unittest -v` elsewhere.
CLI tests generate their own tiny videos and require both ffmpeg and ffprobe;
unit tests need only Python. Nothing from your personal clips is bundled.
