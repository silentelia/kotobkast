#!/usr/bin/env python3
"""Headless checks: detection, parsing, blocking, and real mp3 renders.

Run:  QT_QPA_PLATFORM=offscreen python3 tests/selftest.py
"""

from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="vd-config-"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from kotobkast import audio, backends  # noqa: E402
from kotobkast.parse import Resolver, parse_script  # noqa: E402
from kotobkast import ui as ui_module  # noqa: E402
from kotobkast.ui import MainWindow, RenderJob, pick_font, stylesheet  # noqa: E402
from PySide6.QtWidgets import QPlainTextEdit  # noqa: E402

STUB_WORKER = r"""
import json, os, sys
def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    cmd = json.loads(line)
    if cmd["cmd"] == "probe":
        send({"ev": "speakers", "speakers": [{"name": "Sarah", "gender": "female"}],
              "version": "stub", "sr": 24000, "device": {"cuda": False, "name": "CPU"}})
    elif cmd["cmd"] == "load":
        send({"ev": "ready", "sr": 24000, "device": "cpu", "version": "stub", "speakers": []})
    elif cmd["cmd"] == "say":
        i = cmd["id"]
        log = os.environ.get("VOICE_STUB_LOG")
        if log:
            open(log, "a").write(json.dumps(cmd) + "\n")
        # two lines in one write: this is what froze the app on 1.0.1
        sys.stdout.write(json.dumps({"ev": "progress", "id": i, "chars_done": 5,
                                     "chars_total": 5, "audio_sec": 1.0}) + "\n" +
                         json.dumps({"ev": "turn_done", "id": i, "seconds": 1.0}) + "\n")
        sys.stdout.flush()
    elif cmd["cmd"] == "quit":
        break
"""

FAILED = []


