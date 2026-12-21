"""Join turn WAVs and encode the result. Standard library only, plus ffmpeg."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import wave


class AudioError(Exception):
    pass


def wav_info(path: str):
    try:
        with wave.open(path, "rb") as handle:
            return {
                "channels": handle.getnchannels(),
                "rate": handle.getframerate(),
                "width": handle.getsampwidth(),
                "frames": handle.getnframes(),
            }
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI as a message
        raise AudioError(f"مش قادر أقرا الملف الصوتي: {os.path.basename(path)} ({exc})") from exc


def duration_seconds(path: str) -> float:
    info = wav_info(path)
    return info["frames"] / float(info["rate"] or 1)


def join_wavs(paths, gap_seconds: float, out_path: str) -> dict:
    """Concatenate mono/stereo PCM WAVs with silence between them."""
    paths = [p for p in paths if p and os.path.exists(p)]
    if not paths:
        raise AudioError("مفيش ملفات صوتية أتجمع.")
    first = wav_info(paths[0])
    channels, rate, width = first["channels"], first["rate"], first["width"]
    silence_frames = int(round(gap_seconds * rate)) if gap_seconds > 0 else 0
    silence = b"\x00" * (silence_frames * channels * width)
    written = 0
    with wave.open(out_path, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        for index, path in enumerate(paths):
            info = wav_info(path)
            if (info["channels"], info["rate"], info["width"]) != (channels, rate, width):
                raise AudioError(
                    "الملفات الصوتية مش بنفس المعدل أو القنوات، مش هينفع أضمها: "
                    f"{os.path.basename(path)}"
                )
            with wave.open(path, "rb") as src:
                out.writeframes(src.readframes(src.getnframes()))
            written += info["frames"]
            if silence and index < len(paths) - 1:
                out.writeframes(silence)
                written += silence_frames
    return {"rate": rate, "frames": written, "seconds": written / float(rate or 1)}


def find_ffmpeg() -> str:
    for candidate in (shutil.which("ffmpeg"), "/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if candidate and os.path.exists(candidate):
            return candidate
    raise AudioError("ffmpeg مش موجود على الجهاز، من غيره مش هقدر أطلع mp3.")


def to_mp3(wav_path: str, mp3_path: str, bitrate: str = "192k", title: str = "") -> dict:
    ffmpeg = find_ffmpeg()
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", wav_path,
        "-ar", "44100",
        "-codec:a", "libmp3lame",
        "-b:a", bitrate,
    ]
    if title:
        command += ["-metadata", f"title={title}"]
    command.append(mp3_path)
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise AudioError(f"ffmpeg فشل: {(result.stderr or '').strip()[:400]}")
    return probe_audio(mp3_path)


def probe_audio(path: str) -> dict:
    ffprobe = shutil.which("ffprobe") or "/usr/bin/ffprobe"
    if not os.path.exists(ffprobe):
        return {"path": path, "size": os.path.getsize(path)}
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AudioError(f"ffprobe فشل: {(result.stderr or '').strip()[:300]}")
    data = json.loads(result.stdout or "{}")
    stream = (data.get("streams") or [{}])[0]
    fmt = data.get("format") or {}
    return {
        "path": path,
        "size": os.path.getsize(path),
        "codec": stream.get("codec_name"),
        "rate": int(stream.get("sample_rate") or 0),
        "bit_rate": int(stream.get("bit_rate") or fmt.get("bit_rate") or 0),
        "seconds": float(fmt.get("duration") or 0.0),
    }
