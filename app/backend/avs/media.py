"""Media inspection and previews with FFmpeg. Nothing here loads a media file into memory."""

from __future__ import annotations

import json
import mimetypes
import shutil
import subprocess
from pathlib import Path

KINDS = {
    "image": {"png", "jpg", "jpeg", "webp", "gif", "avif", "bmp", "svg", "tif", "tiff"},
    "audio": {"wav", "mp3", "m4a", "aac", "flac", "ogg", "opus"},
    "video": {"mp4", "webm", "mov", "mkv", "m4v", "avi"},
    "document": {"md", "txt", "pdf", "srt", "vtt", "ass", "docx", "rtf", "log"},
    "data": {"json", "jsonl", "csv", "tsv", "yaml", "yml", "toml", "xml"},
    "code": {"py", "ts", "tsx", "js", "jsx", "mjs", "css", "html", "sh", "sql", "glsl"},
}
_BY_EXTENSION = {ext: kind for kind, exts in KINDS.items() for ext in exts}
TEXT_KINDS = {"document", "data", "code"}
NOT_TEXT = {"pdf", "docx"}
VIDEO_CODECS = {"h264", "vp8", "vp9", "av1"}
AUDIO_CODECS = {"aac", "mp3", "opus", "vorbis", "flac"}


def kind_of(path: str) -> str:
    return _BY_EXTENSION.get(Path(path).suffix.lower().lstrip("."), "other")


def mime_of(path: str) -> str:
    known = {".md": "text/markdown", ".jsonl": "application/x-ndjson", ".m4a": "audio/mp4", ".mkv": "video/x-matroska"}
    suffix = Path(path).suffix.lower()
    return known.get(suffix) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def is_text(path: str) -> bool:
    return kind_of(path) in TEXT_KINDS and Path(path).suffix.lower().lstrip(".") not in NOT_TEXT


def available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _rate(value: str | None) -> float | None:
    top, _, bottom = (value or "").partition("/")
    a, b = _number(top), _number(bottom or "1")
    return round(a / b, 3) if a and b else None


def aspect_name(width: int, height: int) -> str:
    for name, ratio in {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1, "4:5": 4 / 5, "4:3": 4 / 3, "21:9": 21 / 9}.items():
        if abs(width / height - ratio) / ratio < 0.02:
            return name
    return f"{width / height:.2f}:1"


def probe(path: Path) -> dict | None:
    """Facts about a media file, or None when FFmpeg cannot read it (for example, while it is being written)."""
    if not shutil.which("ffprobe"):
        return None
    try:
        done = subprocess.run(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
            capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
        )  # fmt: skip
        data = json.loads(done.stdout or b"{}") if done.returncode == 0 else {}
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None
    streams = data.get("streams") or []
    if not streams:
        return None
    facts: dict = {"container": data["format"].get("format_name", "")}
    if (duration := _number(data["format"].get("duration"))) is not None:
        facts["duration"] = round(duration, 3)
    if (bitrate := _number(data["format"].get("bit_rate"))) is not None:
        facts["bitrate"] = int(bitrate)
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video and video.get("width") and video.get("height"):
        width, height = video["width"], video["height"]
        rotation = next((d["rotation"] for d in video.get("side_data_list", []) if "rotation" in d), 0)
        if int(rotation) % 180:
            width, height = height, width
        facts |= {
            "width": width,
            "height": height,
            "aspect": aspect_name(width, height),
            "fps": _rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")),
            "video_codec": video.get("codec_name"),
            "pixel_format": video.get("pix_fmt"),
        }
    if audio:
        facts |= {
            "audio_codec": audio.get("codec_name"),
            "sample_rate": int(audio.get("sample_rate") or 0) or None,
            "channels": audio.get("channels"),
        }
    return facts


def browser_problem(path: str, facts: dict) -> str | None:
    """Why a browser would probably not play this video, or None."""
    if Path(path).suffix.lower() not in {".mp4", ".webm", ".m4v"}:
        return "The container is not MP4 or WebM."
    if facts.get("video_codec") not in VIDEO_CODECS:
        return f"The video codec {facts.get('video_codec')} is not supported by browsers."
    if facts["video_codec"] == "h264" and facts.get("pixel_format") not in {"yuv420p", "yuvj420p"}:
        return f"The pixel format {facts.get('pixel_format')} is not supported by browsers."
    if facts.get("audio_codec") and facts["audio_codec"] not in AUDIO_CODECS:
        return f"The audio codec {facts['audio_codec']} is not supported by browsers."
    return None


def thumbnail(source: Path, target: Path, kind: str, facts: dict | None) -> bool:
    """A small JPEG for images and videos, or a waveform PNG for audio."""
    if not shutil.which("ffmpeg"):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.stem}.part{target.suffix}")
    limits = ["-nostdin", "-v", "error", "-y", "-threads", "2"]
    if kind == "audio":
        arguments = [*limits, "-i", str(source), "-filter_complex",
                     "aformat=channel_layouts=mono,showwavespic=s=480x120:colors=#8b95a5", "-frames:v", "1"]  # fmt: skip
    else:
        seek = ["-ss", f"{min((facts or {}).get('duration', 0) * 0.2, 20):.2f}"] if kind == "video" else []
        arguments = [*limits, *seek, "-i", str(source), "-frames:v", "1",
                     "-vf", "scale='min(640,iw)':'min(640,ih)':force_original_aspect_ratio=decrease", "-q:v", "4"]  # fmt: skip
    try:
        done = subprocess.run(["ffmpeg", *arguments, str(temporary)], capture_output=True, timeout=60)
        if done.returncode == 0 and temporary.is_file() and temporary.stat().st_size:
            temporary.replace(target)
            return True
    except (subprocess.TimeoutExpired, OSError):
        pass
    temporary.unlink(missing_ok=True)
    return False
