"""Backends: find VoiceTut on this machine and render turns through it.

Three implementations behind one interface:

* PythonBackend  - the pip package, driven through worker.py in a subprocess
                   (his venv interpreter, crash isolation, real cancel).
* ServerBackend  - audio.cpp on 127.0.0.1:8080, one HTTP request per turn.
* MockBackend    - test only, a soft tone per turn, labelled as such in the UI.
"""

from __future__ import annotations

import base64
import glob
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
import wave
from dataclasses import dataclass, field
from typing import Callable, List, Optional

try:
    import requests
except Exception:  # noqa: BLE001
    requests = None

HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(HERE, "worker.py")
DEFAULT_MODEL = "mohammedaly22/VoiceTut-TTS"
SERVER_URL = "http://127.0.0.1:8080"


@dataclass
class Speaker:
    name: str
    arabic: str = ""
    gender: str = ""

    @property
    def label(self) -> str:
        return self.arabic or self.name


@dataclass
class Detection:
    backend: object = None
    notes: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.backend is not None


class BackendError(Exception):
    pass


DEFAULT_PARAMS = {"speed": 1.0, "num_step": 32, "guidance_scale": 2.0, "normalize": True, "language": "arz"}


class Backend:
    key = "none"
    label = ""
    detail = ""
    mock = False
    # Which generation controls this backend can actually take.
    supports = {"speed": True, "num_step": True, "guidance": True, "normalize": True,
                "language": True, "clone": True}

    def speakers(self) -> List[Speaker]:
        raise NotImplementedError

    def render(self, text: str, speaker: str, out_wav: str, on_progress=None, on_tick=None, params=None) -> float:
        raise NotImplementedError

    def cancel(self) -> None:
        pass

    def close(self) -> None:
        pass

    def status_ar(self) -> str:
        return self.label


