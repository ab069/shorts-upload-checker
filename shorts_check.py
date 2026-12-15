"""Read-only preflight for a local MP4 and its SRT caption file."""
import argparse
from decimal import Decimal, InvalidOperation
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
        cues = cue_times(srt.read_text(encoding="utf-8-sig"))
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
