# Post-Render Integration Recipes

Drop `shorts-upload-checker` right after your render command so every exported 9:16 Short is checked for silent captions before you upload it.

## 1. HyperFrames (Node / `package.json`)

After `hyperframes render` outputs `out/short.mp4` and your caption step writes `out/short.srt`, chain the preflight:

```json
{
  "scripts": {
    "render:short": "hyperframes render && uvx --from git+https://github.com/ab069/shorts-upload-checker shorts-upload-checker out/short.mp4 out/short.srt --check-silence --report out/review.html"
  }
}
```

Open `out/review.html` in your browser, pick `out/short.mp4`, and click any flagged timestamp to verify muted lines before publishing.

## 2. Remotion (`npx remotion render`)

```bash
npx remotion render MyShort out/short.mp4 && \
  uvx --from git+https://github.com/ab069/shorts-upload-checker \
  shorts-upload-checker out/short.mp4 out/short.srt --check-silence --report out/review.html
```

## 3. Windows PowerShell Post-Render Helper

```powershell
# Run after any FFmpeg, CapCut, or AI-editor export
shorts-upload-checker ".\out\short.mp4" ".\out\short.srt" --check-silence --report ".\out\review.html"
if ($LASTEXITCODE -eq 0 -and (Test-Path ".\out\review.html")) {
    Start-Process ".\out\review.html"
}
```

## 4. Machine-Readable JSON for AI Agents & Pipelines

```bash
shorts-upload-checker out/short.mp4 out/short.srt --check-silence --json
```

- Exit `0` + `"status": "pass"` → ready to publish.
- Exit `0` + `"status": "review"` → inspect `warnings[]` (each includes `cue`, `cue_start`, `cue_end`, `silence_start`, `silence_end`, `overlap_seconds`).
- Exit `1` + `"status": "fail"` → hard preflight error (`missing_audio`, `wrong_aspect`, or `caption_past_end`).
- Exit `2` + `"status": "error"` → bad input path, malformed SRT, or missing `ffmpeg`/`ffprobe`.
