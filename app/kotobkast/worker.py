#!/usr/bin/env python3
"""Worker process for the pip/venv route.

Runs inside the Python environment that has VoiceTut-TTS installed, so the GUI
never imports torch itself. Speaks JSON lines on stdin/stdout; anything else
goes to stderr.

  -> {"cmd": "probe", "model": "..."}     <- {"ev": "speakers", ...}      (fast, no model load)
  -> {"cmd": "load"}                      <- {"ev": "ready", ...}         (loads the model)
  -> {"cmd": "say", "id": 3, "text": "...", "speaker": "Sarah", "out": "/tmp/3.wav"}
                                          <- {"ev": "progress", "id": 3, "chars_done": 220, ...}
                                          <- {"ev": "turn_done", "id": 3, "seconds": 18.4}
  -> {"cmd": "quit"}
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import wave

SR_DEFAULT = 24000


def send(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def log(message):
    sys.stderr.write(str(message) + "\n")
    sys.stderr.flush()


def gpu_hint():
    """GPU name without touching CUDA.

    Calling torch.cuda.is_available() creates a CUDA context and holds VRAM for
    the life of the process. The probe must not do that: this worker can sit
    around while the app is idle, and on a 6 GB card that memory is not spare.
    nvidia-smi answers the same question for free.
    """
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=3,
        )
        if result.returncode == 0 and (result.stdout or "").strip():
            return (result.stdout or "").strip().splitlines()[0]
    except Exception as exc:  # noqa: BLE001 - no driver, no nvidia-smi
        log(f"gpu hint unavailable: {exc}")
    return ""


def find_references(model_path):
    local = os.path.join(model_path, "reference_speakers", "references.json")
    if os.path.exists(local):
        return local
    if not os.path.exists(model_path):
        try:
            from huggingface_hub import snapshot_download

            snapshot = snapshot_download(model_path, allow_patterns=["reference_speakers/*"])
            candidate = os.path.join(snapshot, "reference_speakers", "references.json")
            if os.path.exists(candidate):
                return candidate
        except Exception as exc:  # noqa: BLE001 - reported to the GUI
            log(f"snapshot_download failed: {exc}")
    return None


def read_speakers(model_path):
    path = find_references(model_path)
    if not path:
        return [], None
    with open(path, encoding="utf-8") as handle:
        entries = json.load(handle)
    return (
        [{"name": item["speaker_name"], "gender": item.get("gender", "")} for item in entries],
        path,
    )


def plan_units(text):
    """Split a turn into speakable units with the pause after each one.

    Uses VoiceTut's own planner when the installed version has it, so pauses at
    blank lines and ellipses behave exactly like the library. Falls back to a
    sentence split for older versions.
    """
    try:
        from voicetut_tts.engine import plan_chunks

        return plan_chunks(text)
    except Exception:  # noqa: BLE001 - older package without the planner
        pieces = [piece.strip() for piece in re.split(r"(?<=[.!?؟…])\s+|\n+", text) if piece.strip()]
        return [(piece, 0.2) for piece in pieces] or [(text.strip(), 0.0)]


_NORMALIZER = None


def normalize_text(text):
    """VoiceTut's own Arabic normalizer. Needs no model, only the package."""
    global _NORMALIZER
    from voicetut_tts import ArabicNormalizer

    if _NORMALIZER is None:
        _NORMALIZER = ArabicNormalizer()
    try:
        return _NORMALIZER(text)
    except TypeError:  # older signature: normalize(text, language=...)
        return _NORMALIZER.normalize(text)


