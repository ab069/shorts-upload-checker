# Shorts Upload Checker (v0)

Check a local MP4 and its SRT before manually uploading a Short or Reel. The
checker never modifies files, needs no account or API key, and does not upload.

## Windows quickstart

1. Install Python 3 (3.10 or later recommended) and FFmpeg from
   [its download page](https://ffmpeg.org/download.html). Make sure the FFmpeg
   build contains **ffprobe.exe** and its bin folder is on PATH. In PowerShell,
   check `py --version` and `ffprobe -version`. If ffprobe is not on PATH,
   pass `--ffprobe "C:\path\to\ffprobe.exe"` to the checker instead.
2. Extract the ZIP and open PowerShell in the extracted folder.
3. Run:

   ~~~powershell
   py .\shorts_check.py "C:\Videos\clip.mp4" "C:\Videos\clip.srt"
   ~~~

   Add `--json` for machine-readable results. Add `--check-silence` to scan the
   local audio stream with FFmpeg and flag caption cues that overlap silence. On
   macOS/Linux use `python3 shorts_check.py ./clip.mp4 ./clip.srt`.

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

## Agent Skill (`SKILL.md`)

This repository includes [`SKILL.md`](./SKILL.md) so coding agents can run the
checker, explain the first silent-caption warning, and recheck a separate
corrected copy without modifying source media.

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

## Tests

Run `py -m unittest -v` on Windows, or `python3 -m unittest -v` elsewhere.
CLI tests generate their own tiny videos and require both ffmpeg and ffprobe;
unit tests need only Python. Nothing from your personal clips is bundled.
