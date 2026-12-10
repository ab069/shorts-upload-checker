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
TARGET = Decimal(9) / 16
ASPECT_TOLERANCE = Decimal("0.01")
CAPTION_TOLERANCE = Decimal("0.001")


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


def probe(exe, path):
    result = subprocess.run(
        [exe, "-v", "error", "-show_format", "-show_streams", "-of", "json", "-i", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False,
    )
    if result.returncode:
        raise ValueError(f"ffprobe could not read the video: {result.stderr.strip()}")
    return json.loads(result.stdout)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("video", type=Path, help="path to a local MP4")
    p.add_argument("captions", type=Path, help="path to a local UTF-8 SRT")
    p.add_argument("--json", action="store_true", help="print machine-readable results")
    p.add_argument("--ffprobe", default="ffprobe", help="ffprobe executable or full path")
    args = p.parse_args(argv)
    try:
        video = args.video.resolve(strict=True)
        srt = args.captions.resolve(strict=True)
        if not video.is_file() or video.suffix.lower() != ".mp4":
            raise ValueError("The video path must point to a local .mp4 file.")
        if not srt.is_file() or srt.suffix.lower() != ".srt":
            raise ValueError("The caption path must point to a local .srt file.")
        report = evaluate(probe(args.ffprobe, video), cue_times(srt.read_text(encoding="utf-8-sig")))
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        problem = str(error)
        if isinstance(error, FileNotFoundError) and error.filename == args.ffprobe:
            problem = "ffprobe was not found. Add FFmpeg's bin folder to PATH or pass --ffprobe."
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
    else:
        print(f"PASS: audio stream present, 9:16 display, {report['cues']} caption cue(s) in bounds.")
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