class Engine:
    def __init__(self, model_path):
        self.model_path = model_path
        self.tts = None
        self.rate = SR_DEFAULT
        self.device = "?"
        self.version = "?"

    def load(self):
        if self.tts is not None:
            return
        import voicetut_tts
        from voicetut_tts import VoiceTutTTS

        self.version = getattr(voicetut_tts, "__version__", "?")
        device, dtype = "cpu", "float32"
        try:
            import torch

            if torch.cuda.is_available():
                device, dtype = "cuda", "float16"
        except Exception as exc:  # noqa: BLE001
            log(f"torch check failed: {exc}")
        log(f"loading {self.model_path} on {device} ({dtype})")
        self.tts = VoiceTutTTS.from_pretrained(self.model_path, device=device, dtype=dtype)
        self.rate = int(getattr(self.tts, "sampling_rate", SR_DEFAULT) or SR_DEFAULT)
        self.device = device

    def speakers(self):
        items = self.tts.list_speakers() if self.tts is not None else []
        return [{"name": item.speaker_name, "gender": item.gender} for item in items]

    def _synthesize(self, text, speaker, normalize, num_step, guidance_scale, speed, language,
                    ref_audio=None, ref_text=None):
        kwargs = dict(
            output=None,
            normalize=bool(normalize),
            num_step=int(num_step),
            guidance_scale=float(guidance_scale),
            speed=float(speed),
        )
        if ref_audio:
            # cloning mode: VoiceTut takes the reference clip, never both at once
            kwargs["ref_audio"] = ref_audio
            if ref_text:
                kwargs["ref_text"] = ref_text
        else:
            kwargs["speaker"] = speaker
        try:
            return self.tts.synthesize(text, language=str(language or "arz"), **kwargs)
        except TypeError:  # older package without a language argument
            return self.tts.synthesize(text, **kwargs)

    def say(self, text, speaker, out_path, turn_id, num_step=32, guidance_scale=2.0, speed=1.0, normalize=True,
            language="arz", ref_audio=None, ref_text=None):
        self.load()
        total = max(len(text), 1)
        done = 0
        audio_seconds = 0.0
        units = plan_units(text)
        with wave.open(out_path, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(self.rate)
            for unit_text, pause in units:
                if not unit_text.strip():
                    continue
                wav = self._synthesize(unit_text, speaker, normalize, num_step, guidance_scale, speed,
                                       language, ref_audio=ref_audio, ref_text=ref_text)
                handle.writeframes(to_pcm16(wav))
                audio_seconds += len(wav) / float(self.rate)
                if pause and pause > 0:
                    frames = int(self.rate * float(pause))
                    handle.writeframes(b"\x00\x00" * frames)
                    audio_seconds += frames / float(self.rate)
                done += len(unit_text)
                send(
                    {
                        "ev": "progress",
                        "id": turn_id,
                        "chars_done": min(done, total),
                        "chars_total": total,
                        "audio_sec": round(audio_seconds, 2),
                    }
                )
        return audio_seconds


def to_pcm16(samples):
    import numpy as np

    array = np.asarray(samples, dtype="float32").reshape(-1)
    return (np.clip(array, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def main():
    model = sys.argv[1] if len(sys.argv) > 1 else "mohammedaly22/VoiceTut-TTS"
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    engine = Engine(model)
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            command = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        action = command.get("cmd")
        try:
            if action == "probe":
                speakers, path = read_speakers(command.get("model") or model)
                import voicetut_tts

                send(
                    {
                        "ev": "speakers",
                        "speakers": speakers,
                        "version": getattr(voicetut_tts, "__version__", "?"),
                        "references": path,
                        "sr": SR_DEFAULT,
                        "gpu": gpu_hint(),
                    }
                )
            elif action == "load":
                engine.load()
                send(
                    {
                        "ev": "ready",
                        "sr": engine.rate,
                        "device": engine.device,
                        "version": engine.version,
                        "speakers": engine.speakers(),
                    }
                )
            elif action == "say":
                seconds = engine.say(
                    command["text"],
                    command.get("speaker"),
                    command["out"],
                    command.get("id", 0),
                    num_step=command.get("num_step", 32),
                    guidance_scale=command.get("guidance_scale", 2.0),
                    speed=command.get("speed", 1.0),
                    normalize=command.get("normalize", True),
                    language=command.get("language", "arz"),
                    ref_audio=command.get("ref_audio"),
                    ref_text=command.get("ref_text"),
                )
                send({"ev": "turn_done", "id": command.get("id", 0), "seconds": round(seconds, 2)})
            elif action == "normalize":
                send(
                    {
                        "ev": "normalized",
                        "id": command.get("id", 0),
                        "text": normalize_text(command.get("text", "")),
                    }
                )
            elif action == "quit":
                return
        except Exception as exc:  # noqa: BLE001 - always answer the GUI
            import traceback

            log(traceback.format_exc())
            send({"ev": "error", "id": command.get("id", 0), "message": f"{type(exc).__name__}: {exc}"})
    return


if __name__ == "__main__":
    sys.exit(main())
