"""Read-only preflight for a local MP4 and its SRT caption file."""
import argparse
from decimal import Decimal, InvalidOperation
import html
import json
from pathlib import Path
import re
import subprocess
import sys

TIME = r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})"
CUE = re.compile(r"^" + TIME + r"\s*-->\s*" + TIME + r"(?:\s+.+)?$")
SILENCE_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
SILENCE_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
TARGET = Decimal(9) / 16
ASPECT_TOLERANCE = Decimal("0.01")
CAPTION_TOLERANCE = Decimal("0.001")
DEFAULT_SILENCE_DB = Decimal("-35")
DEFAULT_MIN_SILENCE = Decimal("0.5")
DEFAULT_MIN_OVERLAP = Decimal("0.5")


def cue_times(content):
    """Return (cue number, start, end) for each SubRip block."""
    cues = []
    blocks = re.split(r"\n[ \t]*\n", content.strip())
    for i, block in enumerate(blocks, 1):
        lines = block.strip().splitlines()
        if len(lines) < 3 or not lines[0].strip().isascii() or not lines[0].strip().isdigit():
            raise ValueError(f"SRT block {i} needs a cue number, timing line, and text.")
        number = lines[0].strip()
        timing = CUE.fullmatch(lines[1].strip())
        if not timing:
            raise ValueError(f"SRT cue {number} has an invalid timing line.")

        def seconds(parts):
            h, m, s, ms = map(int, parts)
            return Decimal(h * 3600 + m * 60 + s) + Decimal(ms) / 1000

        start = seconds(timing.groups()[:4])
        end = seconds(timing.groups()[4:])
        if end <= start:
            raise ValueError(f"SRT cue {number} must end after it starts.")
        cues.append((number, start, end))
    return cues


def decimal_value(raw):
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def actual_ratio(video):
    width, height = video.get("width") or 0, video.get("height") or 0
    if width <= 0 or height <= 0:
        raise ValueError("The video dimensions are unavailable.")
    ratio = Decimal(width) / height
    sar = video.get("sample_aspect_ratio") or ""
    a, _, b = sar.partition(":")
    a, b = decimal_value(a), decimal_value(b)
    if a and b and a > 0 and b > 0:
        ratio *= a / b
    rotations = (entry.get("rotation") for entry in (video.get("side_data_list") or []))
    rotation = next((r for r in rotations if r is not None), None)
    if rotation is None:
        rotation = (video.get("tags") or {}).get("rotate", 0)
    rotation = decimal_value(rotation)
    if rotation is None or rotation % 90 != 0:
        raise ValueError("Cannot check the aspect ratio with this rotation metadata.")
    return 1 / ratio if rotation % 180 != 0 else ratio


def evaluate(metadata, cues):
    streams = metadata.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    if video is None:
        raise ValueError("No video stream found.")
    duration = decimal_value(video.get("duration"))
    if duration is None or duration <= 0:
        duration = decimal_value((metadata.get("format") or {}).get("duration"))
    if duration is None or duration <= 0:
        raise ValueError("No positive video or container duration was reported.")
    ratio = actual_ratio(video)
    issues = []
    if not any(s.get("codec_type") == "audio" for s in streams):
        issues.append({"code": "missing_audio", "message": "The MP4 has no audio stream."})
    if abs(ratio - TARGET) / TARGET > ASPECT_TOLERANCE:
        issues.append({"code": "wrong_aspect", "message": f"Display aspect {ratio:.3f}:1 is not 9:16."})
    for number, _, end in cues:
        if end - duration > CAPTION_TOLERANCE:
            issues.append({"code": "caption_past_end",
                           "message": f"Cue {number} ends at {end:.3f}s; video ends at {duration:.3f}s."})
    return {"status": "fail" if issues else "pass", "duration_seconds": float(duration),
            "display_aspect": round(float(ratio), 5), "cues": len(cues), "issues": issues}


