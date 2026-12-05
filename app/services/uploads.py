"""Uploaded screenshot/video handling with ffmpeg frame extraction.

Uploaded bytes are converted to frames in a short-lived work directory and then
written to the configured object/local storage. The DB only stores the upload id
and metadata; workers can materialise frames from storage on any instance.
"""

from __future__ import annotations

import json
import mimetypes
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from ..storage import Storage, upload_key, upload_prefix

UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")

IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpg"),
)
VIDEO_MAGIC = (
    (b"\x1aE\xdf\xa3", "webm"),
)
MAX_FRAMES = 5
MAX_VIDEO_SECONDS = 120


class UploadError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def detect_kind(data: bytes, filename: str) -> str:
    if any(data.startswith(magic) for magic, _ in IMAGE_MAGIC):
        return "image"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image"
    if len(data) > 12 and data[4:8] == b"ftyp":
        return "video"
    if any(data.startswith(magic) for magic, _ in VIDEO_MAGIC):
        return "video"
    suffix = Path(filename or "").suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        raise UploadError("UPLOAD_INVALID", "The file content does not match an image format.")
    if suffix in {".mp4", ".webm", ".mov"}:
        raise UploadError("UPLOAD_INVALID", "The file content does not match a video format.")
    raise UploadError("UPLOAD_TYPE_UNSUPPORTED", "Use a PNG/JPG/WebP screenshot or an MP4/WebM video.")


def _extract_frames(video: Path, frames_dir: Path, ffmpeg: str) -> list[Path]:
    binary = shutil.which(ffmpeg) or shutil.which("ffmpeg")
    if not binary:
        raise UploadError("FFMPEG_UNAVAILABLE", "Video frame extraction is not available on this host.")
    frames_dir.mkdir(parents=True, exist_ok=True)
    output = frames_dir / "frame-%02d.jpg"
    command = [
        binary,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        str(video),
        "-t",
        str(MAX_VIDEO_SECONDS),
        "-vf",
        "fps=1/2,scale='min(1280,iw)':-2",
        "-frames:v",
        str(MAX_FRAMES),
        "-y",
        str(output),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise UploadError("UPLOAD_VIDEO_TIMEOUT", "Frame extraction took too long.") from exc
    if completed.returncode != 0:
        raise UploadError("UPLOAD_VIDEO_INVALID", "The video could not be decoded.")
    frames = sorted(frames_dir.glob("frame-*.jpg"))
    if not frames:
        raise UploadError("UPLOAD_NO_FRAMES", "No frames could be extracted from the video.")
    return frames


def save_upload(
    *,
    data: bytes,
    filename: str,
    storage: Storage,
    ffmpeg: str,
    language: str,
    work_dir: Path,
) -> dict[str, object]:
    kind = detect_kind(data, filename)
    upload_id = uuid.uuid4().hex
    temp_dir = work_dir / "uploads" / upload_id
    frames_dir = temp_dir / "frames"
    temp_dir.mkdir(parents=True, exist_ok=True)
    try:
        if kind == "image":
            if data.startswith(b"\x89PNG"):
                suffix = ".png"
            elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                suffix = ".webp"
            else:
                suffix = ".jpg"
        else:
            suffix = ".webm" if data.startswith(b"\x1aE\xdf\xa3") else ".mp4"
        source = temp_dir / f"source{suffix}"
        source.write_bytes(data)
        if kind == "image":
            frames_dir.mkdir(parents=True, exist_ok=True)
            frame = frames_dir / f"frame-01{suffix}"
            shutil.copyfile(source, frame)
            frames = [frame]
        else:
            frames = _extract_frames(source, frames_dir, ffmpeg)

        source_key = upload_key(upload_id, source.name)
        storage.put_bytes(source_key, data, mimetypes.guess_type(source.name)[0] or "application/octet-stream")
        frame_keys = []
        for frame in frames:
            key = upload_key(upload_id, "frames", frame.name)
            storage.put_bytes(
                key,
                frame.read_bytes(),
                mimetypes.guess_type(frame.name)[0] or "image/jpeg",
            )
            frame_keys.append(key)
        metadata = {
            "uploadId": upload_id,
            "kind": kind,
            "language": language,
            "frames": [path.name for path in frames],
            "frameKeys": frame_keys,
            "sourceKey": source_key,
            "sourceName": Path(filename or "upload").name[:120],
        }
        storage.put_bytes(
            upload_key(upload_id, "metadata.json"),
            json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"),
            "application/json",
        )
        return metadata
    except Exception:
        try:
            storage.delete_prefix(upload_prefix(upload_id))
        except Exception:
            pass
        raise
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def load_upload(storage: Storage, upload_id: str) -> dict[str, object] | None:
    if not UPLOAD_ID_RE.fullmatch(upload_id or ""):
        return None
    raw = storage.get_bytes(upload_key(upload_id, "metadata.json"))
    if raw is None:
        return None
    try:
        metadata = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    frame_keys = metadata.get("frameKeys") or []
    if not frame_keys:
        frame_keys = [
            upload_key(upload_id, "frames", Path(str(name)).name)
            for name in metadata.get("frames") or []
            if str(name).strip()
        ]
    metadata["frameKeys"] = frame_keys
    return metadata


def materialize_upload(storage: Storage, metadata: dict[str, object], work_dir: Path) -> list[Path]:
    upload_id = str(metadata.get("uploadId") or "")
    frame_keys = list(metadata.get("frameKeys") or [])
    target_dir = work_dir / "uploads" / upload_id / "frames"
    target_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for key in frame_keys:
        data = storage.get_bytes(str(key))
        if data is None:
            continue
        name = Path(str(key)).name
        target = target_dir / name
        target.write_bytes(data)
        paths.append(target)
    return paths
