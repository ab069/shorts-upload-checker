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

   Add `--json` for machine-readable results. On macOS/Linux use
   `python3 shorts_check.py ./clip.mp4 ./clip.srt`.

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