def parse_silence_intervals(log_text, duration=None):
    """Parse FFmpeg silencedetect log output into merged (start, end) Decimal pairs."""
    raw_intervals = []
    open_start = None
    limit = decimal_value(duration) if duration is not None else None
    for line in log_text.splitlines():
        start_match = SILENCE_START.search(line)
        if start_match:
            val = decimal_value(start_match.group(1))
            if val is not None:
                open_start = max(Decimal(0), val)
        end_match = SILENCE_END.search(line)
        if end_match and open_start is not None:
            end_val = decimal_value(end_match.group(1))
            if end_val is not None:
                if limit is not None:
                    end_val = min(end_val, limit)
                if end_val > open_start:
                    raw_intervals.append((open_start, end_val))
            open_start = None
    if open_start is not None and limit is not None and limit > open_start:
        raw_intervals.append((open_start, limit))
    if not raw_intervals:
        return []
    raw_intervals.sort()
    merged = [raw_intervals[0]]
    for start, end in raw_intervals[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def find_silent_cues(cues, silence_intervals, min_overlap=DEFAULT_MIN_OVERLAP):
    """Return review warnings for caption cues overlapping silent intervals."""
    warnings = []
    for number, cue_start, cue_end in cues:
        cue_duration = cue_end - cue_start
        overlaps = []
        total_overlap = Decimal(0)
        for s_start, s_end in silence_intervals:
            if s_end <= cue_start:
                continue
            if s_start >= cue_end:
                break
            o_start = max(cue_start, s_start)
            o_end = min(cue_end, s_end)
            if o_end > o_start:
                overlaps.append((o_start, o_end))
                total_overlap += o_end - o_start
        if total_overlap >= min_overlap:
            first_start = overlaps[0][0]
            last_end = overlaps[-1][1]
            ratio = float(total_overlap / cue_duration) if cue_duration > 0 else 0.0
            warnings.append({
                "code": "caption_overlaps_silence",
                "severity": "review",
                "cue": number,
                "cue_start": round(float(cue_start), 3),
                "cue_end": round(float(cue_end), 3),
                "silence_start": round(float(first_start), 3),
                "silence_end": round(float(last_end), 3),
                "overlap_seconds": round(float(total_overlap), 3),
                "overlap_ratio": round(ratio, 3),
                "message": (
                    f"Review · Cue {number} ({cue_start:.2f}s–{cue_end:.2f}s) overlaps silence "
                    f"for {total_overlap:.2f}s ({first_start:.2f}s–{last_end:.2f}s)."
                ),
            })
    return warnings


def detect_silence(exe, path, duration, silence_db=DEFAULT_SILENCE_DB,
                   min_silence=DEFAULT_MIN_SILENCE):
    """Run local FFmpeg silencedetect and return merged (start, end) Decimal intervals."""
    af = f"silencedetect=noise={silence_db}dB:d={min_silence}"
    try:
        result = subprocess.run(
            [exe, "-hide_banner", "-nostats", "-i", str(path), "-af", af, "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, check=False,
        )
    except FileNotFoundError as error:
        raise ValueError(
            "ffmpeg was not found. Add FFmpeg's bin folder to PATH or pass --ffmpeg."
        ) from error
    if result.returncode:
        raise ValueError(f"ffmpeg could not scan audio silence: {result.stderr.strip()}")
    return parse_silence_intervals(result.stderr, duration=duration)


def cue_texts(content):
    """Return a dict mapping cue number to its raw text lines."""
    texts = {}
    blocks = re.split(r"\n[ \t]*\n", content.strip())
    for block in blocks:
        lines = block.strip().splitlines()
        if len(lines) >= 3 and lines[0].strip().isascii() and lines[0].strip().isdigit():
            texts[lines[0].strip()] = " ".join(line.strip() for line in lines[2:])
    return texts


def render_html_report(report, cues, caption_map=None):
    """Render a self-contained, offline HTML review report with clickable timestamps.

    Personal file paths and footage are never embedded. Caption text is omitted
    unless caption_map is explicitly provided, and all text is HTML-escaped.
    """
    status = report.get("status", "pass")
    duration = float(report.get("duration_seconds") or 0.0)
    safe_duration = duration if duration > 0 else 1.0
    issues = report.get("issues") or []
    warnings = report.get("warnings") or []
    silences = report.get("silence_intervals") or []
    badge_colors = {"pass": "#16a34a", "review": "#d97706", "fail": "#dc2626"}
    badge_bg = badge_colors.get(status, "#475569")

    silence_bars = []
    for seg in silences:
        left = max(0.0, min(100.0, (float(seg["start"]) / safe_duration) * 100.0))
        width = max(0.8, min(100.0 - left, (float(seg["duration"]) / safe_duration) * 100.0))
        label = html.escape(f"Silence {seg['start']:.2f}s–{seg['end']:.2f}s", quote=True)
        silence_bars.append(
            f'<button class="seg seg-silence" style="left:{left:.2f}%;width:{width:.2f}%" '
            f'data-seek="{seg["start"]:.3f}" title="{label}" aria-label="{label}"></button>'
        )

    cue_bars = []
    flagged_cues = {w["cue"] for w in warnings}
    for number, start, end in cues:
        s_val, e_val = float(start), float(end)
        left = max(0.0, min(100.0, (s_val / safe_duration) * 100.0))
        width = max(0.8, min(100.0 - left, ((e_val - s_val) / safe_duration) * 100.0))
        cls = "seg seg-warn" if number in flagged_cues else "seg seg-cue"
        label = html.escape(f"Cue {number}: {s_val:.2f}s–{e_val:.2f}s", quote=True)
        cue_bars.append(
            f'<button class="{cls}" style="left:{left:.2f}%;width:{width:.2f}%" '
            f'data-seek="{s_val:.3f}" title="{label}" aria-label="{label}"></button>'
        )

    issue_items = "".join(
        f'<li class="item item-fail">{html.escape(item["message"])}</li>'
        for item in issues
    ) or '<li class="muted">No hard preflight errors.</li>'

    warning_items = []
    for w in warnings:
        seek = float(w["silence_start"])
        cap_html = ""
        if caption_map and w["cue"] in caption_map:
            cap_html = f'<div class="cap-text">“{html.escape(caption_map[w["cue"]])}”</div>'
        warning_items.append(
            f'<li class="item item-warn">'
            f'<div class="item-row"><span>{html.escape(w["message"])}</span>'
            f'<button class="jump" data-seek="{seek:.3f}">Jump to {seek:.2f}s</button></div>'
            f'{cap_html}</li>'
        )
    warning_html = "".join(warning_items) or '<li class="muted">No silence-overlap warnings.</li>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shorts Upload Checker · Local Review Report</title>
<style>
  :root {{ color-scheme: dark; --bg:#0f172a; --card:#1e293b; --text:#f8fafc; --muted:#94a3b8; --border:#334155; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); line-height:1.5; }}
  main {{ max-width:860px; margin:2rem auto; padding:0 1rem 3rem; }}
  header {{ display:flex; align-items:center; justify-content:space-between; gap:1rem; flex-wrap:wrap; margin-bottom:1.5rem; }}
  .badge {{ background:{badge_bg}; color:#fff; font-weight:700; padding:.3rem .8rem; border-radius:999px; text-transform:uppercase; font-size:.85rem; letter-spacing:.05em; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:1.25rem; margin-bottom:1.25rem; }}
  .meta {{ display:flex; gap:1.5rem; flex-wrap:wrap; color:var(--muted); font-size:.92rem; }}
  .timeline {{ position:relative; height:36px; background:#0b1220; border:1px solid var(--border); border-radius:8px; margin:.75rem 0; overflow:hidden; }}
  .seg {{ position:absolute; border:0; padding:0; cursor:pointer; border-radius:3px; }}
  .seg-cue {{ top:4px; height:12px; background:#38bdf8; opacity:.65; }}
  .seg-warn {{ top:4px; height:12px; background:#f59e0b; }}
  .seg-silence {{ bottom:4px; height:12px; background:#ef4444; opacity:.85; }}
  ul {{ list-style:none; padding:0; margin:.5rem 0 0; display:flex; flex-direction:column; gap:.6rem; }}
  .item {{ padding:.75rem .9rem; border-radius:8px; border:1px solid var(--border); background:#0b1220; }}
  .item-fail {{ border-left:4px solid #dc2626; }}
  .item-warn {{ border-left:4px solid #f59e0b; }}
  .item-row {{ display:flex; justify-content:space-between; align-items:center; gap:.75rem; flex-wrap:wrap; }}
  .jump {{ background:#2563eb; color:#fff; border:0; border-radius:6px; padding:.35rem .7rem; font-size:.85rem; cursor:pointer; font-weight:600; }}
  .jump:hover {{ background:#1d4ed8; }}
  .cap-text {{ margin-top:.4rem; color:var(--muted); font-size:.9rem; }}
  .muted {{ color:var(--muted); font-size:.92rem; }}
  video {{ width:100%; max-height:420px; background:#000; border-radius:8px; margin-top:.75rem; display:none; }}
  .picker {{ display:flex; align-items:center; gap:.75rem; flex-wrap:wrap; }}
</style>
</head>
<body>
<main>
  <header>
    <div>
      <h1 style="margin:0;font-size:1.35rem;">Shorts Upload Checker · Review Report</h1>
      <div class="meta">
        <span>Duration: {duration:.2f}s</span>
        <span>Display aspect: {float(report.get("display_aspect") or 0):.4f}:1</span>
        <span>Captions: {int(report.get("cues") or 0)} cue(s)</span>
      </div>
    </div>
    <span class="badge">{html.escape(status)}</span>
  </header>

  <section class="card">
    <h2 style="margin:0 0 .5rem;font-size:1.05rem;">Local Preview (Optional · Stays on Your Device)</h2>
    <div class="picker">
      <input type="file" id="clipPicker" accept="video/mp4">
      <span id="playerStatus" class="muted">Select your local MP4 to jump directly to flagged timestamps.</span>
    </div>
    <video id="preview" controls playsinline></video>
  </section>

  <section class="card">
    <h2 style="margin:0 0 .25rem;font-size:1.05rem;">Timeline (0.00s – {duration:.2f}s)</h2>
    <div class="muted">Top row: captions (blue = ok, amber = overlaps silence). Bottom row: detected silence (red). Click any block to seek.</div>
    <div class="timeline">{"".join(cue_bars)}{"".join(silence_bars)}</div>
  </section>

  <section class="card">
    <h2 style="margin:0 0 .25rem;font-size:1.05rem;">Review Warnings</h2>
    <ul>{warning_html}</ul>
    <p class="muted" style="margin:.75rem 0 0;">Note: silence detection cannot judge deliberate pauses or detect missing narration under background music. Always listen before uploading.</p>
  </section>

  <section class="card">
    <h2 style="margin:0 0 .25rem;font-size:1.05rem;">Preflight Issues</h2>
    <ul>{issue_items}</ul>
  </section>
</main>
<script>
(() => {{
  const picker = document.getElementById("clipPicker");
  const video = document.getElementById("preview");
  const statusEl = document.getElementById("playerStatus");
  let activeUrl = null;
  picker.addEventListener("change", () => {{
    const file = picker.files && picker.files[0];
    if (!file) return;
    if (activeUrl) URL.revokeObjectURL(activeUrl);
    activeUrl = URL.createObjectURL(file);
    video.src = activeUrl;
    video.style.display = "block";
    statusEl.textContent = "Loaded locally. Click any timestamp button to jump.";
  }});
  document.addEventListener("click", (ev) => {{
    const btn = ev.target.closest("[data-seek]");
    if (!btn) return;
    const t = parseFloat(btn.getAttribute("data-seek"));
    if (!Number.isFinite(t)) return;
    if (!video.src) {{
      statusEl.textContent = "Load your local MP4 above first to jump to " + t.toFixed(2) + "s.";
      return;
    }}
    video.currentTime = t;
    video.play().catch(() => {{}});
  }});
}})();
</script>
</body>
</html>
"""


def probe(exe, path):
    try:
        result = subprocess.run(
            [exe, "-v", "error", "-show_format", "-show_streams", "-of", "json", "-i", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, check=False,
        )
    except FileNotFoundError as error:
        raise ValueError(
            "ffprobe was not found. Add FFmpeg's bin folder to PATH or pass --ffprobe."
        ) from error
    if result.returncode:
        raise ValueError(f"ffprobe could not read the video: {result.stderr.strip()}")
    return json.loads(result.stdout)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("video", type=Path, help="path to a local MP4")
    p.add_argument("captions", type=Path, help="path to a local UTF-8 SRT")
    p.add_argument("--json", action="store_true", help="print machine-readable results")
    p.add_argument("--ffprobe", default="ffprobe", help="ffprobe executable or full path")
    p.add_argument("--check-silence", action="store_true",
                   help="scan local audio with FFmpeg and flag captions overlapping silence")
    p.add_argument("--ffmpeg", default="ffmpeg", help="ffmpeg executable or full path")
    p.add_argument("--silence-db", default=str(DEFAULT_SILENCE_DB),
                   help="silence threshold in dB (default: -35)")
    p.add_argument("--min-silence", default=str(DEFAULT_MIN_SILENCE),
                   help="minimum silence duration in seconds for FFmpeg (default: 0.5)")
    p.add_argument("--min-overlap", default=str(DEFAULT_MIN_OVERLAP),
                   help="minimum caption/silence overlap in seconds to warn (default: 0.5)")
    p.add_argument("--report", type=Path, default=None,
                   help="write a self-contained local HTML review report to this path")
    p.add_argument("--include-captions", action="store_true",
                   help="include HTML-escaped caption text inside the --report HTML (redacted by default)")
    args = p.parse_args(argv)
    try:
        video = args.video.resolve(strict=True)
        srt = args.captions.resolve(strict=True)
        if not video.is_file() or video.suffix.lower() != ".mp4":
            raise ValueError("The video path must point to a local .mp4 file.")
        if not srt.is_file() or srt.suffix.lower() != ".srt":
            raise ValueError("The caption path must point to a local .srt file.")
        silence_db = decimal_value(args.silence_db)
        min_silence = decimal_value(args.min_silence)
        min_overlap = decimal_value(args.min_overlap)
        if args.check_silence:
            if silence_db is None or silence_db > 0:
                raise ValueError("--silence-db must be a finite number <= 0.")
            if min_silence is None or min_silence <= 0:
                raise ValueError("--min-silence must be a finite number > 0.")
            if min_overlap is None or min_overlap <= 0:
                raise ValueError("--min-overlap must be a finite number > 0.")
        metadata = probe(args.ffprobe, video)
        srt_text = srt.read_text(encoding="utf-8-sig")
        cues = cue_times(srt_text)
        report = evaluate(metadata, cues)
        if args.check_silence:
            has_audio = not any(i["code"] == "missing_audio" for i in report["issues"])
            if has_audio:
                intervals = detect_silence(
                    args.ffmpeg, video, Decimal(str(report["duration_seconds"])),
                    silence_db=silence_db, min_silence=min_silence,
                )
                warnings = find_silent_cues(cues, intervals, min_overlap=min_overlap)
            else:
                intervals = []
                warnings = []
            report["silence_intervals"] = [
                {"start": round(float(s), 3), "end": round(float(e), 3),
                 "duration": round(float(e - s), 3)}
                for s, e in intervals
            ]
            report["warnings"] = warnings
            if not report["issues"] and warnings:
                report["status"] = "review"
        if args.report is not None:
            cap_map = cue_texts(srt_text) if args.include_captions else None
            html_doc = render_html_report(report, cues, caption_map=cap_map)
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(html_doc, encoding="utf-8")
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        problem = str(error)
        if isinstance(error, FileNotFoundError) and error.filename == args.ffprobe:
            problem = "ffprobe was not found. Add FFmpeg's bin folder to PATH or pass --ffprobe."
        elif isinstance(error, FileNotFoundError) and error.filename == args.ffmpeg:
            problem = "ffmpeg was not found. Add FFmpeg's bin folder to PATH or pass --ffmpeg."
        if args.json:
            print(json.dumps({"status": "error", "message": problem}))
        else:
            print(f"ERROR: {problem}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    elif report["issues"]:
        print("FAIL")
        for issue in report["issues"]:
            print(f"- {issue['message']}")
    elif report.get("warnings"):
        print("REVIEW")
        for warning in report["warnings"]:
            print(f"- {warning['message']}")
        print("Note: listen to flagged timestamps; silence detection cannot judge deliberate pauses or speech under music.")
    else:
        print(f"PASS: audio stream present, 9:16 display, {report['cues']} caption cue(s) in bounds.")
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
