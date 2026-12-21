"""Playback for the finished file.

QtMultimedia when it is present, otherwise ffplay. ffmpeg is already a
dependency of the package, and ffplay ships with it, so the fallback needs
nothing new installed. The chosen path is reported in `backend_name`.
"""

from __future__ import annotations

import os
import shutil
import time

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

try:  # QtMultimedia is a separate package on Debian/Ubuntu
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

    HAVE_QT_MULTIMEDIA = True
except Exception:  # noqa: BLE001 - fall back to ffplay
    HAVE_QT_MULTIMEDIA = False


class Player(QObject):
    position = Signal(float, float)  # seconds played, seconds total (0 when unknown)
    playing = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = ""
        self.total = 0.0
        self.backend_name = "qt" if HAVE_QT_MULTIMEDIA else "ffplay"
        self._proc = None
        self._started_at = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)

        if HAVE_QT_MULTIMEDIA:
            self._audio = QAudioOutput(self)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio)
            self._player.positionChanged.connect(self._qt_position)
            self._player.durationChanged.connect(self._qt_duration)
            self._player.playbackStateChanged.connect(self._qt_state)
        else:
            self._player = None

    # ------------------------------------------------------------------ api
    def load(self, path: str, seconds: float = 0.0):
        self.stop()
        self.path = path or ""
        self.total = float(seconds or 0.0)
        if self._player is not None and self.path and os.path.exists(self.path):
            self._player.setSource(self.path)
        self.position.emit(0.0, self.total)

    def play(self) -> bool:
        if not self.path or not os.path.exists(self.path):
            return False
        self.stop()
        if self._player is not None:
            self._player.setPosition(0)
            self._player.play()
            self._timer.start()
            return True
        ffplay = shutil.which("ffplay")
        if not ffplay:
            return False
        self._proc = QProcess(self)
        self._proc.start(ffplay, ["-nodisp", "-autoexit", "-loglevel", "quiet", self.path])
        self._started_at = time.time()
        self._timer.start()
        self.playing.emit(True)
        return True

    def stop(self):
        self._timer.stop()
        if self._player is not None:
            self._player.stop()
        if self._proc is not None:
            self._proc.kill()
            self._proc.waitForFinished(1500)
            self._proc = None
        self.playing.emit(False)
        self.position.emit(0.0, self.total)

    def is_playing(self) -> bool:
        if self._player is not None:
            return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    # ------------------------------------------------------------------ internals
    def _tick(self):
        if self._player is not None:
            return  # Qt reports positions itself
        if self._proc is None:
            self._timer.stop()
            return
        if self._proc.state() == QProcess.ProcessState.NotRunning:
            self._timer.stop()
            self._proc = None
            self.playing.emit(False)
            self.position.emit(0.0, self.total)
            return
        played = time.time() - self._started_at
        self.position.emit(played, self.total)

    def _qt_position(self, milliseconds):
        self.position.emit(milliseconds / 1000.0, self.total)

    def _qt_duration(self, milliseconds):
        if milliseconds:
            self.total = milliseconds / 1000.0

    def _qt_state(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        if not playing:
            self._timer.stop()
        self.playing.emit(playing)
        if state == QMediaPlayer.PlaybackState.StoppedState:
            self.position.emit(0.0, self.total)