# --------------------------------------------------------------------------- mock
class MockBackend(Backend):
    key = "mock"
    label = "وضع تجريبي"
    detail = "test only"
    mock = True

    def __init__(self):
        self.rate = 24000
        self.last_params = dict(DEFAULT_PARAMS)

    def speakers(self) -> List[Speaker]:
        return [Speaker("Sarah"), Speaker("Ahmed")]

    def render(self, text, speaker, out_wav, on_progress=None, on_tick=None, params=None) -> float:
        import math
        import struct

        self.last_params = dict(DEFAULT_PARAMS, **(params or {}))
        seconds = max(0.4, len(text) * 0.055)
        frames = int(seconds * self.rate)
        base = 196.0 if speaker == "Sarah" else 131.0
        chunk = max(1, frames // 20)
        with wave.open(out_wav, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(self.rate)
            written = 0
            while written < frames:
                count = min(chunk, frames - written)
                data = bytearray()
                for index in range(count):
                    t = (written + index) / float(self.rate)
                    envelope = min(1.0, t * 4.0) * min(1.0, (seconds - t) * 4.0)
                    value = int(3000 * envelope * math.sin(2 * math.pi * base * t))
                    data += struct.pack("<h", value)
                handle.writeframes(bytes(data))
                written += count
                if on_progress:
                    on_progress(int(len(text) * written / frames), len(text), written / self.rate)
        return frames / float(self.rate)


# --------------------------------------------------------------------------- pip / venv
class PythonBackend(Backend):
    key = "python"
    label = "VoiceTut-TTS (pip)"

    def __init__(self, interpreter: str, version: str, model: str = DEFAULT_MODEL, worker_path: str = WORKER):
        self.interpreter = interpreter
        self.version = version
        self.model = model
        self.worker_path = worker_path
        self.proc = None
        self.rate = 24000
        self.device = "?"
        self.device_name = ""
        self._log_path = None
        self._ready = False
        self._queue = queue.Queue()
        self._reader = None

    # -- process plumbing
    def _log(self):
        if not self._log_path:
            self._log_path = os.path.join(os.path.expanduser("~"), ".cache", "kotobkast-worker.log")
            os.makedirs(os.path.dirname(self._log_path), exist_ok=True)
        return open(self._log_path, "a", buffering=1, encoding="utf-8")

    def _ensure(self):
        if self.proc and self.proc.poll() is None:
            return
        self.proc = subprocess.Popen(
            [self.interpreter, self.worker_path, self.model],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log(),
            text=True,
            bufsize=1,
            start_new_session=True,
            env={**os.environ, "PYTHONUNBUFFERED": "1", "TOKENIZERS_PARALLELISM": "false"},
        )
        self._queue = queue.Queue()
        self._reader = threading.Thread(target=self._pump, args=(self.proc, self._queue), daemon=True)
        self._reader.start()
        self._ready = False

    @staticmethod
    def _pump(proc, sink):
        """Read the worker's stdout in its own thread.

        Never select() on a buffered reader: a line can sit in Python's buffer
        while the pipe looks empty, which froze the app after the first event.
        """
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    sink.put(json.loads(line))
                except Exception:  # noqa: BLE001 - library noise on stdout
                    continue
        except Exception:  # noqa: BLE001
            pass
        sink.put(None)

    def _send(self, payload):
        self._ensure()
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _read(self, timeout):
        try:
            item = self._queue.get(timeout=timeout)
        except queue.Empty:
            raise BackendError("VoiceTut ماردّش في الوقت المتوقع.") from None
        if item is None:
            raise BackendError(self._dead_message())
        return item

    def _tail(self, lines: int = 6) -> str:
        if self._log_path and os.path.exists(self._log_path):
            try:
                return "\n".join(open(self._log_path, encoding="utf-8", errors="replace").read().splitlines()[-lines:])
            except Exception:  # noqa: BLE001
                return ""
        return ""

    def _dead_message(self):
        return "عملية VoiceTut وقفت.\n" + self._tail()

    # -- interface
    def probe(self):
        self._send({"cmd": "probe", "model": self.model})
        reply = self._read(90)
        if reply.get("ev") == "error":
            raise BackendError(reply.get("message", "خطأ غير معروف"))
        self.version = reply.get("version", self.version)
        name = reply.get("gpu") or ""
        self.device_name = name
        self.device = "cuda" if name else "cpu"
        return reply

    def speakers(self) -> List[Speaker]:
        if not hasattr(self, "_speakers"):
            reply = self.probe()
            self._speakers = [Speaker(item["name"], "", item.get("gender", "")) for item in reply.get("speakers", [])]
            self.rate = int(reply.get("sr") or self.rate)
        return self._speakers

    def load(self, on_tick=None):
        if self._ready:
            return
        self._send({"cmd": "load"})
        started = time.time()
        while True:
            try:
                reply = self._queue.get(timeout=2.0)
            except queue.Empty:
                if self.proc and self.proc.poll() is not None:
                    raise BackendError(self._dead_message())
                if on_tick:
                    on_tick(time.time() - started, time.time() - started)
                if time.time() - started > 900:
                    raise BackendError("تحميل الموديل واخد وقت أطول من المتوقع.")
                continue
            if reply is None:
                raise BackendError(self._dead_message())
            if reply.get("ev") == "ready":
                self.rate = int(reply.get("sr") or self.rate)
                self.device = reply.get("device", self.device)
                if self.device == "cpu":
                    self.device_name = ""
                self._ready = True
                return
            if reply.get("ev") == "error":
                raise BackendError(reply.get("message", "فشل تحميل الموديل"))

    def render(self, text, speaker, out_wav, on_progress=None, on_tick=None, params=None) -> float:
        self.load(on_tick=on_tick)
        options = dict(DEFAULT_PARAMS, **(params or {}))
        turn_id = int(time.time() * 1000) % 1000000
        self.last_params = options
        command = {
            "cmd": "say",
            "id": turn_id,
            "text": text,
            "speaker": speaker,
            "out": out_wav,
            "num_step": int(options["num_step"]),
            "guidance_scale": float(options["guidance_scale"]),
            "speed": float(options["speed"]),
            "normalize": bool(options.get("normalize", True)),
            "language": str(options.get("language") or "arz"),
        }
        # A cloned slot speaks from a reference clip instead of a built-in voice.
        clone = (options.get("clones") or {}).get(speaker or "")
        if clone:
            command["speaker"] = None
            command["ref_audio"] = clone.get("path", "")
            if clone.get("text"):
                command["ref_text"] = clone["text"]
        self._send(command)
        started = time.time()
        last_event = started
        while True:
            try:
                reply = self._queue.get(timeout=2.0)
            except queue.Empty:
                if self.proc and self.proc.poll() is not None:
                    raise BackendError(self._dead_message())
                quiet = time.time() - last_event
                if on_tick:
                    on_tick(time.time() - started, quiet)
                if quiet > 600:
                    raise BackendError("VoiceTut سكت ١٠ دقايق من غير أي تقدّم.\n" + self._tail())
                continue
            if reply is None:
                raise BackendError(self._dead_message())
            last_event = time.time()
            if reply.get("id") not in (turn_id, 0):
                continue
            event = reply.get("ev")
            if event == "progress":
                if on_progress:
                    on_progress(int(reply.get("chars_done", 0)), int(reply.get("chars_total", len(text))), float(reply.get("audio_sec", 0.0)))
            elif event == "turn_done":
                return float(reply.get("seconds", 0.0))
            elif event == "error":
                raise BackendError(reply.get("message", "فشل التسجيل"))

    def normalize(self, text: str, timeout: float = 60.0) -> str:
        """Run VoiceTut's ArabicNormalizer in the worker. No model load."""
        self._ensure()
        token = int(time.time() * 1000) % 1000000
        self._send({"cmd": "normalize", "id": token, "text": text})
        started = time.time()
        while time.time() - started < timeout:
            reply = self._read(timeout)
            if reply.get("ev") == "normalized" and reply.get("id") == token:
                return reply.get("text", text)
            if reply.get("ev") == "error":
                raise BackendError(reply.get("message", "فشل تطبيع النص"))
        raise BackendError("تطبيع النص واخد وقت أطول من المتوقع.")

    def cancel(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        self._ready = False

    def close(self):
        """Shut the worker down for real. Called on re-detection and on app exit."""
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.stdin.write('{"cmd": "quit"}\n')
                self.proc.stdin.flush()
                self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        if self.proc and self.proc.poll() is None:
            self.cancel()
        for stream in ("stdin", "stdout"):
            handle = getattr(self.proc, stream, None) if self.proc else None
            try:
                if handle:
                    handle.close()
            except Exception:  # noqa: BLE001
                pass
        self.proc = None
        self._ready = False

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def status_ar(self):
        where = self.device_name or ("CPU" if self.device == "cpu" else "…")
        return f"VoiceTut {self.version} · {where}"


# --------------------------------------------------------------------------- audio.cpp server
class ServerBackend(Backend):
    key = "server"
    label = "VoiceTut عبر audio.cpp"

    def __init__(self, url: str, model_id: str, voice_dir: str = "", default_voice: str = "",
                 normalizer=None):
        self.url = url.rstrip("/")
        self.model_id = model_id
        self.voice_dir = voice_dir
        self.default_voice = default_voice
        self.rate = 24000
        # audio.cpp has no text normalizer, so when the box is ticked we run
        # VoiceTut's own one through a worker in the venv that has it.
        self.normalizer = normalizer
        # audio.cpp is not given a reference clip here: its speech endpoint takes
        # a registered voice, so cloned voices are the pip route's job.
        self.supports = {"speed": True, "num_step": True, "guidance": True,
                         "normalize": normalizer is not None, "language": True,
                         "clone": False}
        self.last_text = ""

    def close(self):
        if self.normalizer is not None:
            try:
                self.normalizer.close()
            except Exception:  # noqa: BLE001
                pass
            self.normalizer = None

    def speakers(self) -> List[Speaker]:
        items: List[Speaker] = []
        if self.voice_dir and os.path.isdir(self.voice_dir):
            for path in sorted(glob.glob(os.path.join(self.voice_dir, "*.wav"))):
                items.append(Speaker(os.path.splitext(os.path.basename(path))[0]))
        if not items:
            items.append(Speaker(self.default_voice or "default", "الصوت الافتراضي"))
        return items

    def render(self, text, speaker, out_wav, on_progress=None, on_tick=None, params=None) -> float:
        if requests is None:
            raise BackendError("مكتبة requests مش متسطبة.")
        options = dict(DEFAULT_PARAMS, **(params or {}))
        self.last_params = options
        if (options.get("clones") or {}).get(speaker or ""):
            raise BackendError(
                "الأصوات المستنسخة محتاجة مسار VoiceTut (pip)، والسيرفر ده بيشتغل بأصوات مسجّلة عنده."
            )
        if options.get("normalize") and self.normalizer is not None:
            text = self.normalizer.normalize(text)
        self.last_text = text
        payload = {
            "model": self.model_id,
            "input": text,
            "language": str(options.get("language") or "arz"),
            "options": {
                "num_inference_steps": int(options["num_step"]),
                "guidance_scale": float(options["guidance_scale"]),
            },
        }
        if float(options["speed"]) != 1.0:
            payload["speed"] = float(options["speed"])
        if speaker and speaker not in ("default", ""):
            payload["voice"] = speaker
        try:
            response = requests.post(self.url + "/v1/audio/speech", json=payload, timeout=1800)
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"مش قادر أكلم سيرفر audio.cpp: {exc}") from exc
        if response.status_code != 200:
            raise BackendError(f"السيرفر رجّع خطأ {response.status_code}: {response.text[:300]}")
        body = response.content
        if "application/json" in response.headers.get("content-type", ""):
            data = json.loads(body.decode("utf-8"))
            body = base64.b64decode(data.get("audio") or data.get("data") or "")
        with open(out_wav, "wb") as handle:
            handle.write(body)
        try:
            with wave.open(out_wav, "rb") as handle:
                seconds = handle.getnframes() / float(handle.getframerate() or 1)
                self.rate = handle.getframerate()
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"رد السيرفر مش WAV سليم: {exc}") from exc
        if on_progress:
            on_progress(len(text), len(text), seconds)
        return seconds

    def status_ar(self):
        return f"audio.cpp · {self.model_id}"


# --------------------------------------------------------------------------- detection
def _probe_interpreter(interpreter: str) -> Optional[str]:
    if not interpreter or not os.path.exists(interpreter):
        return None
    try:
        result = subprocess.run(
            [interpreter, "-c", "import voicetut_tts;print(getattr(voicetut_tts,'__version__','?'))"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception:  # noqa: BLE001
        return None
    if result.returncode != 0:
        return None
    return (result.stdout or "?").strip() or "?"


def _candidate_interpreters(preferred: str = "") -> List[str]:
    candidates = []
    if preferred:
        candidates.append(preferred)
    candidates.append(sys.executable)
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    home = os.path.expanduser("~")
    for pattern in (
        "VoiceTuT-TTS/.venv/bin/python",
        "VoiceTuT-TTS/.venv/bin/python3",
        ".venv/bin/python",
        "venv/bin/python",
        "*/.venv/bin/python",
        "*/.venv/bin/python3",
        "*/.venv/bin/python3.11",
        "*/*/.venv/bin/python",
        ".local/share/voicetut/bin/python",
        "miniconda3/envs/*/bin/python",
        "anaconda3/envs/*/bin/python",
        "miniforge3/envs/*/bin/python",
    ):
        candidates.extend(sorted(glob.glob(os.path.join(home, pattern))))
    clis = [shutil.which("voicetut"), os.path.expanduser("~/.local/bin/voicetut"), "/usr/local/bin/voicetut"]
    for cli in [item for item in clis if item and os.path.exists(item)]:
        try:
            with open(cli, "rb") as handle:
                first = handle.readline().decode("utf-8", "replace").strip()
            if first.startswith("#!"):
                interpreter = first[2:].strip().split()[0]
                if os.path.exists(interpreter):
                    candidates.append(interpreter)
        except Exception:  # noqa: BLE001
            pass
    seen, unique = set(), []
    for item in candidates:
        real = os.path.realpath(item)
        if real not in seen:
            seen.add(real)
            unique.append(item)
    return unique


def _find_normalizer(preferred_python: str = ""):
    """A worker in the VoiceTut venv, used only to normalize text for audio.cpp."""
    for interpreter in _candidate_interpreters(preferred_python):
        version = _probe_interpreter(interpreter)
        if version:
            return PythonBackend(interpreter, version)
    return None


def _pick_server_model(entries) -> Optional[dict]:
    for entry in entries:
        blob = json.dumps(entry).lower()
        if "voicetut" in blob:
            return entry
    for entry in entries:
        if entry.get("family") == "omnivoice" or (entry.get("spec") or {}).get("family") == "omnivoice":
            return entry
    return None


def _server_models(url: str):
    """Model entries from an audio.cpp server, or None when this is not one.

    A port that answers /health is not proof: other services answer 200 there too
    (the agent runtime does). audio.cpp is only accepted when /v1/models returns a
    JSON list of model entries.
    """
    payload = requests.get(url + "/v1/models?include_spec=true", timeout=3).json()
    entries = payload.get("data") if isinstance(payload, dict) else payload
    if entries is None and isinstance(payload, dict):
        entries = payload.get("models")
    if not isinstance(entries, list) or not entries:
        return None
    if not all(isinstance(entry, dict) and entry.get("id") for entry in entries):
        return None
    return entries


def detect(
    preferred_python: str = "",
    voice_dir: str = "",
    force_mock: bool = False,
    server_url: str = SERVER_URL,
) -> Detection:
    notes: List[str] = []
    if force_mock or os.environ.get("VOICE_DIALOGUE_MOCK") == "1":
        return Detection(MockBackend(), ["وضع تجريبي مفعّل"])

    if requests is not None:
        try:
            health = requests.get(server_url + "/health", timeout=0.8)
            if not health.ok:
                notes.append(f"سيرفر {server_url} رد بخطأ")
            else:
                try:
                    entries = _server_models(server_url)
                except Exception:  # noqa: BLE001
                    entries = None
                if entries is None:
                    notes.append(f"في خدمة على {server_url} بس مش audio.cpp")
                else:
                    entry = _pick_server_model(entries)
                    if entry:
                        preset = (entry.get("default_voice_preset") or {}).get("voice_id", "")
                        normalizer = _find_normalizer(preferred_python)
                        backend = ServerBackend(server_url, entry.get("id", "voicetut"), voice_dir, preset, normalizer)
                        if normalizer is not None:
                            notes.append("تطبيع النص متاح من بيئة VoiceTut")
                        notes.append(f"سيرفر audio.cpp شغال، موديل {backend.model_id}")
                        return Detection(backend, notes)
                    notes.append("سيرفر audio.cpp شغال بس مفيش موديل OmniVoice مسجل")
        except Exception:  # noqa: BLE001
            notes.append(f"مفيش سيرفر على {server_url}")
    else:
        notes.append("requests مش متسطبة")

    for interpreter in _candidate_interpreters(preferred_python):
        version = _probe_interpreter(interpreter)
        if version:
            notes.append(f"لقيت voicetut_tts {version} في {interpreter}")
            return Detection(PythonBackend(interpreter, version), notes)
    notes.append("مفيش voicetut_tts في أي بايثون على الجهاز")
    return Detection(None, notes)
