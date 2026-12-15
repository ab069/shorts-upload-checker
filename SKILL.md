---
name: shorts-upload-checker
description: Local FFmpeg preflight for vertical 9:16 MP4 Shorts/Reels and their SRT captions. Checks aspect ratio, audio presence, caption bounds, and captions overlapping silent audio intervals, and optionally generates a clickable offline HTML review report.
---

# Shorts Upload Checker Skill

Use this skill when the user wants to preflight a rendered vertical MP4 video and its `.srt` caption file before publishing to YouTube Shorts, Instagram Reels, or TikTok.

## Rules
- **Read-only on source media:** Never overwrite or modify the user's original MP4 or SRT files. Any proposed fix must write to a separate copy (e.g., `clip_fixed.mp4`).
- **Local only:** Requires only Python 3.10+ and FFmpeg/ffprobe on the local machine. No API keys, no uploads, no telemetry.
- **Honest limitations:** Silence detection catches muted/missing audio under captions, but cannot judge deliberate pauses or detect missing speech under background music. Always frame silence findings as **review warnings**, not automatic failures.

## Workflow

1. **Run the preflight check with silence detection and JSON output:**
   - Windows (PowerShell):
     ```powershell
     py shorts_check.py "<path\to\clip.mp4>" "<path\to\clip.srt>" --check-silence --json
     ```
   - macOS / Linux:
     ```bash
     python3 shorts_check.py "<path/to/clip.mp4>" "<path/to/clip.srt>" --check-silence --json
     ```
   - To also generate an offline clickable timeline report for human review:
     ```powershell
     py shorts_check.py "<path\to\clip.mp4>" "<path\to\clip.srt>" --check-silence --report review.html
     ```
     *(Caption text is redacted in `review.html` by default; pass `--include-captions` only if the user wants caption text inside their local report.)*

2. **Interpret the JSON result:**
   - `status: "error"` (exit `2`): Missing `ffmpeg`/`ffprobe`, invalid file path, or malformed SRT. Explain the exact error and fix command.
   - `status: "fail"` (exit `1`): Hard preflight issue in `issues` (`missing_audio`, `wrong_aspect`, or `caption_past_end`). Report the exact cue or stream problem.
   - `status: "review"` (exit `0`): Hard checks passed, but one or more cues in `warnings` overlap detected silence (`caption_overlaps_silence`).
   - `status: "pass"` (exit `0`): All checks passed with no silence overlaps.

3. **Explain the first warning clearly:**
   - Quote the cue number, start/end timestamp, and overlap duration (e.g., *"Cue 3 from 6.50s to 9.50s overlaps silence for 3.00s"*).
   - Tell the user how to verify it (open `review.html`, load their local MP4 in the picker, and click `Jump to 6.50s`).

4. **If the user asks to fix a muted line or timing issue:**
   - Propose the minimal FFmpeg or SRT fix targeting a **new output file** (never overwrite the original).
   - Re-run `shorts_check.py` on the new copy and confirm the warning disappears.