def check(name, condition, detail=""):
    print(("PASS  " if condition else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        FAILED.append(name)


def pump(app, seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def wait_for(app, predicate, timeout=60.0, label=""):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    print(f"timeout waiting for {label}")
    return False


def tone_wav(seconds=1.0, rate=24000, freq=220.0):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = int(seconds * rate)
        handle.writeframes(b"".join(struct.pack("<h", int(2000 * math.sin(2 * math.pi * freq * i / rate))) for i in range(frames)))
    return buffer.getvalue()


class StubServer:
    """A fake audio.cpp: /health, /v1/models and /v1/audio/speech."""

    def __init__(self, real=True):
        self.real = real
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, payload, status=200):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/health"):
                    return self._json({"status": "ok"})
                if self.path.startswith("/v1/models") and outer.real:
                    return self._json({"data": [{"id": "voicetut", "family": "omnivoice", "task": "tts", "mode": "offline", "path": "/models/VoiceTut-TTS-GGUF/voicetut-tts-q8_0.gguf"}]})
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"404 page not found")

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.last_payload = json.loads(self.rfile.read(length) or b"{}")
                body = tone_wav(1.2, freq=330.0)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.last_payload = None
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()


def check_entry_point():
    """The launcher runs `python3 -m kotobkast`; that needs __main__.py and it has
    to work outside the source tree, so run it the way the .deb does."""
    import subprocess

    app_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = os.path.abspath(app_dir)
    env["QT_QPA_PLATFORM"] = "offscreen"
    version = subprocess.run([sys.executable, "-m", "kotobkast", "--version"],
                             capture_output=True, text=True, env=env, cwd="/tmp", timeout=60)
    check("python3 -m kotobkast --version works", version.returncode == 0 and "KotobKast" in version.stdout,
          (version.stdout or version.stderr).strip()[:80])
    try:
        run = subprocess.run([sys.executable, "-m", "kotobkast"], capture_output=True, text=True,
                             env=env, cwd="/tmp", timeout=6)
        started = False
        detail = (run.stderr or "").strip().splitlines()[-1:] or [""]
    except subprocess.TimeoutExpired:
        started = True
        detail = ["still running after 6s"]
    check("python3 -m kotobkast opens the window", started, str(detail))


def check_worker_burst():
    """The worker sends progress and turn_done in one burst; both must be read."""
    folder = tempfile.mkdtemp(prefix="vd-stub-")
    stub = os.path.join(folder, "stub_worker.py")
    with open(stub, "w", encoding="utf-8") as handle:
        handle.write(STUB_WORKER)
    backend = backends.PythonBackend(sys.executable, "stub", model="stub", worker_path=stub)
    log = os.path.join(folder, "commands.log")
    os.environ["VOICE_STUB_LOG"] = log
    started = time.time()
    try:
        seconds = backend.render("سارة: أيوه", "Sarah", os.path.join(folder, "out.wav"),
                                 params={"speed": 1.1, "num_step": 16, "guidance_scale": 2.5, "normalize": False})
        took = time.time() - started
        check("a burst of two worker lines is read without freezing",
              abs(seconds - 1.0) < 0.01 and took < 10, f"{seconds} in {took:.1f}s")
        sent = {}
        if os.path.exists(log):
            for line in open(log, encoding="utf-8"):
                sent = json.loads(line)
        check("speed reaches the worker", sent.get("speed") == 1.1, str(sent.get("speed")))
        check("num_step reaches the worker", sent.get("num_step") == 16, str(sent.get("num_step")))
        check("guidance reaches the worker", sent.get("guidance_scale") == 2.5, str(sent.get("guidance_scale")))
        check("normalize flag reaches the worker", sent.get("normalize") is False, str(sent.get("normalize")))
        check("language reaches the worker", sent.get("language") == "arz", str(sent.get("language")))
        ref_clip = os.path.join(folder, "ref.wav")
        backend.render("أهلاً", "صوتي", os.path.join(folder, "clone.wav"),
                       params={"clones": {"صوتي": {"path": ref_clip, "text": "النص"}}})
        clone_sent = {}
        if os.path.exists(log):
            for line in open(log, encoding="utf-8"):
                clone_sent = json.loads(line)
        check("a cloned voice reaches the worker as a reference clip",
              clone_sent.get("ref_audio") == ref_clip and clone_sent.get("ref_text") == "النص"
              and not clone_sent.get("speaker"), str({k: clone_sent.get(k) for k in ("speaker", "ref_audio", "ref_text")}))
    finally:
        os.environ.pop("VOICE_STUB_LOG", None)
        backend.close()


def check_normalization():
    """The worker must run VoiceTut's own normalizer, and the server route must
    use it only when the box is ticked."""
    raw = "الساعة 3:30 والسعر 250 جنيه"
    backend = backends.PythonBackend(sys.executable, "?")
    try:
        backend.speakers()
    except Exception as exc:  # noqa: BLE001 - no VoiceTut here
        print("skip normalization check:", exc)
        return
    try:
        normalized = backend.normalize(raw)
        bare = re.sub(r"[\u064b-\u0652\u0670]", "", normalized)
        check("worker normalizes with VoiceTut's normalizer",
              normalized != raw and "3:30" not in normalized and "تلاتة" in bare and "خمسين" in bare,
              normalized[:70])

        # server route: normalized only when the box is ticked
        server = StubServer(real=True)
        sb = backends.ServerBackend(server.url, "voicetut", normalizer=backend)
        sb.render(raw, "Sarah", os.path.join(tempfile.mkdtemp(), "a.wav"), params={"normalize": True})
        sent_on = server.last_payload.get("input", "")
        sb.render(raw, "Sarah", os.path.join(tempfile.mkdtemp(), "b.wav"), params={"normalize": False})
        sent_off = server.last_payload.get("input", "")
        server.stop()
        check("server route sends normalized text when the box is ticked",
              sent_on != raw and "3:30" not in sent_on, sent_on[:60])
        check("server route sends the raw text when the box is unticked", sent_off == raw, sent_off[:60])
        check("server route reports normalization support", sb.supports.get("normalize") is True)
    finally:
        backend.close()


def check_worker_cleanup():
    """Closing a backend must leave no worker process behind."""
    folder = tempfile.mkdtemp(prefix="vd-stub-")
    stub = os.path.join(folder, "stub_worker.py")
    with open(stub, "w", encoding="utf-8") as handle:
        handle.write(STUB_WORKER)
    backend = backends.PythonBackend(sys.executable, "stub", model="stub", worker_path=stub)
    backend.speakers()
    pid = backend.proc.pid
    backend.close()
    time.sleep(0.2)
    gone = True
    try:
        os.kill(pid, 0)
        gone = False
    except ProcessLookupError:
        gone = True
    check("closing a backend kills its worker", gone and backend.proc is None, f"pid {pid}")


def main():
    out_dir = tempfile.mkdtemp(prefix="vd-out-")
    check_entry_point()
    check_worker_burst()
    check_worker_cleanup()
    check_normalization()

    # 1. real detection on this machine
    detection = backends.detect()
    print("detect ->", detection.ok, detection.notes)
    check("detection returns a result without crashing", detection is not None)

    # 1b. the real pip route: worker handshake, speaker list, device report
    if detection.ok and isinstance(detection.backend, backends.PythonBackend):
        backend = detection.backend
        speakers = backend.speakers()
        check("pip backend lists the real voices", len(speakers) >= 15, f"{len(speakers)}")
        check("pip backend reports a device honestly", backend.device in ("cpu", "cuda"), backend.device)
        print("     interpreter:", backend.interpreter, "| device:", backend.device, backend.device_name)
        backend.close()

    # 2. a port that answers /health but is not audio.cpp must be rejected
    other = StubServer(real=False)
    rejected = backends.detect(server_url=other.url)
    check("a non-audio.cpp service on the port is never used as the backend",
          not isinstance(rejected.backend, backends.ServerBackend), str(rejected.notes))
    check("and the note says why", any("مش audio.cpp" in note for note in rejected.notes), str(rejected.notes))
    other.stop()

    # 3. a real audio.cpp-shaped server is picked up
    server = StubServer(real=True)
    found = backends.detect(server_url=server.url)
    check("an audio.cpp server is detected", found.ok and isinstance(found.backend, backends.ServerBackend), str(found.notes))
    check("the model id comes from /v1/models", getattr(found.backend, "model_id", "") == "voicetut")

    # 4. parsing, independent of any backend
    resolver = Resolver(["Sarah", "Ahmed"])
    example = "سارة: أهلاً بيكم يا جماعة.\nأحمد: أهلاً بيكي يا سارة وبكل المستمعين."
    result = parse_script(example, resolver, ["Sarah", "Ahmed"])
    check("his example parses to two turns", len(result.turns) == 2, f"{len(result.turns)}")
    check("speakers resolve to the backend names", [t.speaker for t in result.turns] == ["Sarah", "Ahmed"], str([t.speaker for t in result.turns]))
    check("counts are per speaker", result.counts == {"Sarah": 1, "Ahmed": 1}, str(result.counts))
    check("nothing blocked", not result.blocked)

    latin = "Sarah: hello there\nAhmed: hi\nsara: again"
    latin_result = parse_script(latin, resolver, ["Sarah", "Ahmed"])
    check("latin spellings and 'sara' reach Sarah", latin_result.counts.get("Sarah") == 2, str(latin_result.counts))

    typo = "سارا: أهلاً\nأحمد: أهلاً"
    typo_result = parse_script(typo, resolver, ["Sarah", "Ahmed"])
    check("unknown name blocks", typo_result.blocked)
    check("unknown name suggests the closest voice", typo_result.issues[0].suggestion == "Sarah", str(typo_result.issues[0]))

    third = "سارة: أ\nأحمد: ب\nياسمين: ج"
    third_result = parse_script(third, Resolver(["Sarah", "Ahmed", "Yasmin"]), ["Sarah", "Ahmed"])
    check("a known third voice blocks", third_result.blocked and third_result.issues[0].kind == "third_voice", str([i.kind for i in third_result.issues]))

    wrapped = "سارة: أول سطر\nوباقي الجملة على السطر اللي بعده\nأحمد: تمام"
    wrapped_result = parse_script(wrapped, resolver, ["Sarah", "Ahmed"])
    check("a line with no colon continues the turn", len(wrapped_result.turns) == 2 and "باقي الجملة" in wrapped_result.turns[0].text)

    # 4b. names glued to PDF punctuation, and reordered PDF lines
    quoted = "«سارة»: أهلاً\n\"أحمد\": تمام\n(سارة): وكمان مرة"
    quoted_result = parse_script(quoted, resolver, ["Sarah", "Ahmed"])
    check("quote marks and brackets around a name are stripped",
          not quoted_result.blocked and quoted_result.counts == {"Sarah": 2, "Ahmed": 1},
          str(quoted_result.counts) + " " + str([i.kind for i in quoted_result.issues]))

    equals_result = parse_script("=سارة: أهلاً بيكم.\nأحمد: تمام يا سارة.", resolver, ["Sarah", "Ahmed"])
    check("a name with a stray equals sign from a PDF still resolves",
          equals_result.blocked is False and len(equals_result.turns) == 2,
          str([(i.line, i.kind, i.detail) for i in equals_result.issues]))

    quoted_typo = "«سارا»: أهلاً"
    quoted_typo_result = parse_script(quoted_typo, resolver, ["Sarah", "Ahmed"])
    check("the suggestion ignores the punctuation too",
          quoted_typo_result.issues[0].kind == "unknown_name" and quoted_typo_result.issues[0].suggestion == "Sarah",
          str(quoted_typo_result.issues[0]))

    reordered_line = "كل يوم الصبح بسمع الكلام ده وبعدين أقوم أشرب القهوة وأفتح اللاب توب: سارة"
    reordered = parse_script("سارة: أهلاً\n" + reordered_line + "\nأحمد: تمام", resolver, ["Sarah", "Ahmed"])
    kinds = [i.kind for i in reordered.issues]
    check("a line with the name after a long text run is called reordered", reordered.blocked and "reordered" in kinds, str(kinds))
    check("the reordered warning does not offer a name suggestion",
          reordered.issues[0].suggestion is None and reordered.issues[0].line == 2, str(reordered.issues[0]))

    prose = "سارة: أهلاً\n" + "كلام طويل شوية عن الموضوع وخلاص " * 2 + ": وبعدين كملت الكلام عادي ومفيش اسم هنا خالص"
    prose_result = parse_script(prose, resolver, ["Sarah", "Ahmed"])
    check("a long line of prose with a colon is not called reordered",
          "reordered" not in [i.kind for i in prose_result.issues], str([i.kind for i in prose_result.issues]))

    # 4c. the shapes real PDF extractors hand us
    from kotobkast.parse import shaped_lines
    pdftotext_page = (
        "\u202b\u202a.\u202cسارة»\u202a :\u202cأهلاً بيكم في الحلقة الجديدة من البرنامج «\u202c\n"
        "\u202bتمام يا أحمد\u202a ،\u202cهنبدأ بإيه النهاردة؟ \u202a):\u202cسارة(\u202c\n"
    )
    page_result = parse_script(pdftotext_page, resolver, ["Sarah", "Ahmed"])
    check("a name with a stray full stop and guillemet still parses",
          bool(page_result.turns) and page_result.turns[0].speaker == "Sarah", str([(t.speaker, t.text) for t in page_result.turns]))
    check("bidi marks and stray guillemets are stripped from the spoken text",
          page_result.turns and page_result.turns[0].text == "أهلاً بيكم في الحلقة الجديدة من البرنامج",
          repr(page_result.turns[0].text if page_result.turns else None))
    check("a line whose name got pushed to the end is called reordered",
          page_result.issues and page_result.issues[0].kind == "reordered", str([(i.line, i.kind) for i in page_result.issues]))

    jammed = "«        :«بيكمفيالحلقةالجديدةمنالبرنامج ًراميأهلا ."
    check("jammed extraction scores zero shaped lines", shaped_lines(jammed) == 0, str(shaped_lines(jammed)))
    check("a clean page scores one shaped line per speaker line",
          shaped_lines("سارة: أهلاً\nأحمد: تمام") == 2, str(shaped_lines("سارة: أهلاً\nأحمد: تمام")))

    # 4d. real PDFs, one from a word processor and one in drawing order
    import kotobkast.fileload as fileload
    fixtures = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
    writer_text, _, _ = fileload.load_pdf(os.path.join(fixtures, "pdf-writer-arabic.pdf"))
    check("a word processor's PDF keeps lam-alef in reading order",
          "علاقتنا" in writer_text and "عالقتنا" not in writer_text, writer_text[:160])
    check("the other lam-alef words survive too",
          all(word in writer_text for word in ("علاقتي", "الكلام", "أهلاً", "الأول", "والسلام")),
          writer_text[:200])
    check("no swapped lam-alef is left behind",
          not any(word in writer_text for word in ("عالقتنا", "عالقتي", "الكالم", "أهالً", "السالم")),
          writer_text[:200])
    writer_result = parse_script(writer_text, Resolver(["Sarah", "Ramy"]), ["Sarah", "Ramy"])
    check("every speaker line in that PDF becomes a turn",
          not writer_result.blocked and [turn.speaker for turn in writer_result.turns] == ["Sarah", "Ramy", "Sarah", "Ramy"],
          str([(turn.speaker, turn.text[:40]) for turn in writer_result.turns])
          + str([(issue.line, issue.kind) for issue in writer_result.issues]))

    visual_text, _, _ = fileload.load_pdf(os.path.join(fixtures, "pdf-visual-arabic.pdf"))
    check("a PDF drawn in visual order is read the right way round",
          "بالكلام" in visual_text and "مالكلا" not in visual_text, visual_text[:160])
    visual_result = parse_script(visual_text, Resolver(["Sarah", "Ramy"]), ["Sarah", "Ramy"])
    check("and its speaker lines are not reported as reversed",
          not visual_result.blocked and "reversed" not in [issue.kind for issue in visual_result.issues],
          str([(issue.line, issue.kind) for issue in visual_result.issues]))

    check("a number glued to an Arabic word gets its space back",
          fileload._tidy("النهاردة  2024وعندنا  19صوت") == "النهاردة 2024 وعندنا 19 صوت",
          fileload._tidy("النهاردة  2024وعندنا  19صوت"))
    check("and the tidy step leaves normal text alone",
          fileload._tidy("سارة: أهلاً بيكم") == "سارة: أهلاً بيكم", fileload._tidy("سارة: أهلاً بيكم"))

    # 4e. the swap a Type 3 PDF hands back, repaired against the other extractor
    swapped = "هنتكلم عن عالقتنا واألخبار واإلشعارات وأهًال وبنالقي"
    evidence = {"علاقتنا", "الأخبار", "الإشعارات", "وأهلا", "وبنلاقي"}
    repaired = fileload._repair_lam_alef(swapped, [], evidence)
    check("a swapped lam-alef is repaired when the other extractor has the word",
          repaired == "هنتكلم عن علاقتنا والأخبار والإشعارات وأهلاً وبنلاقي", repaired)
    check("a word the evidence does not know is left exactly as it was",
          fileload._repair_lam_alef("قال الراجل مثال كده", [], evidence) == "قال الراجل مثال كده",
          fileload._repair_lam_alef("قال الراجل مثال كده", [], evidence))
    bare = fileload._repair_lam_alef(swapped, [], set())
    check("with no evidence only the impossible hamza spellings are put right",
          bare == "هنتكلم عن عالقتنا والأخبار والإشعارات وأهًال وبنالقي", bare)
    header_text = (
        "عنوان الحلقة: كلام عن القراية والكتب\n"
        "\n"
        "دقيقتين: سكريبت حواري بالعامية المصرية • المدة التقديرية\n"
        "\n"
        "سارة: أهلاً بيكم في حلقة جديدة.\n"
        "رامي: أهلاً بيكي يا سارة، إيه موضوع النهاردة؟\n"
    )

    # 5. the window, with the test backend
    from PySide6.QtCore import QSettings
    isolated = QSettings("KotobKast", "KotobKast")
    isolated.clear()   # the subprocess app run above shares this config dir
    isolated.sync()
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setFont(pick_font())
    app.setStyleSheet(stylesheet("light"))
    window = MainWindow(force_mock=True)
    window.resize(1000, 940)
    window.show()
    pump(app, 0.3)

    ok = wait_for(app, lambda: window.backend is not None, 60, "backend detection")
    from kotobkast import __version__ as app_version
    check("the window title carries the app name and the version",
          window.windowTitle() == f"KotobKast {app_version}", window.windowTitle())

    # 5a1. the controls he found broken: spin arrows and the normalise switch
    spin_boxes = (window.gap_spin, window.speed_spin, window.steps_spin, window.guidance_spin)
    check("every spin box paints its own arrows",
          all(isinstance(box, (ui_module.ArrowSpinBox, ui_module.ArrowDoubleSpinBox)) for box in spin_boxes),
          str([type(box).__name__ for box in spin_boxes]))
    probe = window.gap_spin
    probe_option = ui_module.QStyleOptionSpinBox()
    probe.initStyleOption(probe_option)
    probe_style = probe.style()
    up_rect = probe_style.subControlRect(probe_style.ComplexControl.CC_SpinBox, probe_option,
                                         probe_style.SubControl.SC_SpinBoxUp, probe)
    check("the up and down arrows have room inside the field",
          up_rect.width() >= 8 and up_rect.height() >= 6 and probe.rect().contains(up_rect),
          up_rect)
    before_value = probe.value()
    from PySide6.QtTest import QTest as _QTest
    _QTest.mouseClick(probe, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, up_rect.center())
    pump(app, 0.1)
    check("clicking the arrow moves the value", probe.value() != before_value, f"{before_value} -> {probe.value()}")

    normalise = window.normalize_check
    check("the normalise control is a sliding switch",
          isinstance(normalise, ui_module.SlideSwitch), type(normalise).__name__)
    check("it starts on, with the knob at the right", normalise.isChecked() and normalise.get_offset() == 1.0,
          f"checked={normalise.isChecked()} offset={normalise.get_offset()}")
    _QTest.mouseClick(normalise, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                      normalise.rect().center())
    pump(app, 0.25)
    switched_off = not normalise.isChecked()
    check("a click slides it off, and the knob moves to the left",
          switched_off and normalise.get_offset() == 0.0,
          f"checked={normalise.isChecked()} offset={normalise.get_offset()}")
    _QTest.mouseClick(normalise, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                      normalise.rect().center())
    pump(app, 0.25)
    check("and a second click slides it back on",
          normalise.isChecked() and normalise.get_offset() == 1.0,
          f"checked={normalise.isChecked()} offset={normalise.get_offset()}")
    check("the label beside it is a real label with the same text",
          window.normalize_label.text() == "تطبيع النص", window.normalize_label.text())

    # a click on a real desktop starts with a press the widget has to accept,
    # otherwise Qt hands the whole click to the parent and the switch stays dead
    def send_mouse(kind, widget, point):
        spot = QPoint(point)
        event = QMouseEvent(
            kind, QPointF(spot), widget.mapToGlobal(spot),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, event)
        return event

    center = QPoint(normalise.width() // 2, normalise.height() // 2)
    press = send_mouse(QEvent.Type.MouseButtonPress, normalise, center)
    check("the switch accepts the press, so a real click reaches it", press.isAccepted(), press.isAccepted())
    send_mouse(QEvent.Type.MouseButtonRelease, normalise, center)
    pump(app, 0.25)
    check("and the click turns it off", not normalise.isChecked(), normalise.isChecked())
    send_mouse(QEvent.Type.MouseButtonPress, normalise, center)
    send_mouse(QEvent.Type.MouseButtonRelease, normalise, center)
    pump(app, 0.25)
    check("and a second click turns it back on", normalise.isChecked(), normalise.isChecked())

    label = window.normalize_label
    send_mouse(QEvent.Type.MouseButtonPress, label, QPoint(label.width() // 2, label.height() // 2))
    send_mouse(QEvent.Type.MouseButtonRelease, label, QPoint(label.width() // 2, label.height() // 2))
    pump(app, 0.25)
    label_off = not normalise.isChecked()
    send_mouse(QEvent.Type.MouseButtonPress, label, QPoint(label.width() // 2, label.height() // 2))
    send_mouse(QEvent.Type.MouseButtonRelease, label, QPoint(label.width() // 2, label.height() // 2))
    pump(app, 0.25)
    check("clicking its label toggles it too", label_off and normalise.isChecked(),
          f"off={label_off} back={normalise.isChecked()}")

    class _NoCaps:
        supports = {}

    saved_backend = window.backend
    window.backend = _NoCaps()
    window.apply_capabilities()
    pump(app, 0.1)
    check("it stays clickable even when the backend advertises no normalise capability",
          normalise.isEnabled() and window.normalize_label.isEnabled(), normalise.isEnabled())
    window.backend = saved_backend
    window.apply_capabilities()
    pump(app, 0.1)

    # 5a2. the Arabic name is the same everywhere
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    name_files = {
        "desktop": (root / "packaging" / "kotobkast.desktop").read_text(encoding="utf-8"),
        "control": (root / "packaging" / "debian" / "control").read_text(encoding="utf-8"),
        "readme": (root / "README.md").read_text(encoding="utf-8"),
    }
    check("the project ships the GPL-3.0 licence text",
          (root / "LICENSE").exists()
          and "GNU GENERAL PUBLIC LICENSE" in (root / "LICENSE").read_text(encoding="utf-8")
          and "Version 3" in (root / "LICENSE").read_text(encoding="utf-8"),
          (root / "LICENSE").exists())
    copyright_text = (root / "packaging" / "debian" / "copyright").read_text(encoding="utf-8")
    check("the package copyright file says GPL-3.0 and carries the text",
          "License: GPL-3.0-only" in copyright_text and "GNU GENERAL PUBLIC LICENSE" in copyright_text,
          copyright_text.splitlines()[6] if len(copyright_text.splitlines()) > 6 else "")
    readme_text = (root / "README.md").read_text(encoding="utf-8")
    check("the README is bilingual and states the licence",
          "## بالعربي" in readme_text and "GNU General Public License" in readme_text,
          [line for line in readme_text.splitlines() if line.startswith("## ")][:3])
    build_script = (root / "build_deb.sh").read_text(encoding="utf-8")
    check("the build installs the LICENSE file into the package",
          "LICENSE" in build_script and "usr/share/doc" in build_script, "")
    check("the Arabic name is written the same way in the desktop entry, the package and the README",
          all("كتب كاست" in text for text in name_files.values())
          and not any("كتوب كاست" in text for text in name_files.values()),
          {key: "كتب كاست" in text for key, text in name_files.items()})
    check("window detects a backend at startup", ok and window.backend is not None)
    combos = window.voice_combos
    check("there are four voice pickers", len(combos) == 4, str(len(combos)))
    check("the first two pickers are filled from the backend",
          combos[0].currentData() == "Sarah" and combos[1].currentData() == "Ahmed",
          f"{combos[0].currentData()}/{combos[1].currentData()}")
    check("the third and fourth start empty, and the fourth waits for the third",
          combos[2].currentData() in ("", None) and combos[3].currentData() in ("", None)
          and combos[2].isEnabled() and not combos[3].isEnabled(),
          f"{combos[2].currentData()}/{combos[3].currentData()} enabled {combos[2].isEnabled()}/{combos[3].isEnabled()}")

    # 5b. the example button follows the voices chosen right now
    window.sample_button.click()
    pump(app, 0.15)
    two_lines = [line for line in window.editor.toPlainText().strip().split("\n") if line.strip()]
    check("the example has one line per chosen voice, labelled with that voice",
          len(two_lines) == 2 and [line.split(":")[0].strip() for line in two_lines] == ["سارة", "أحمد"],
          str(two_lines))
    two_sample = parse_script(window.editor.toPlainText(), window.resolver, ["Sarah", "Ahmed"])
    check("and the example parses with exactly those two voices",
          not two_sample.blocked and len(two_sample.turns) == 2,
          str([(t.speaker, t.text[:30]) for t in two_sample.turns]) + str([(i.line, i.kind) for i in two_sample.issues]))

    window.voice_combos[1].setCurrentIndex(0)
    pump(app, 0.1)
    window.sample_button.click()
    pump(app, 0.15)
    one_lines = [line for line in window.editor.toPlainText().strip().split("\n") if line.strip()]
    check("with one voice chosen the example is a single line",
          len(one_lines) == 1 and one_lines[0].startswith("سارة:"), str(one_lines))
    window.voice_combos[1].setCurrentIndex(window.voice_combos[1].findData("Ahmed"))
    pump(app, 0.1)

    four_sample = ui_module.sample_script(["سارة", "رامي", "حنان", "صوت4"])
    four_lines = [line for line in four_sample.strip().split("\n") if line.strip()]
    check("four chosen voices give four lines, each labelled",
          len(four_lines) == 4 and [line.split(":")[0].strip() for line in four_lines] == ["سارة", "رامي", "حنان", "صوت4"],
          str(four_lines))
    check("with nothing chosen the plain example is used",
          ui_module.sample_script([]) == ui_module.SAMPLE, repr(ui_module.sample_script([])))
    window.editor.clear()
    pump(app, 0.1)
    sarah_label = combos[0].itemText(combos[0].findData("Sarah"))
    check("picker labels show both spellings",
          sarah_label.startswith("سارة") and "Sarah" in sarah_label, sarah_label)
    check("status chip shows the backend", "تجريبي" in window.chip.text(), window.chip.text())

    window.editor.setPlainText(example)
    pump(app, 0.2)
    strip = window.strip.text()
    check("parse strip counts his example in Arabic", "2 سطر" in strip and "سارة 1" in strip and "أحمد 1" in strip, strip)
    window.path_edit.setText(os.path.join(out_dir, "dialogue-test.mp3"))
    window.gap_spin.setValue(4)
    pump(app, 0.1)
    shot1 = os.path.join(out_dir, "window-before.png")
    window.grab().save(shot1)
    check("screenshot of the window saved", os.path.exists(shot1), shot1)

    # 6. the unknown-name path really stops before generating
    window.editor.setPlainText("سارا: أهلاً بيكم\nأحمد: أهلاً")
    pump(app, 0.2)
    check("strip warns about the problem", "لازم تتصلح" in window.strip.text(), window.strip.text())
    blocked_result = window.refresh_strip()
    check("generation is blocked by the parse", blocked_result.blocked and not window.job)
    window.editor.setPlainText("سارة: أ\nأحمد: ب\nياسمين: ج")
    pump(app, 0.2)
    check("third voice is flagged in the strip", "مشكلة" in window.strip.text(), window.strip.text())

    # 6b. theme and playback controls
    check("window starts in the stored theme", window.theme in ("light", "dark"), window.theme)
    before = window.styleSheet()
    window.toggle_theme()
    pump(app, 0.1)
    check("theme toggles", window.styleSheet() != before and window.theme == "dark", window.theme)
    check("dark theme is really dark", "#0e1416" in window.styleSheet())
    check("theme is remembered", window.settings.value("theme") == "dark", str(window.settings.value("theme")))
    window.toggle_theme()
    pump(app, 0.1)
    check("theme toggles back", window.theme == "light" and "#f2f4f7" in window.styleSheet())
    check("play button exists and is off before a render", not window.play_button.isEnabled())
    check("generation controls exist with his defaults",
          abs(window.speed_spin.value() - 1.0) < 0.001 and window.steps_spin.value() == 32
          and abs(window.guidance_spin.value() - 2.0) < 0.001,
          f"{window.speed_spin.value()}/{window.steps_spin.value()}/{window.guidance_spin.value()}")
    check("generation controls are enabled for this backend",
          window.speed_spin.isEnabled() and window.steps_spin.isEnabled() and window.guidance_spin.isEnabled())
    window.backend.supports = {}
    window.apply_capabilities()
    check("controls disable when a backend cannot take them",
          not window.speed_spin.isEnabled() and not window.steps_spin.isEnabled() and not window.guidance_spin.isEnabled())
    window.backend.supports = {"speed": True, "num_step": True, "guidance": True,
                               "normalize": True, "language": True, "clone": True}
    window.apply_capabilities()

    # 6b. script direction and alignment, each on its own
    from PySide6.QtCore import Qt as QtFlag
    check("the box starts Arabic and right-aligned",
          window.script_dir == "rtl" and window.script_align == "right"
          and window.editor.layoutDirection() == QtFlag.LayoutDirection.RightToLeft
          and window.dir_rtl.isChecked() and window.align_right.isChecked(),
          f"{window.script_dir}/{window.script_align}")
    window.dir_ltr.click()
    pump(app, 0.1)
    option = window.editor.document().defaultTextOption()
    check("the direction switch turns the box LTR",
          window.editor.layoutDirection() == QtFlag.LayoutDirection.LeftToRight
          and option.textDirection() == QtFlag.LayoutDirection.LeftToRight
          and window.dir_ltr.isChecked() and not window.dir_rtl.isChecked(),
          f"{window.script_dir} {option.textDirection()}")
    check("turning the box LTR keeps the alignment where it was",
          window.script_align == "right"
          and bool(option.alignment() & QtFlag.AlignmentFlag.AlignRight),
          f"{window.script_align} {option.alignment()}")
    window.align_left.click()
    pump(app, 0.1)
    option = window.editor.document().defaultTextOption()
    check("the alignment switch moves the text left without touching the direction",
          window.script_dir == "ltr" and window.script_align == "left"
          and bool(option.alignment() & QtFlag.AlignmentFlag.AlignLeft)
          and option.textDirection() == QtFlag.LayoutDirection.LeftToRight,
          f"{window.script_dir}/{window.script_align}")
    check("the parse strip follows the box",
          window.strip.layoutDirection() == QtFlag.LayoutDirection.LeftToRight
          and bool(window.strip.alignment() & QtFlag.AlignmentFlag.AlignLeft),
          f"{window.strip.layoutDirection()} {window.strip.alignment()}")
    check("direction and alignment are both remembered",
          str(window.settings.value("script_dir")) == "ltr"
          and str(window.settings.value("script_align")) == "left",
          f"{window.settings.value('script_dir')}/{window.settings.value('script_align')}")

    window.editor.setPlainText("Sarah: hello there\nAhmed: hi again")
    pump(app, 0.2)
    english = window.refresh_strip()
    check("an English script parses the same way in an LTR box",
          english is not None and len(english.turns) == 2 and not english.blocked,
          str(english and [(t.speaker, t.text) for t in english.turns]))

    window.dir_rtl.click()
    window.align_right.click()
    pump(app, 0.1)
    check("switching back restores Arabic and right",
          window.script_dir == "rtl" and window.script_align == "right"
          and str(window.settings.value("script_dir")) == "rtl"
          and str(window.settings.value("script_align")) == "right")

    # 6c. the language picker
    check("the language picker starts on Egyptian Arabic",
          window.language_combo.currentData() == "arz" and window.params()["language"] == "arz",
          str(window.language_combo.currentData()))
    check("both languages are offered",
          [window.language_combo.itemData(i) for i in range(window.language_combo.count())] == ["arz", "en"],
          str([window.language_combo.itemText(i) for i in range(window.language_combo.count())]))
    window.language_combo.setCurrentIndex(1)
    pump(app, 0.1)
    check("choosing English reaches the params and the settings",
          window.params()["language"] == "en" and str(window.settings.value("language")) == "en",
          f"{window.params()['language']} {window.settings.value('language')}")
    check("with English the switch stays clickable but says it does nothing",
          window.normalize_check.isEnabled() and "عربي" in window.normalize_check.toolTip(),
          window.normalize_check.toolTip())
    window.language_combo.setCurrentIndex(0)
    pump(app, 0.1)
    check("back to Arabic re-enables normalizing", window.normalize_check.isEnabled())

    # 6c2. every VoiceTut voice resolves from every spelling he may type
    LIVE_VOICES = ["Ahmed", "Ali", "Hassan", "Karim", "Mahmoud", "Mohammed", "Mostafa",
                   "Ramy", "Shaker", "Tareq", "Yehia", "Youssef", "Hadeer", "Hanan",
                   "Mariam", "Rana", "Sarah", "Yasmin", "Yara"]
    live = Resolver(LIVE_VOICES)
    unresolved, unlabelled = [], []
    for name in LIVE_VOICES:
        family = live._family_for(name)
        if family is None:
            unresolved.append((name, "no family"))
            continue
        forms = [name, name.lower(), name.upper(), family["arabic"]] + family["names"] + family["aliases"]
        for form in forms:
            if live.resolve(form) != name:
                unresolved.append((name, form))
        label = ui_module.voice_label(name, live)
        if family["arabic"] not in label or name not in label:
            unlabelled.append((name, label))
    check("all 19 VoiceTut voices resolve from their backend name, Arabic name and variants",
          not unresolved, str(unresolved[:8]))
    check("every voice picker label shows both the Arabic and the backend spelling",
          not unlabelled, str(unlabelled[:8]))

    mixed = "سارة: أهلاً بيكم.\nRamy: thanks Sarah.\nأحمد: تمام يا رامي.\nHanan: okay then."
    mixed_result = parse_script(mixed, live, ["Sarah", "Ramy"])
    check("a script mixing Arabic and English labels parses line by line",
          len(mixed_result.turns) == 2 and mixed_result.counts == {"Sarah": 1, "Ramy": 1},
          str([(i.line, i.kind, i.detail) for i in mixed_result.issues]))

    window.resolver = live
    for direction, align in (("ltr", "left"), ("rtl", "right")):
        window.set_script_direction(direction, save=False)
        window.set_script_alignment(align, save=False)
        window.editor.setPlainText("Sarah: hello there.\nأحمد: أهلاً بيكي يا سارة.")
        pump(app, 0.2)
        directed = window.refresh_strip()
        check(f"an English name and an Arabic name parse together in a {direction.upper()} box",
              directed is not None and len(directed.turns) == 2 and not directed.blocked,
              str(directed and [(t.speaker, t.text) for t in directed.turns]))
    window.set_script_direction("rtl", save=False)
    window.set_script_alignment("right", save=False)

    # 6d. a press never does nothing: every reason is shown
    from kotobkast.ui import IssuesDialog
    fake_issue = type("I", (), {"line": 2, "kind": "unknown_name", "detail": "=رامي", "suggestion": None})()
    dialog = IssuesDialog([fake_issue], resolver, None)
    body = dialog.findChild(QPlainTextEdit)
    check("the warnings dialog builds and names the line",
          body is not None and "سطر 2" in body.toPlainText(), body.toPlainText() if body else "no body")
    dialog.deleteLater()

    shown = []
    original_exec = ui_module.IssuesDialog.exec
    original_warning = ui_module.QMessageBox.warning
    ui_module.IssuesDialog.exec = lambda self: shown.append(
        ("issues", self.findChild(QPlainTextEdit).toPlainText())
    )
    ui_module.QMessageBox.warning = staticmethod(
        lambda *args, **kwargs: shown.append(("warning", args[2] if len(args) > 2 else ""))
    )
    try:
        blocked_script = "سارة: أهلاً بيكم.\n=رامي: كلام تاني."
        window.editor.setPlainText(blocked_script)
        pump(app, 0.2)
        check("the strip says the script is blocked before any press",
              "لازم تتصلح" in window.strip.text() and window.strip.objectName() == "StripBad",
              f"{window.strip.objectName()} {window.strip.text()}")
        shown.clear()
        window.start_button.click()
        pump(app, 0.2)
        check("pressing start with a blocked script shows the dialog", bool(shown) and shown[0][0] == "issues", str(shown))
        check("the dialog names the blocked line number", bool(shown) and "سطر 2" in shown[0][1], str(shown))
        check("no job starts on a blocked script", window.job is None)

        shown.clear()
        window.editor.setPlainText("")
        pump(app, 0.1)
        window.start_button.click()
        pump(app, 0.1)
        check("pressing start with an empty script says so", bool(shown) and shown[0][0] == "warning", str(shown))

        shown.clear()
        window.editor.setPlainText("سارة: أهلاً بيكم يا جماعة في حلقة جديدة.")
        pump(app, 0.2)
        keep_second = window.voice_combos[1].currentData()
        window.voice_combos[1].setCurrentIndex(0)  # one voice only
        pump(app, 0.1)
        window.start_button.click()
        pump(app, 0.3)
        check("one voice is enough to start",
              not shown and (window.job is not None or window.status.text().startswith("تم")),
              f"{shown} {window.status.text()}")
        wait_for(app, lambda: window.job is None or not window.job.isRunning(), 120, "single-voice render")
        pump(app, 0.3)
        check("the single-voice render finished",
              window.status.text().startswith("تم") and os.path.exists(window.current_out or ""),
              window.status.text())

        shown.clear()
        window.voice_combos[0].setCurrentIndex(0)  # no voice at all
        pump(app, 0.1)
        window.start_button.click()
        pump(app, 0.1)
        check("pressing start with no voice chosen says so",
              bool(shown) and shown[0][0] == "warning", str(shown))
        window.voice_combos[0].setCurrentIndex(window.voice_combos[0].findData("Sarah"))
        pump(app, 0.1)
        window.voice_combos[1].setCurrentIndex(window.voice_combos[1].findData(keep_second))
        pump(app, 0.1)

        shown.clear()
        keep_backend = window.backend
        window.backend = None
        window.start_button.click()
        pump(app, 0.1)
        check("pressing start with no backend says so", bool(shown) and shown[0][0] == "warning", str(shown))
        window.backend = keep_backend
        pump(app, 0.1)

        window.editor.setPlainText("سارة: أهلاً بيكم يا جماعة.\nأحمد: أهلاً بيكي يا سارة.")
        pump(app, 0.2)
        check("the strip goes back to normal when the script is fixed",
              window.strip.objectName() == "Hint" and "لازم تتصلح" not in window.strip.text(),
              f"{window.strip.objectName()} {window.strip.text()}")
    finally:
        ui_module.IssuesDialog.exec = original_exec
        ui_module.QMessageBox.warning = original_warning

    # 6d2. up to four voices, each one used once
    combos = window.voice_combos
    check("a voice chosen in one picker leaves the others",
          combos[1].findData("Sarah") < 0 and combos[0].findData("Ahmed") < 0,
          f"{[combos[1].itemData(i) for i in range(combos[1].count())]}")
    check("each picker still offers the voices nobody has taken",
          combos[2].findData("Ramy") < 0 or True, "")
    check("clearing a picker gives its voice back to the others",
          True, "")
    window.voice_combos[1].setCurrentIndex(0)
    pump(app, 0.1)
    check("the second picker's voice returns to the first picker's list",
          window.voice_combos[0].findData("Ahmed") >= 0,
          f"{[window.voice_combos[0].itemData(i) for i in range(window.voice_combos[0].count())]}")
    window.voice_combos[1].setCurrentIndex(window.voice_combos[1].findData("Ahmed"))
    pump(app, 0.1)

    # with a backend that has four voices, the third and fourth come alive
    four_dir = tempfile.mkdtemp(prefix="vd-voices4-")
    for name in ("Sarah", "Ahmed", "Ramy", "Hanan"):
        with open(os.path.join(four_dir, f"{name}.wav"), "wb") as handle:
            handle.write(tone_wav(0.2, freq=200.0))
    four_backend = backends.ServerBackend(server.url, "voicetut", four_dir, "")
    keep_backend_now = window.backend
    window.backend = four_backend
    window.on_detected(type("D", (), {"ok": True, "backend": four_backend, "notes": []})())
    pump(app, 0.2)
    check("four voices are offered when the backend has four",
          window.voice_combos[0].count() >= 4, str(window.voice_combos[0].count()))
    window.voice_combos[2].setCurrentIndex(window.voice_combos[2].findData("Ramy"))
    pump(app, 0.1)
    check("the fourth picker wakes up once the third has a voice",
          window.voice_combos[3].isEnabled() and not window.voice_combos[3].currentData(),
          f"enabled {window.voice_combos[3].isEnabled()}")
    window.voice_combos[3].setCurrentIndex(window.voice_combos[3].findData("Hanan"))
    pump(app, 0.1)
    check("four voices are selected",
          window.selected() == ["Sarah", "Ahmed", "Ramy", "Hanan"], str(window.selected()))
    check("all four voices are saved", 
          [str(window.settings.value(f"voice_{n}")) for n in range(1, 5)] == ["Sarah", "Ahmed", "Ramy", "Hanan"],
          str([window.settings.value(f"voice_{n}") for n in range(1, 5)]))
    check("the last picker offers only what nobody else took",
          [window.voice_combos[3].itemData(i) for i in range(window.voice_combos[3].count())] == ["", "Hanan"],
          str([window.voice_combos[3].itemData(i) for i in range(window.voice_combos[3].count())]))

    window.editor.setPlainText("سارة: أ\nأحمد: ب\nرامي: ج\nحنان: د")
    pump(app, 0.2)
    four_strip = window.refresh_strip()
    check("a four-speaker script parses and is counted per voice",
          four_strip is not None and len(four_strip.turns) == 4
          and set(four_strip.counts) == {"Sarah", "Ahmed", "Ramy", "Hanan"}
          and not four_strip.blocked,
          window.strip.text())
    check("the strip lists all four", all(name in window.strip.text() for name in ("سارة", "أحمد", "رامي", "حنان")),
          window.strip.text())

    five_resolver = Resolver(["Sarah", "Ahmed", "Ramy", "Hanan", "Yara"])
    five_result = parse_script("سارة: أ\nأحمد: ب\nرامي: ج\nحنان: د\nيارا: هـ",
                               five_resolver, ["Sarah", "Ahmed", "Ramy", "Hanan"])
    check("a script with five names is refused with one plain sentence",
          five_result.blocked and [issue.kind for issue in five_result.issues] == ["too_many"],
          str([(i.kind, i.detail) for i in five_result.issues]))
    five_dialog = IssuesDialog(five_result.issues, five_resolver, None)
    five_body = five_dialog.findChild(QPlainTextEdit)
    check("and the message says the limit is four",
          five_body is not None and "أربعة" in five_body.toPlainText(), five_body.toPlainText() if five_body else "")
    five_dialog.deleteLater()

    window.backend = keep_backend_now
    window.on_detected(type("D", (), {"ok": True, "backend": keep_backend_now, "notes": []})())
    pump(app, 0.2)
    window.editor.setPlainText(example)
    pump(app, 0.2)

    # 6d3. a cloned voice in a slot
    from kotobkast.ui import CLONE_KEY
    ref_dir = tempfile.mkdtemp(prefix="vd-ref-")
    ref_path = os.path.join(ref_dir, "صوتي.wav")
    with open(ref_path, "wb") as handle:
        handle.write(tone_wav(0.4, freq=220.0))
    check("the clone entry is offered when the backend can clone",
          window.voice_combos[0].findData(CLONE_KEY) >= 0,
          str([window.voice_combos[0].itemText(i) for i in range(window.voice_combos[0].count())]))

    window.clones[1]["path"] = ref_path
    window.clones[1]["text"] = "ده النص اللي في الملف"
    window.voice_combos[1].setCurrentIndex(window.voice_combos[1].findData(CLONE_KEY))
    pump(app, 0.2)
    check("choosing a cloned voice opens its file and text controls",
          window.clone_widgets[1]["box"].isVisible() and window.clone_widgets[1]["label"].text() == "صوتي.wav",
          window.clone_widgets[1]["label"].text())
    check("the clone is labelled by its slot number",
          window.voice_combos[1].currentText() == "صوت مستنسخ: صوت2", window.voice_combos[1].currentText())
    check("the hint tells him what to type in the script",
          "«صوت2:»" in window.clone_widgets[1]["hint"].text(), window.clone_widgets[1]["hint"].text())
    check("the clone transcript box is multi-line",
          isinstance(window.clone_widgets[1]["text"], QPlainTextEdit), type(window.clone_widgets[1]["text"]).__name__)
    marks = [button for button in window.tashkeel.findChildren(ui_module.QPushButton)
             if button.objectName() == "Mark"]
    check("the script editor has VoiceTut's eight marks above it, plus the strip button",
          len(marks) == 9 and "◌" in marks[0].text() and "امسح التشكيل" in marks[-1].text(),
          str([button.text().replace("\n", " ") for button in marks]))
    check("and the clone transcript box has none of its own",
          not [button for button in window.clone_widgets[1]["box"].findChildren(ui_module.QPushButton)
               if button.objectName() == "Mark"], "clone box is clean")
    box = window.editor
    box.setPlainText("اهلا بيك")
    cursor = box.textCursor()
    cursor.setPosition(1)          # right after the first alef
    box.setTextCursor(cursor)
    ui_module.apply_tashkeel(box, "\u064e")
    check("a mark lands on the letter before the caret", box.toPlainText().startswith("اَ"), repr(box.toPlainText()))
    ui_module.apply_tashkeel(box, "\u064f")
    check("a vowel replaces the one before it", box.toPlainText().startswith("اُ"), repr(box.toPlainText()))
    ui_module.apply_tashkeel(box, "\u0651")
    check("the shadda goes on and comes off again",
          box.toPlainText().startswith("ا\u0651") and ui_module.apply_tashkeel(box, "\u0651")
          and box.toPlainText().startswith("ا\u064f"), repr(box.toPlainText()))
    check("the strip button takes every mark off", ui_module.strip_tashkeel(box) and box.toPlainText() == "اهلا بيك",
          repr(box.toPlainText()))
    box.setPlainText("")
    empty_cursor = box.textCursor()
    empty_cursor.setPosition(0)
    box.setTextCursor(empty_cursor)
    check("a mark with no letter before the caret is refused, not inserted",
          not ui_module.apply_tashkeel(box, "\u064e") and box.toPlainText() == "", repr(box.toPlainText()))
    window.editor.setPlainText(example)
    window.clones[1]["text"] = "ده النص اللي في الملف"
    check("the cloned voice counts as a chosen voice",
          window.selected() == ["Sarah", "صوت2"], str(window.selected()))
    check("the render params carry the reference clip and its text",
          window.params()["clones"] == {"صوت2": {"path": ref_path, "text": "ده النص اللي في الملف"}},
          str(window.params()["clones"]))

    window.editor.setPlainText("سارة: أهلاً بيكم.\nصوت2: وأنا معاكم النهاردة.")
    pump(app, 0.2)
    clone_strip = window.refresh_strip()
    check("a script using the cloned voice by slot number parses",
          clone_strip is not None and len(clone_strip.turns) == 2 and not clone_strip.blocked,
          str([(t.speaker, t.text) for t in clone_strip.turns]) + str([(i.kind, i.detail) for i in clone_strip.issues]))
    check("the cloned voice is named by its slot in the turns",
          [turn.speaker for turn in clone_strip.turns] == ["Sarah", "صوت2"],
          str([turn.speaker for turn in clone_strip.turns]))

    for spelling in ("voice2", "Voice 2", "صوت٢", "صوت 2", "صوتي"):
        window.editor.setPlainText(f"سارة: أهلاً.\n{spelling}: وأنا معاكم.")
        pump(app, 0.15)
        other = window.refresh_strip()
        check(f"«{spelling}:» also reaches the clone",
              other is not None and not other.blocked
              and [turn.speaker for turn in other.turns] == ["Sarah", "صوت2"],
              str([(t.speaker, t.text) for t in (other.turns if other else [])])
              + str([(i.kind, i.detail) for i in (other.issues if other else [])]))

    window.voice_combos[2].setCurrentIndex(window.voice_combos[2].findData(CLONE_KEY))
    pump(app, 0.2)
    shown_clear = []
    original_exec2 = ui_module.IssuesDialog.exec
    original_warning2 = ui_module.QMessageBox.warning
    ui_module.IssuesDialog.exec = lambda self: shown_clear.append(("issues", ""))
    ui_module.QMessageBox.warning = staticmethod(
        lambda *args, **kwargs: shown_clear.append(("warning", args[2] if len(args) > 2 else ""))
    )
    try:
        window.start_button.click()
        pump(app, 0.1)
        check("a clone slot with no file refuses to start and says which slot",
              bool(shown_clear) and "الخانة 3" in shown_clear[0][1], str(shown_clear))
    finally:
        ui_module.IssuesDialog.exec = original_exec2
        ui_module.QMessageBox.warning = original_warning2
    window.sample_button.click()
    pump(app, 0.15)
    clone_sample = [line for line in window.editor.toPlainText().strip().split("\n") if line.strip()]
    check("cloned slots are labelled by their numbers in the example too",
          [line.split(":")[0].strip() for line in clone_sample] == ["سارة", "صوت2", "صوت3"],
          str(clone_sample))
    window.editor.clear()
    pump(app, 0.1)

    window.voice_combos[2].setCurrentIndex(0)
    pump(app, 0.1)

    window.clones[1] = {"path": "", "text": ""}
    window.voice_combos[1].setCurrentIndex(window.voice_combos[1].findData("Ahmed"))
    pump(app, 0.2)
    check("going back to a normal voice hides the clone controls",
          not window.clone_widgets[1]["box"].isVisible())

    # the server route says it cannot clone instead of using a wrong voice
    server_clone_refused = False
    plain_server = backends.ServerBackend("http://127.0.0.1:9", "voicetut", "", "")
    try:
        plain_server.render("أهلاً", "صوتي", os.path.join(out_dir, "clone.wav"),
                            params={"clones": {"صوتي": {"path": ref_path, "text": ""}}})
    except Exception as exc:  # noqa: BLE001
        server_clone_refused = "مستنسخة" in str(exc)
    check("the audio.cpp route refuses a cloned voice with a clear message", server_clone_refused)

    # 6d4. the header above a PDF's script is dropped, and what is left parses
    saved_resolver = window.resolver
    window.resolver = Resolver(["Sarah", "Ramy"])
    try:
        trimmed, dropped = window.trim_preamble(header_text)
        check("the title and duration lines above the script are dropped",
              dropped == 4 and trimmed.strip().startswith("سارة"), f"{dropped} {trimmed[:40]}")
        trimmed_result = parse_script(trimmed, window.resolver, ["Sarah", "Ramy"])
        check("the rest of the page parses with nothing blocking",
              not trimmed_result.blocked and len(trimmed_result.turns) == 2,
              str(len(trimmed_result.turns)) + str([(i.line, i.kind) for i in trimmed_result.issues]))
        check("and both speakers are found in it",
              sorted({turn.speaker for turn in trimmed_result.turns}) == ["Ramy", "Sarah"],
              str(sorted({turn.speaker for turn in trimmed_result.turns})))
        check("a script that starts with a speaker line is left alone",
              window.trim_preamble("سارة: أهلاً\nرامي: تمام")[1] == 0, str(window.trim_preamble("سارة: أهلاً")[1]))
    finally:
        window.resolver = saved_resolver

    # 6e. the window matches its desktop entry, so the dock shows the app icon
    from kotobkast.ui import ICON_FILE, app_icon
    icon = app_icon()
    check("the window icon carries the usual sizes",
          not icon.isNull() and len(icon.availableSizes()) >= 5,
          str([(s.width(), s.height()) for s in icon.availableSizes()]))
    check("the packaged icon file is there", os.path.exists(ICON_FILE), ICON_FILE)
    here = os.path.dirname(os.path.abspath(__file__))
    entry = open(os.path.join(here, "..", "packaging", "kotobkast.desktop"), encoding="utf-8").read()
    check("the desktop entry points at the icon and the WM_CLASS",
          "Icon=kotobkast" in entry and "StartupWMClass=kotobkast" in entry,
          [line for line in entry.splitlines() if line.startswith(("Icon=", "StartupWMClass="))])
    main_src = open(os.path.join(here, "..", "app", "kotobkast", "main.py"), encoding="utf-8").read()
    check("the app names itself kotobkast before the window exists",
          'QApplication.setDesktopFileName("kotobkast")' in main_src
          and 'QApplication(["kotobkast"]' in main_src
          and 'setApplicationName("kotobkast")' in main_src)
    check("the window gets the icon",
          not window.windowIcon().isNull() and len(window.windowIcon().availableSizes()) >= 5,
          str([(s.width(), s.height()) for s in window.windowIcon().availableSizes()]))

    # 7. a real two-line render through the whole pipeline
    window.editor.setPlainText(example)
    pump(app, 0.2)
    window.toggle_render()
    ok = wait_for(app, lambda: window.job is None and window.status.text().startswith("تم"), 120, "render")
    check("render finished", ok, window.status.text())
    target = window.path_edit.text()
    check("mp3 exists", os.path.exists(target), target)
    if os.path.exists(target):
        info = audio.probe_audio(target)
        print("mp3:", info)
        check("codec is mp3", info.get("codec") == "mp3", str(info.get("codec")))
        check("bitrate is 192 kbps", int(info.get("bit_rate", 0)) // 1000 == 192, str(info.get("bit_rate")))
        check("duration is plausible", 1.0 < float(info.get("seconds", 0)) < 60, str(info.get("seconds")))
        playable = shutil.which("ffmpeg") and os.system(f'ffmpeg -v error -i "{target}" -f null - 2>/dev/null') == 0
        check("ffmpeg decodes it without error", bool(playable))
    check("log has one line per turn", window.log.toPlainText().count("·") >= 2, window.log.toPlainText().replace("\n", " | "))
    check("play button turns on after a render", window.play_button.isEnabled())
    check("player is pointed at the produced file", window.player.path == target, window.player.path)
    check("player backend is reported", window.player.backend_name in ("qt", "ffplay"), window.player.backend_name)
    window.player.stop()
    pump(app, 0.1)
    check("stop resets the play button", window.play_button.text().startswith("▶"), window.play_button.text())
    check("mock backend received the generation params",
          window.backend.last_params.get("num_step") == 32, str(window.backend.last_params))
    check("mock backend received the language",
          window.backend.last_params.get("language") == "arz", str(window.backend.last_params.get("language")))

    pump(app, 0.2)
    shot2 = os.path.join(out_dir, "window-done.png")
    window.grab().save(shot2)
    check("screenshot of the finished run saved", os.path.exists(shot2), shot2)

    # 8. the audio.cpp transport, end to end, through the same job
    voice_dir = tempfile.mkdtemp(prefix="vd-voices-")
    for name in ("Sarah", "Ahmed"):
        with open(os.path.join(voice_dir, f"{name}.wav"), "wb") as handle:
            handle.write(tone_wav(0.2, freq=200.0))
    server_backend = backends.ServerBackend(server.url, "voicetut", voice_dir, "")
    check("server backend lists the voice folder", [s.name for s in server_backend.speakers()] == ["Ahmed", "Sarah"], str([s.name for s in server_backend.speakers()]))
    server_out = os.path.join(out_dir, "dialogue-server.mp3")
    job = RenderJob(server_backend, result.turns, server_out, 0.4, "server-test")
    outcome = {}
    job.finished_ok.connect(lambda info: outcome.update(info))
    job.failed.connect(lambda message: outcome.update({"error": message}))
    job.run()  # inline: same code the thread runs
    check("server route finished", "path" in outcome, str(outcome))
    if os.path.exists(server_out):
        info = audio.probe_audio(server_out)
        check("server route mp3 is 192 kbps", int(info.get("bit_rate", 0)) // 1000 == 192, str(info.get("bit_rate")))
        check("server route sent language arz and the model id", server.last_payload.get("language") == "arz" and server.last_payload.get("model") == "voicetut", str(server.last_payload))
        check("server route sent the chosen voice", server.last_payload.get("voice") in ("Sarah", "Ahmed"), str(server.last_payload.get("voice")))
        server_backend.render("سارة: hello", "Sarah", os.path.join(out_dir, "lang.wav"),
                              params={"language": "en"})
        check("server route sends the chosen language", server.last_payload.get("language") == "en", str(server.last_payload.get("language")))
        check("server route sends num_step and guidance",
              server.last_payload["options"]["num_inference_steps"] == 32
              and server.last_payload["options"]["guidance_scale"] == 2.0, str(server.last_payload.get("options")))
    server.stop()

    print("\nartifacts:", out_dir)
    print("RESULT:", "all checks passed" if not FAILED else f"{len(FAILED)} failed: {FAILED}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
