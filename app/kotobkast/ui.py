"""Main window: Arabic RTL, up to four voice pickers (any slot can be a cloned voice), script box, progress, cancel."""

from __future__ import annotations

import os
import re
import tempfile
import time
import unicodedata
from string import Template

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QThread,
    Property,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPolygon,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QProxyStyle,
    QStyle,
    QScrollArea,
    QSizePolicy,
    QStyleOptionSpinBox,
    QDoubleSpinBox,
    QSpinBox,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__, backends
from .audio import AudioError, join_wavs, probe_audio as audio_probe, to_mp3
from .fileload import LoadError, load_any
from .parse import LINE_RE, Resolver, ar_key, lat_key, parse_script
from .player import Player

APP_NAME = "KotobKast"
CLONE_KEY = "__clone__"
AUDIO_FILTER = "ملفات صوتية (*.wav *.mp3 *.flac *.ogg *.m4a *.opus *.aac);;كل الملفات (*)"
ICON_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")


ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def voice_label(name: str, resolver=None) -> str:
    """What a voice picker shows: the Arabic name and the backend name.

    Both spellings are shown so it is obvious what can be typed in the script.
    """
    arabic = resolver.display_ar(name) if resolver is not None else name
    return name if arabic == name else f"{arabic} ({name})"


def app_icon() -> QIcon:
    """The window icon, built with one pixmap per size.

    A QIcon made from a single file leaves the window manager nothing to put in
    _NET_WM_ICON, so the icon is assembled explicitly: the installed theme
    first, then the PNG that ships inside the package.
    """
    icon = QIcon()
    theme = QIcon.fromTheme("kotobkast")
    if not theme.isNull():
        for size in theme.availableSizes():
            icon.addPixmap(theme.pixmap(size))
    if icon.isNull() and os.path.exists(ICON_FILE):
        source = QPixmap(ICON_FILE)
        if not source.isNull():
            for size in ICON_SIZES:
                icon.addPixmap(
                    source.scaled(
                        size,
                        size,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
    return icon
SAMPLE = (
    "سارة: أهلاً بيكم يا جماعة في حلقة جديدة.\n"
    "أحمد: أهلاً بيكي يا سارة وبكل المستمعين.\n"
)
# One line per chosen voice, in this order, so a two-voice example reads as a
# short exchange and a four-voice one as a small round table.
SAMPLE_LINES = (
    "أهلاً بيكم في حلقة جديدة، موضوع النهاردة حاجة بسيطة وبتأثر في يومنا كله.",
    "أهلاً بيكم، إيه موضوع النهاردة بالظبط؟",
    "الموضوع عن الوقت: إزاي ننظّمه من غير ما نحس إننا مضغوطين طول اليوم.",
    "وأنا معاكم في ده، وأول حاجة بعملها إني أكتب اللي ورايا في ورقة قبل ما أبدأ.",
)


def sample_script(names) -> str:
    """An example with one line per chosen voice, labelled with that voice's name."""
    chosen = [name for name in (names or []) if name][:4]
    if not chosen:
        return SAMPLE
    return "".join(
        f"{name}: {SAMPLE_LINES[index]}\n" for index, name in enumerate(chosen)
    )
MP3_BITRATE = "192k"

THEMES = {
    "light": {
        "bg": "#f2f4f7", "fg": "#101828", "card": "#ffffff", "border": "#e4e7ec",
        "header": "#0f3d3e", "title": "#ffffff", "subtitle": "#a7c9c7",
        "chip_bg": "#17595a", "chip_fg": "#d9f2f0", "chipbad_bg": "#7f1d1d", "chipbad_fg": "#ffe4e4",
        "ghost_border": "#2f6b6c", "ghost_fg": "#d9f2f0", "ghost_hover": "#17595a",
        "card_title": "#0f3d3e", "hint": "#667085",
        "input_bg": "#fbfcfd", "input_border": "#d0d5dd", "focus": "#0d9488",
        "btn_bg": "#ffffff", "btn_hover": "#f3f6f8",
        "accent": "#0d9488", "accent_hover": "#0b7f75", "accent_off": "#b9d9d5", "accent_off_fg": "#f0f7f6",
        "stop": "#dc2626", "stop_hover": "#b91c1c", "bar_bg": "#e9edf2", "bar_fg": "#344054",
        "banner_bg": "#fff4ed", "banner_border": "#f9c9a8", "banner_fg": "#7a2e0e",
        "menu_bg": "#ffffff", "menu_fg": "#101828", "menu_sel": "#d7f0ec",
        "disabled_fg": "#98a2b3", "disabled_bg": "#f2f4f7",
    },
    "dark": {
        "bg": "#0e1416", "fg": "#e6edf0", "card": "#182226", "border": "#2a383e",
        "header": "#0a1214", "title": "#ffffff", "subtitle": "#8fb0b3",
        "chip_bg": "#1d3b40", "chip_fg": "#cdeae7", "chipbad_bg": "#5b1a1a", "chipbad_fg": "#ffdada",
        "ghost_border": "#356f70", "ghost_fg": "#cdeae7", "ghost_hover": "#1d3b40",
        "card_title": "#7dd3c8", "hint": "#9db0b6",
        "input_bg": "#1e2a30", "input_border": "#3b4f58", "focus": "#14b8a6",
        "btn_bg": "#1e2a30", "btn_hover": "#26343b",
        "accent": "#0f9c8f", "accent_hover": "#12b3a4", "accent_off": "#274a47", "accent_off_fg": "#8fb0ad",
        "stop": "#c22a2a", "stop_hover": "#d33a3a", "bar_bg": "#223037", "bar_fg": "#d7e3e6",
        "banner_bg": "#3a2416", "banner_border": "#7a4a24", "banner_fg": "#ffd9b3",
        "menu_bg": "#182226", "menu_fg": "#e6edf0", "menu_sel": "#1f4a46",
        "disabled_fg": "#6f828a", "disabled_bg": "#141d21",
    },
}

QSS = Template("""
QWidget { background: $bg; color: $fg; font-size: 14px; }
QWidget#Plain { background: transparent; }
#Header { background: $header; }
#Title { color: $title; font-size: 22px; font-weight: 700; background: transparent; }
#Subtitle { color: $subtitle; font-size: 13px; background: transparent; }
#Chip { background: $chip_bg; color: $chip_fg; border-radius: 11px; padding: 5px 12px; font-size: 12px; }
#ChipBad { background: $chipbad_bg; color: $chipbad_fg; border-radius: 11px; padding: 5px 12px; font-size: 12px; }
QFrame#Card { background: $card; border: 1px solid $border; border-radius: 14px; }
QLabel#CardTitle { font-size: 13px; font-weight: 700; color: $card_title; background: transparent; }
QLabel#Hint { color: $hint; font-size: 12px; background: transparent; }
QLabel#StripBad { color: $stop; font-size: 12px; font-weight: 700; background: transparent; }
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
    background: $input_bg; border: 1px solid $input_border; border-radius: 9px;
    padding: 5px 9px; font-size: 14px; color: $fg; min-height: 20px;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid $focus; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView {
    background: $menu_bg; color: $menu_fg; border: 1px solid $border;
    selection-background-color: $menu_sel; selection-color: $menu_fg; outline: none;
}
QPlainTextEdit { background: $input_bg; border: 1px solid $input_border; border-radius: 10px; padding: 8px; font-size: 15px; color: $fg; }
QPlainTextEdit#Log { font-size: 13px; }
QPushButton { background: $btn_bg; border: 1px solid $input_border; border-radius: 9px; padding: 7px 14px; color: $fg; }
QPushButton:hover { background: $btn_hover; }
QPushButton:disabled { color: $disabled_fg; background: $disabled_bg; border-color: $border; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top left;
    width: 16px; margin: 2px 2px 0 2px; border: none; background: transparent;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom left;
    width: 16px; margin: 0 2px 2px 2px; border: none; background: transparent;
}
QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled, QComboBox:disabled,
QPlainTextEdit:disabled { color: $disabled_fg; background: $disabled_bg; border-color: $border; }
QLabel:disabled { color: $disabled_fg; }
QPushButton#Primary { background: $accent; color: #ffffff; border: none; font-size: 15px; font-weight: 700; padding: 11px 26px; }
QPushButton#Primary:hover { background: $accent_hover; }
QPushButton#Primary:disabled { background: $accent_off; color: $accent_off_fg; }
QPushButton#Stop { background: $stop; color: #ffffff; border: none; font-size: 15px; font-weight: 700; padding: 11px 26px; }
QPushButton#Stop:hover { background: $stop_hover; }
QPushButton#Ghost { background: transparent; color: $ghost_fg; border: 1px solid $ghost_border; border-radius: 9px; padding: 6px 12px; }
QPushButton#Ghost:hover { background: $ghost_hover; }
QToolButton { background: transparent; color: $card_title; border: none; font-size: 13px; font-weight: 700; padding: 2px 0; }
QPushButton#Toggle { background: $btn_bg; border: 1px solid $input_border; border-radius: 8px; padding: 4px 12px; font-size: 12px; color: $hint; }
QPushButton#Toggle:hover { background: $btn_hover; }
QPushButton#Toggle:checked { background: $accent; border-color: $accent; color: #ffffff; font-weight: 700; }
QPushButton#Toggle:disabled { color: $disabled_fg; background: $disabled_bg; border-color: $border; }
QPushButton#Mark { background: $btn_bg; border: 1px solid $input_border; border-radius: 8px; padding: 1px 2px; font-size: 11px; color: $fg; }
QPushButton#Mark:hover { background: $btn_hover; border-color: $accent; }
QPushButton#Mark:pressed { background: $accent; color: #ffffff; }
QProgressBar { background: $bar_bg; border: none; border-radius: 7px; height: 14px; text-align: center; font-size: 11px; color: $bar_fg; }
QProgressBar::chunk { background: $accent; border-radius: 7px; }
QSlider::groove:horizontal { height: 6px; background: $bar_bg; border-radius: 3px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 3px; }
QSlider::handle:horizontal { background: $accent; width: 12px; margin: -4px 0; border-radius: 6px; }
QLabel#Banner { background: $banner_bg; border: 1px solid $banner_border; border-radius: 10px; padding: 10px; color: $banner_fg; font-size: 12px; }
QToolTip { background: $menu_bg; color: $menu_fg; border: 1px solid $border; padding: 4px; }
QScrollArea#Body { background: transparent; border: none; }
QScrollArea#Body > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: $input_border; border-radius: 5px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
""")


# VoiceTut's own marks, in its own order: the vowels replace each other and the
# shadda toggles, so the row behaves the same way here.
SHADDA = "\u0651"
MARKS = (
    ("\u064e", "فتحة"),
    ("\u064f", "ضمة"),
    ("\u0650", "كسرة"),
    ("\u0652", "سكون"),
    ("\u0651", "شدة"),
    ("\u064b", "تنوين فتح"),
    ("\u064c", "تنوين ضم"),
    ("\u064d", "تنوين كسر"),
)
DIACRITICS = re.compile(r"[\u064b-\u065f\u0670]")
ARABIC_LETTER = re.compile(r"[\u0621-\u064a]")


def apply_tashkeel(edit, mark: str) -> bool:
    """Put a mark on the letter before the caret, the way VoiceTut's editor does."""
    text = edit.toPlainText()
    cursor = edit.textCursor()
    end = cursor.position()
    while end < len(text) and unicodedata.combining(text[end]):
        end += 1
    start = end
    while start > 0 and unicodedata.combining(text[start - 1]):
        start -= 1
    base = start - 1
    if base < 0 or not ARABIC_LETTER.match(text[base]):
        return False
    cluster = text[start:end]
    shadda = SHADDA in cluster
    vowel = next((char for char in cluster if char != SHADDA), "")
    if mark == SHADDA:
        shadda = not shadda
    else:
        vowel = "" if vowel == mark else mark
    fresh = (SHADDA if shadda else "") + vowel
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    cursor.insertText(fresh)
    edit.setTextCursor(cursor)
    return True


def strip_tashkeel(edit) -> bool:
    """Take the marks off the selection, or off the whole box when nothing is selected."""
    text = edit.toPlainText()
    cursor = edit.textCursor()
    if cursor.hasSelection():
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        middle = DIACRITICS.sub("", text[start:end])
        if middle == text[start:end]:
            return False
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(middle)
        return True
    cleaned = DIACRITICS.sub("", text)
    if cleaned == text:
        return False
    cursor.setPosition(0)
    cursor.setPosition(len(text), QTextCursor.MoveMode.KeepAnchor)
    cursor.insertText(cleaned)
    return True


def tick_icon(color: str = "#ffffff", size: int = 16) -> QIcon:
    """A checkmark drawn in code, for the switches that need a visible tick."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    step = size / 16.0
    painter.drawPolyline(
        QPolygon(
            [
                QPoint(round(3 * step), round(8 * step)),
                QPoint(round(6.5 * step), round(11.5 * step)),
                QPoint(round(13 * step), round(4.5 * step)),
            ]
        )
    )
    painter.end()
    return QIcon(pixmap)


class SlideSwitch(QWidget):
    """A small sliding switch: the knob sits right when it is on, left when it is off."""

    toggled = Signal(bool)

    def __init__(self, parent=None, checked: bool = False):
        super().__init__(parent)
        self._checked = bool(checked)
        self._offset = 1.0 if checked else 0.0
        self._pressed = False
        self._colors = {"on": "#0d9488", "off": "#d0d5dd", "knob": "#ffffff", "edge": "#98a2b3"}
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("")
        self._animation = QPropertyAnimation(self, b"offset", self)
        self._animation.setDuration(130)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutCubic)

    # the knob position, animated between 0 and 1
    def get_offset(self) -> float:
        return self._offset

    def set_offset(self, value: float):
        self._offset = max(0.0, min(1.0, float(value)))
        self.update()

    offset = Property(float, get_offset, set_offset)

    def set_colors(self, colors: dict):
        self._colors.update(colors)
        self.update()

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, value: bool):
        value = bool(value)
        if value == self._checked:
            return
        self._checked = value
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(1.0 if value else 0.0)
        self._animation.start()
        self.toggled.emit(value)

    def toggle(self):
        if self.isEnabled():
            self.setChecked(not self._checked)

    def sizeHint(self):
        return QSize(46, 26)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        was_pressed = getattr(self, "_pressed", False)
        self._pressed = False
        if event.button() == Qt.MouseButton.LeftButton and was_pressed:
            if self.rect().contains(event.position().toPoint()):
                self.toggle()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.toggle()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        track = self.rect().adjusted(1, 3, -1, -3)
        radius = track.height() / 2.0
        colors = self._colors
        if not self.isEnabled():
            track_color = QColor(colors["off"])
            track_color.setAlpha(120)
        elif self._checked:
            track_color = QColor(colors["on"])
        else:
            track_color = QColor(colors["off"])
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, radius, radius)
        knob_size = track.height() - 4
        left = track.left() + 2
        right = track.right() - knob_size - 2
        knob_x = left + (right - left) * self._offset
        knob = QRectF(knob_x, track.top() + 2, knob_size, knob_size)
        painter.setBrush(QColor(colors["knob"]))
        painter.drawEllipse(knob)
        if not self.isEnabled():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(colors["edge"]), 1))
            painter.drawRoundedRect(track, radius, radius)
        painter.end()


def tashkeel_bar(edit, notify) -> QWidget:
    """The «شكّل» row that sits above a text box, as in VoiceTut."""
    row = QWidget(objectName="Plain")
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    caption = QLabel("شكّل", objectName="Hint")
    layout.addWidget(caption)
    for char, name in MARKS:
        button = QPushButton(f"◌{char}\n{name}", objectName="Mark")
        button.setToolTip(f"{name}: حطها على الحرف اللي قبل المؤشر")
        button.setFixedSize(64, 40)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(
            lambda _checked=False, mark=char, box=edit: notify(
                "حط المؤشر بعد الحرف اللي عايز تشكّله"
            ) if not apply_tashkeel(box, mark) else None
        )
        layout.addWidget(button)
    strip = QPushButton("امسح التشكيل", objectName="Mark")
    strip.setToolTip("امسح التشكيل من الجزء المحدد، أو من النص كله لو مفيش تحديد")
    strip.setFixedHeight(40)
    strip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    strip.clicked.connect(
        lambda _checked=False, box=edit: notify("مفيش تشكيل يتمسح") if not strip_tashkeel(box) else None
    )
    layout.addWidget(strip)
    layout.addStretch(1)
    return row


def paint_spin_arrows(box):
    """Draw the two arrows on a spin box, because a stylesheet leaves them blank.

    Qt paints the spin arrows from the widget palette, and this app sets its
    colours in the stylesheet instead, so on the dark theme the arrow came out
    the same colour as the field. These are plain triangles in the theme colour,
    placed exactly where the style puts the two buttons.
    """
    option = QStyleOptionSpinBox()
    box.initStyleOption(option)
    style = box.style()
    up = style.subControlRect(
        QStyle.ComplexControl.CC_SpinBox, option, QStyle.SubControl.SC_SpinBoxUp, box
    )
    down = style.subControlRect(
        QStyle.ComplexControl.CC_SpinBox, option, QStyle.SubControl.SC_SpinBoxDown, box
    )
    color = QColor(ARROW_STYLE.arrow_color if ARROW_STYLE is not None else "#101828")
    if not box.isEnabled():
        color.setAlpha(110)
    painter = QPainter(box)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    for rect, pointing_up in ((up, True), (down, False)):
        if rect.width() < 4 or rect.height() < 4:
            continue
        half = max(2, min(rect.width(), rect.height()) // 4)
        center = rect.center()
        if pointing_up:
            points = [
                QPoint(center.x() - half, center.y() + half // 2),
                QPoint(center.x() + half, center.y() + half // 2),
                QPoint(center.x(), center.y() - half),
            ]
        else:
            points = [
                QPoint(center.x() - half, center.y() - half // 2),
                QPoint(center.x() + half, center.y() - half // 2),
                QPoint(center.x(), center.y() + half),
            ]
        painter.drawPolygon(QPolygon(points))
    painter.end()


class ArrowSpinBox(QSpinBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        paint_spin_arrows(self)


class ArrowDoubleSpinBox(QDoubleSpinBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        paint_spin_arrows(self)


class ArrowStyle(QProxyStyle):
    """Draw the spin-box arrows, which a stylesheet otherwise leaves blank.

    Qt paints them from the widget palette, and the app sets its colours in the
    stylesheet instead, so on a dark theme the arrow came out the same colour as
    the field. These are plain triangles in the theme's text colour.
    """

    def __init__(self, base=None):
        super().__init__(base)
        self.arrow_color = "#101828"

    def drawPrimitive(self, element, option, painter, widget=None):
        up = element in (
            QStyle.PrimitiveElement.PE_IndicatorSpinUp,
            QStyle.PrimitiveElement.PE_IndicatorArrowUp,
        )
        down = element in (
            QStyle.PrimitiveElement.PE_IndicatorSpinDown,
            QStyle.PrimitiveElement.PE_IndicatorArrowDown,
        )
        if not (up or down):
            return super().drawPrimitive(element, option, painter, widget)
        rect = option.rect
        size = max(4, min(rect.width(), rect.height()))
        half = max(2, size // 4)
        center = rect.center()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.arrow_color))
        if up:
            points = [
                QPoint(center.x() - half, center.y() + half // 2),
                QPoint(center.x() + half, center.y() + half // 2),
                QPoint(center.x(), center.y() - half),
            ]
        else:
            points = [
                QPoint(center.x() - half, center.y() - half // 2),
                QPoint(center.x() + half, center.y() - half // 2),
                QPoint(center.x(), center.y() + half),
            ]
        painter.drawPolygon(QPolygon(points))
        painter.restore()


ARROW_STYLE = None


def install_arrow_style(theme: str = "light"):
    """Put ArrowStyle on the application once, and colour it for the theme."""
    global ARROW_STYLE
    app = QApplication.instance()
    if app is None:
        return None
    if ARROW_STYLE is None:
        ARROW_STYLE = ArrowStyle(app.style())
        app.setStyle(ARROW_STYLE)
    ARROW_STYLE.arrow_color = THEMES.get(theme, THEMES["light"])["fg"]
    return ARROW_STYLE


def stylesheet(theme: str) -> str:
    return QSS.safe_substitute(THEMES.get(theme, THEMES["light"]))



def pick_font() -> QFont:
    families = set(QFontDatabase.families())
    for name in ("Noto Sans Arabic", "Noto Naskh Arabic", "Amiri", "Cairo", "DejaVu Sans"):
        if name in families:
            return QFont(name, 10)
    return QFont()



def _clock(seconds: float) -> str:
    seconds = max(0, int(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


class DetectJob(QThread):
    done = Signal(object)

    def __init__(self, preferred_python: str = "", voice_dir: str = "", force_mock: bool = False):
        super().__init__()
        self.preferred_python = preferred_python
        self.voice_dir = voice_dir
        self.force_mock = force_mock

    def run(self):
        try:
            result = backends.detect(self.preferred_python, self.voice_dir, self.force_mock)
        except Exception as exc:  # noqa: BLE001
            result = backends.Detection(None, [f"خطأ في البحث: {exc}"])
        self.done.emit(result)


class RenderJob(QThread):
    progress = Signal(int, int, int, float)  # turn index, chars done, chars total, audio sec
    tick = Signal(int, float, float)         # turn index, seconds on this turn, seconds since last event
    turn_done = Signal(int, str, float)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, backend, turns, out_path, gap_seconds, title, params=None):
        super().__init__()
        self.backend = backend
        self.turns = turns
        self.out_path = out_path
        self.gap = gap_seconds
        self.title = title
        self.params = params or {}
        self.workdir = tempfile.mkdtemp(prefix="kotobkast-")

    def run(self):
        wavs = []
        try:
            for index, turn in enumerate(self.turns):
                if self.isInterruptionRequested():
                    self.failed.emit("اتلغى.")
                    return
                out = os.path.join(self.workdir, f"{index:05d}.wav")
                seconds = self.backend.render(
                    turn.text,
                    turn.speaker,
                    out,
                    lambda done, total, audio, i=index: self.progress.emit(i, done, total, audio),
                    lambda elapsed, quiet, i=index: self.tick.emit(i, elapsed, quiet),
                    params=self.params,
                )
                wavs.append(out)
                self.turn_done.emit(index, turn.speaker, float(seconds or 0.0))
                if self.isInterruptionRequested():
                    self.failed.emit("اتلغى.")
                    return
            joined = os.path.join(self.workdir, "joined.wav")
            info = join_wavs(wavs, self.gap, joined)
            mp3 = to_mp3(joined, self.out_path, MP3_BITRATE, self.title)
            info.update(mp3)
            info["turns"] = len(wavs)
            info["wav"] = joined
            self.finished_ok.emit(info)
        except (AudioError, backends.BackendError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class IssuesDialog(QDialog):
    def __init__(self, issues, resolver, parent=None, direction="rtl", align="right"):
        super().__init__(parent)
        self.setWindowTitle("فيه سطور محتاجة تتصلح")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._direction = direction
        self._align = align
        layout = QVBoxLayout(self)
        intro = QLabel("مش هبدأ التسجيل قبل ما دي تتصلح:")
        intro.setStyleSheet("font-weight: 700;")
        layout.addWidget(intro)
        body = QPlainTextEdit()
        body.setReadOnly(True)
        body.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight if direction == "ltr" else Qt.LayoutDirection.RightToLeft
        )
        option = body.document().defaultTextOption()
        option.setTextDirection(
            Qt.LayoutDirection.LeftToRight if direction == "ltr" else Qt.LayoutDirection.RightToLeft
        )
        option.setAlignment(
            (Qt.AlignmentFlag.AlignLeft if align == "left" else Qt.AlignmentFlag.AlignRight)
            | Qt.AlignmentFlag.AlignAbsolute
            | Qt.AlignmentFlag.AlignTop
        )
        body.document().setDefaultTextOption(option)
        lines = []
        for issue in issues[:40]:
            if issue.kind == "unknown_name":
                hint = f" — تقصد {resolver.display_ar(issue.suggestion)}؟" if issue.suggestion else ""
                lines.append(f"سطر {issue.line}: الاسم «{issue.detail}» مش معروف{hint}")
            elif issue.kind == "third_voice":
                lines.append(f"سطر {issue.line}: {issue.detail}")
            elif issue.kind == "no_speaker":
                lines.append(f"سطر {issue.line}: كلام من غير اسم قبله «{issue.detail}»")
            elif issue.kind == "too_many":
                lines.append(
                    f"السكريبت فيه {issue.detail} أسماء مختلفة، وأقصى عدد أربعة أصوات. "
                    "قلّل الأسماء أو قسّم السكريبت على أكتر من ملف."
                )
            elif issue.kind == "reversed":
                lines.append(
                    f"الملف طالع من الـPDF بحروف مقلوبة في {issue.detail} سطر (الكلام من الآخر للأول). "
                    "ده مش هينفع يتصلح لوحده — افتح الـPDF وانسخ النص والصقه في المربع بدل ما تحمّل الملف."
                )
            elif issue.kind == "reordered":
                lines.append(
                    f"سطر {issue.line}: ترتيب السطر مقلوب في الـPDF، الاسم مش في أوله: «{issue.detail}» "
                    "— راجع السطر ده في الملف الأصلي وظبطه."
                )
            else:
                lines.append(f"سطر {issue.line}: {issue.detail}")
        if len(issues) > 40:
            lines.append(f"... وفيه {len(issues) - 40} كمان")
        body.setPlainText("\n".join(lines))
        body.setMinimumHeight(220)
        layout.addWidget(body)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("تمام")
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class SettingsDialog(QDialog):
    """Where to find VoiceTut, when auto-detection needs a nudge."""

    def __init__(self, python_path: str, voice_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("الإعدادات")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setMinimumWidth(620)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        layout.addWidget(QLabel("مكان بايثون اللي فيه VoiceTut", objectName="CardTitle"))
        row = QHBoxLayout()
        self.python_edit = QLineEdit(python_path)
        self.python_edit.setPlaceholderText("مثال: ~/VoiceTuT-TTS/.venv/bin/python")
        browse = QPushButton("اختار")
        browse.clicked.connect(self._pick_python)
        row.addWidget(self.python_edit, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        layout.addWidget(QLabel("سيبها فاضية لو التطبيق بيلاقيه لوحده.", objectName="Hint"))

        layout.addWidget(QLabel("مجلد أصوات audio.cpp (اختياري)", objectName="CardTitle"))
        row2 = QHBoxLayout()
        self.voice_edit = QLineEdit(voice_dir)
        self.voice_edit.setPlaceholderText("مثال: ~/VoiceTuT-TTS/reference_speakers")
        browse2 = QPushButton("اختار")
        browse2.clicked.connect(self._pick_dir)
        row2.addWidget(self.voice_edit, 1)
        row2.addWidget(browse2)
        layout.addLayout(row2)
        layout.addWidget(QLabel("محتاجها بس لو بتستخدم سيرفر audio.cpp.", objectName="Hint"))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("حفظ وجرّب تاني")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("إلغاء")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _pick_python(self):
        path, _ = QFileDialog.getOpenFileName(self, "اختار بايثون", os.path.expanduser("~"))
        if path:
            self.python_edit.setText(path)

    def _pick_dir(self):
        path = QFileDialog.getExistingDirectory(self, "اختار مجلد الأصوات", os.path.expanduser("~"))
        if path:
            self.voice_edit.setText(path)

    def values(self):
        return self.python_edit.text().strip(), self.voice_edit.text().strip()


class MainWindow(QMainWindow):
    def __init__(self, force_mock: bool = False):
        super().__init__()
        self.settings = QSettings("KotobKast", "KotobKast")
        self.force_mock = force_mock
        self.backend = None
        self.resolver = None
        self.job = None
        self.detect_job = None
        self.total_chars = 0
        self.started_at = 0.0
        self.current_out = ""
        self.theme = "dark" if str(self.settings.value("theme", "light")) == "dark" else "light"
        install_arrow_style(self.theme)
        self.clones = [
            {
                "path": str(self.settings.value(f"clone_path_{number}", "") or ""),
                "text": str(self.settings.value(f"clone_text_{number}", "") or ""),
            }
            for number in range(1, 5)
        ]
        self.script_dir = "ltr" if str(self.settings.value("script_dir", "rtl")) == "ltr" else "rtl"
        self.script_align = "left" if str(self.settings.value("script_align", "right")) == "left" else "right"
        self.player = None

        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(app_icon())
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.resize(1000, 960)
        self.setMinimumSize(880, 720)
        self._build()
        self.set_script_direction(self.script_dir, save=False)
        self.set_script_alignment(self.script_align, save=False)
        self.setStyleSheet(stylesheet(self.theme))
        self.apply_theme(self.theme)
        self.start_detection()

    # ------------------------------------------------------------------ layout
    def _build(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame(objectName="Header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(22, 16, 22, 16)
        titles = QVBoxLayout()
        title = QLabel(APP_NAME, objectName="Title")
        subtitle = QLabel("اكتب السكريبت، اختار من صوت واحد لأربعة، وطلع حوار صوتي واحد", objectName="Subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header_layout.addLayout(titles)
        header_layout.addStretch(1)
        self.theme_button = QPushButton("ليلي", objectName="Ghost")
        self.theme_button.setToolTip("تبديل الوضع الليلي")
        self.theme_button.clicked.connect(self.toggle_theme)
        header_layout.addWidget(self.theme_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.settings_button = QPushButton("الإعدادات", objectName="Ghost")
        self.settings_button.setToolTip("مكان بايثون VoiceTut أو مجلد الأصوات")
        self.settings_button.clicked.connect(self.open_settings)
        header_layout.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.chip = QLabel("بيدوّر على VoiceTut…", objectName="Chip")
        self.chip.setWordWrap(False)
        header_layout.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(header)

        body = QVBoxLayout()
        body.setContentsMargins(20, 14, 20, 12)
        body.setSpacing(10)

        self.banner = QLabel(objectName="Banner")
        self.banner.setWordWrap(True)
        self.banner_row = QWidget()
        banner_layout = QHBoxLayout(self.banner_row)
        banner_layout.setContentsMargins(0, 0, 0, 0)
        banner_layout.setSpacing(10)
        banner_layout.addWidget(self.banner, 1)
        self.retry_button = QPushButton("جرّب تاني")
        self.retry_button.clicked.connect(self.start_detection)
        banner_layout.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignTop)
        self.banner_row.setVisible(False)
        body.addWidget(self.banner_row)

        # voices
        voices_card = QFrame(objectName="Card")
        voices_layout = QVBoxLayout(voices_card)
        voices_layout.setContentsMargins(16, 12, 16, 12)
        voices_layout.setSpacing(7)
        voices_title = QLabel("الأصوات", objectName="CardTitle")
        voices_layout.addWidget(voices_title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(7)
        self.voice_combos = []
        self.clone_widgets = []
        self.speakers = []
        captions = ("الصوت الأول", "الصوت التاني", "الصوت التالت", "الصوت الرابع")
        self.clone_panel = QWidget(objectName="Plain")
        self.clone_panel_layout = QVBoxLayout(self.clone_panel)
        self.clone_panel_layout.setContentsMargins(0, 0, 0, 0)
        self.clone_panel_layout.setSpacing(2)
        self.clone_panel.setVisible(False)
        for index, caption in enumerate(captions):
            combo = QComboBox()
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            combo.setToolTip(
                "التالت والرابع اختياريين، وبيشتغلوا لما اللي قبلهم يختار صوت.\n"
                "الصوت اللي تختاره في مكان بيختفي من باقي الأماكن."
            )
            box = QVBoxLayout()
            box.setSpacing(5)
            box.addWidget(QLabel(caption, objectName="Hint"))
            box.addWidget(combo)

            grid.addLayout(box, index // 2, index % 2)
            self.voice_combos.append(combo)

            # the clone controls for this slot, in one full-width panel under the
            # grid so a narrow cell never has to hold a file name and a text box
            clone_row = QWidget(objectName="Plain")
            clone_row.setVisible(False)
            clone_layout = QVBoxLayout(clone_row)
            clone_layout.setContentsMargins(0, 4, 0, 4)
            clone_layout.setSpacing(4)
            file_row = QHBoxLayout()
            file_row.setSpacing(8)
            file_caption = QLabel(caption, objectName="Hint")
            file_caption.setMinimumWidth(70)
            file_button = QPushButton("اختار ملف صوتي")
            file_label = QLabel("مفيش ملف", objectName="Hint")
            file_label.setWordWrap(False)
            file_button.clicked.connect(lambda _checked=False, position=index: self.choose_clone_file(position))
            file_row.addWidget(file_caption)
            file_row.addWidget(file_button)
            file_row.addWidget(file_label, 1)
            clone_layout.addLayout(file_row)
            text_edit = QPlainTextEdit()
            text_edit.setPlaceholderText("النص اللي بيتقال في الملف الصوتي (اختياري)")
            text_edit.setToolTip(
                "لو كتبت النص اللي في الملف هنا، الاستنساخ بيطلع أدق. سيبه فاضي لو مش عايز."
            )
            text_edit.setFixedHeight(76)
            text_edit.setTabChangesFocus(True)
            text_edit.textChanged.connect(
                lambda position=index, box=text_edit: self.on_clone_text(position, box.toPlainText())
            )
            clone_layout.addWidget(text_edit)
            clone_hint = QLabel("", objectName="Hint")
            clone_hint.setWordWrap(True)
            clone_layout.addWidget(clone_hint)
            self.clone_panel_layout.addWidget(clone_row)
            self.clone_widgets.append(
                {"box": clone_row, "label": file_label, "text": text_edit, "hint": clone_hint}
            )
            combo.currentIndexChanged.connect(lambda _index, position=index: self.on_voice_changed(position))
        voices_layout.addLayout(grid)
        voices_layout.addWidget(self.clone_panel)
        body.addWidget(voices_card)

        # script
        script_card = QFrame(objectName="Card")
        script_layout = QVBoxLayout(script_card)
        script_layout.setContentsMargins(16, 14, 16, 14)
        script_layout.setSpacing(9)
        top = QHBoxLayout()
        top.addWidget(QLabel("السكريبت", objectName="CardTitle"))
        top.addStretch(1)
        self.open_button = QPushButton("افتح ملف (txt / pdf)")
        self.sample_button = QPushButton("مثال")
        self.clear_button = QPushButton("مسح")
        top.addWidget(self.open_button)
        top.addWidget(self.sample_button)
        top.addWidget(self.clear_button)
        script_layout.addLayout(top)
        direction_row = QHBoxLayout()
        direction_row.setSpacing(7)
        direction_row.addWidget(QLabel("اتجاه الكتابة", objectName="Hint"))
        self.dir_group = QButtonGroup(self)
        self.dir_rtl = QPushButton("عربي RTL", objectName="Toggle")
        self.dir_ltr = QPushButton("إنجليزي LTR", objectName="Toggle")
        for index, button in enumerate((self.dir_rtl, self.dir_ltr)):
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.dir_group.addButton(button, index)
            direction_row.addWidget(button)
        self.dir_rtl.setToolTip("الكلام بيتكتب من اليمين للشمال، زي العربي.")
        self.dir_ltr.setToolTip("الكلام بيتكتب من الشمال لليمين، زي الإنجليزي.")
        direction_row.addSpacing(18)
        direction_row.addWidget(QLabel("المحاذاة", objectName="Hint"))
        self.align_group = QButtonGroup(self)
        self.align_right = QPushButton("يمين", objectName="Toggle")
        self.align_left = QPushButton("شمال", objectName="Toggle")
        for index, button in enumerate((self.align_right, self.align_left)):
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.align_group.addButton(button, index)
            direction_row.addWidget(button)
        self.align_right.setToolTip("الكلام يلتصق باليمين.")
        self.align_left.setToolTip("الكلام يلتصق بالشمال.")
        direction_row.addStretch(1)
        script_layout.addLayout(direction_row)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("سارة: أهلاً بيكم يا جماعة.\nأحمد: أهلاً بيكي يا سارة وبكل المستمعين.")
        self.editor.setMinimumHeight(100)
        self.editor.document().setDocumentMargin(10)
        self.tashkeel = tashkeel_bar(self.editor, lambda message: self.note(message))
        script_layout.addWidget(self.tashkeel)
        script_layout.addWidget(self.editor)
        self.dir_group.idClicked.connect(self.on_direction_clicked)
        self.align_group.idClicked.connect(self.on_alignment_clicked)
        self.strip = QLabel("مفيش سطور لسه", objectName="Hint")
        script_layout.addWidget(self.strip)
        body.addWidget(script_card, 1)

        # output
        out_card = QFrame(objectName="Card")
        out_layout = QVBoxLayout(out_card)
        out_layout.setContentsMargins(16, 12, 16, 12)
        out_layout.setSpacing(7)
        out_layout.addWidget(QLabel("الملف الناتج", objectName="CardTitle"))
        out_row = QHBoxLayout()
        self.path_edit = QLineEdit(self._default_output())
        self.browse_button = QPushButton("مكان تاني")
        out_row.addWidget(self.path_edit, 1)
        out_row.addWidget(self.browse_button)
        out_layout.addLayout(out_row)
        gap_row = QHBoxLayout()
        gap_row.addWidget(QLabel("سكوت بين كل جملة والتانية", objectName="Hint"))
        self.gap_spin = ArrowDoubleSpinBox()
        self.gap_spin.setRange(0.0, 3.0)
        self.gap_spin.setSingleStep(0.1)
        self.gap_spin.setDecimals(1)
        self.gap_spin.setSuffix(" ث")
        self.gap_spin.setValue(float(self.settings.value("gap", 0.4)))
        gap_row.addWidget(self.gap_spin)
        gap_row.addSpacing(16)
        gap_row.addWidget(QLabel("الصيغة: MP3 · 192 kbps", objectName="Hint"))
        gap_row.addStretch(1)
        out_layout.addLayout(gap_row)

        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("إعدادات التوليد")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_toggle.clicked.connect(self.toggle_advanced)
        out_layout.addWidget(self.advanced_toggle, 0, Qt.AlignmentFlag.AlignRight)

        self.advanced = QWidget(objectName="Plain")
        advanced_outer = QVBoxLayout(self.advanced)
        advanced_outer.setContentsMargins(0, 0, 0, 0)
        advanced_outer.setSpacing(4)
        advanced_layout = QHBoxLayout()
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(14)
        advanced_outer.addLayout(advanced_layout)
        second_row = QHBoxLayout()
        second_row.setContentsMargins(0, 0, 0, 0)
        second_row.setSpacing(14)
        for label, widget, hint in (
            ("السرعة", "speed_spin", "أقل من ١ أبطأ، وأكبر من ١ أسرع"),
            ("الجودة (num_step)", "steps_spin", "جودة أعلى = صوت أحسن وتسجيل أبطأ"),
            ("الالتزام بالنص (guidance)", "guidance_spin", "أعلى = يلتصق بالنص أكتر"),
        ):
            box = QHBoxLayout()
            box.setSpacing(6)
            box.addWidget(QLabel(label, objectName="Hint"))
            if widget == "speed_spin":
                self.speed_spin = ArrowDoubleSpinBox()
                self.speed_spin.setMinimumWidth(96)
                self.speed_spin.setRange(0.5, 2.0)
                self.speed_spin.setSingleStep(0.05)
                self.speed_spin.setDecimals(2)
                self.speed_spin.setValue(float(self.settings.value("speed", 1.0)))
                control = self.speed_spin
            elif widget == "steps_spin":
                self.steps_spin = ArrowSpinBox()
                self.steps_spin.setMinimumWidth(96)
                self.steps_spin.setRange(8, 64)
                self.steps_spin.setSingleStep(8)
                self.steps_spin.setSuffix(" خطوة")
                self.steps_spin.setValue(int(self.settings.value("num_step", 32)))
                control = self.steps_spin
            else:
                self.guidance_spin = ArrowDoubleSpinBox()
                self.guidance_spin.setMinimumWidth(96)
                self.guidance_spin.setRange(0.5, 5.0)
                self.guidance_spin.setSingleStep(0.1)
                self.guidance_spin.setDecimals(1)
                self.guidance_spin.setValue(float(self.settings.value("guidance", 2.0)))
                control = self.guidance_spin
            control.setToolTip(hint)
            box.addWidget(control)
            advanced_layout.addLayout(box)
        advanced_layout.addStretch(1)
        language_box = QHBoxLayout()
        language_box.setSpacing(6)
        language_box.addWidget(QLabel("اللغة", objectName="Hint"))
        self.language_combo = QComboBox()
        self.language_combo.setMinimumWidth(130)
        self.language_combo.addItem("عامية مصرية", "arz")
        self.language_combo.addItem("إنجليزي", "en")
        stored_language = str(self.settings.value("language", "arz") or "arz")
        stored_index = self.language_combo.findData(stored_language)
        self.language_combo.setCurrentIndex(stored_index if stored_index >= 0 else 0)
        self.language_combo.setToolTip("لغة الكلام اللي المحرك هيتكلم بيها.")
        self.language_combo.currentIndexChanged.connect(self.on_language_changed)
        language_box.addWidget(self.language_combo)
        second_row.addLayout(language_box)
        self.normalize_check = SlideSwitch(checked=bool(self.settings.value("normalize", True, type=bool)))
        self.normalize_switch_row = QWidget(objectName="Plain")
        switch_row = QHBoxLayout(self.normalize_switch_row)
        switch_row.setContentsMargins(0, 0, 0, 0)
        switch_row.setSpacing(8)
        self.normalize_label = QLabel("تطبيع النص")
        self.normalize_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.normalize_label.installEventFilter(self)
        switch_row.addWidget(self.normalize_label)
        switch_row.addWidget(self.normalize_check)
        normalize_tip = (
            "بيحوّل الأرقام والمواعيد والعملات والاختصارات لكلام منطوق: «3:30» تبقى «تلاتة ونص». "
            "اقفله لو السكريبت مكتوب بالكلام أصلاً."
        )
        self.normalize_check.setToolTip(normalize_tip)
        self.normalize_label.setToolTip(normalize_tip)
        second_row.addWidget(self.normalize_switch_row)
        second_row.addStretch(1)
        advanced_outer.addLayout(second_row)
        self.advanced_hint = QLabel(
            "جودة أعلى = صوت أحسن وأبطأ · تطبيع النص بيحوّل «3:30» لـ«تلاتة ونص»",
            objectName="Hint",
        )
        advanced_outer.addWidget(self.advanced_hint, 0, Qt.AlignmentFlag.AlignRight)
        self.advanced.setMinimumHeight(112)
        self.advanced.setVisible(False)
        out_layout.addWidget(self.advanced)

        self.play_row = QWidget(objectName="Plain")
        self.play_row.setMinimumHeight(38)
        play_layout = QHBoxLayout(self.play_row)
        play_layout.setContentsMargins(0, 0, 0, 0)
        play_layout.setSpacing(10)
        self.play_button = QPushButton("▶ تشغيل")
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self.toggle_playback)
        play_layout.addWidget(self.play_button)
        self.play_bar = QProgressBar()
        self.play_bar.setRange(0, 1000)
        self.play_bar.setValue(0)
        self.play_bar.setTextVisible(False)
        play_layout.addWidget(self.play_bar, 1)
        self.play_time = QLabel("0:00 / 0:00", objectName="Hint")
        play_layout.addWidget(self.play_time)
        out_layout.addWidget(self.play_row)

        body.addWidget(out_card)

        # action
        action_row = QHBoxLayout()
        self.start_button = QPushButton("ابدأ التسجيل", objectName="Primary")
        self.start_button.setEnabled(False)
        action_row.addWidget(self.start_button)
        action_column = QVBoxLayout()
        action_column.setSpacing(5)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        action_column.addWidget(self.progress)
        self.status = QLabel("جاهز", objectName="Hint")
        action_column.addWidget(self.status)
        action_row.addLayout(action_column, 1)
        body.addLayout(action_row)

        self.log = QPlainTextEdit(objectName="Log")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(58)
        self.log.setMaximumHeight(88)
        self.log.setPlaceholderText("سجل التسجيل")
        body.addWidget(self.log)

        body_host = QWidget(objectName="Plain")
        body_host.setLayout(body)
        body_host.setAutoFillBackground(False)
        self.body_scroll = QScrollArea(objectName="Body")
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll.setWidget(body_host)
        self.body_scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(self.body_scroll, 1)
        self.setCentralWidget(root)

        self.open_button.clicked.connect(self.open_file)
        self.sample_button.clicked.connect(self.insert_sample)
        self.clear_button.clicked.connect(self.editor.clear)
        self.editor.textChanged.connect(self.refresh_strip)
        self.browse_button.clicked.connect(self.choose_output)
        self.start_button.clicked.connect(self.toggle_render)
        self.player = Player(self)
        self.player.position.connect(self.on_playback_position)
        self.player.playing.connect(self.on_playback_state)

    def _default_output(self) -> str:
        folder = self.settings.value("outdir", os.path.join(os.path.expanduser("~"), "KotobKast"))
        return os.path.join(folder, time.strftime("kotobkast-%Y%m%d-%H%M.mp3"))

    # ------------------------------------------------------------------ detection
    # ------------------------------------------------------------------ theme
    def apply_theme(self, theme: str):
        self.theme = "dark" if theme == "dark" else "light"
        install_arrow_style(self.theme)
        if hasattr(self, "normalize_check"):
            palette = THEMES[self.theme]
            self.normalize_check.set_colors(
                {"on": palette["accent"], "off": palette["input_border"],
                 "knob": "#ffffff", "edge": palette["disabled_fg"]}
            )
            self.normalize_label.setStyleSheet(f"color: {palette['fg']};")
        self.setStyleSheet(stylesheet(self.theme))
        if hasattr(self, "theme_button"):
            self.theme_button.setText("نهاري" if self.theme == "dark" else "ليلي")

    def toggle_theme(self):
        self.apply_theme("light" if self.theme == "dark" else "dark")
        self.settings.setValue("theme", self.theme)

    # ------------------------------------------------------------------ generation controls
    def toggle_advanced(self, checked: bool):
        self.advanced.setVisible(checked)
        self.advanced_hint.setVisible(checked)
        self.advanced_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        # Give the panel its room instead of squashing the controls, but never
        # past the screen: the body scrolls when it does not fit.
        need = 120
        if checked and not getattr(self, "_grew_for_advanced", False):
            screen = self.screen()
            room = screen.availableGeometry().height() - 60 if screen else 10000
            target = min(self.height() + need, room)
            if target > self.height():
                self.resize(self.width(), target)
            self._grew_for_advanced = True
        elif not checked and getattr(self, "_grew_for_advanced", False):
            self.resize(self.width(), max(self.minimumHeight(), self.height() - need))
            self._grew_for_advanced = False

    # ------------------------------------------------------- script direction
    def _apply_script_option(self):
        """Direction and alignment of the text itself, not just the widget."""
        rtl = self.script_dir == "rtl"
        option = self.editor.document().defaultTextOption()
        option.setTextDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )
        option.setAlignment(
            (Qt.AlignmentFlag.AlignRight if self.script_align == "right" else Qt.AlignmentFlag.AlignLeft)
            | Qt.AlignmentFlag.AlignTop
        )
        self.editor.document().setDefaultTextOption(option)

    def set_script_direction(self, direction: str, save: bool = True):
        """Text direction of the script box. Independent of the alignment."""
        self.script_dir = "ltr" if direction == "ltr" else "rtl"
        rtl = self.script_dir == "rtl"
        flag = Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        self.dir_rtl.setChecked(rtl)
        self.dir_ltr.setChecked(not rtl)
        self.editor.setLayoutDirection(flag)
        self._apply_script_option()
        self.strip.setLayoutDirection(flag)
        if save:
            self.settings.setValue("script_dir", self.script_dir)

    def set_script_alignment(self, align: str, save: bool = True):
        """Where the lines sit in the box. Independent of the direction."""
        self.script_align = "left" if align == "left" else "right"
        flag = Qt.AlignmentFlag.AlignLeft if self.script_align == "left" else Qt.AlignmentFlag.AlignRight
        self.align_right.setChecked(self.script_align == "right")
        self.align_left.setChecked(self.script_align == "left")
        self._apply_script_option()
        # AlignAbsolute: the parent layout is RTL, so a plain AlignLeft would be
        # mirrored to the right edge.
        self.strip.setAlignment(flag | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
        if save:
            self.settings.setValue("script_align", self.script_align)

    def on_direction_clicked(self, index: int):
        self.set_script_direction("rtl" if index == 0 else "ltr")

    def on_alignment_clicked(self, index: int):
        self.set_script_alignment("right" if index == 0 else "left")

    # ---------------------------------------------------------------- language
    def current_language(self) -> str:
        return str(self.language_combo.currentData() or "arz")

    def on_language_changed(self, _index: int = 0):
        self.settings.setValue("language", self.current_language())
        self.apply_capabilities()

    def params(self) -> dict:
        return {
            "speed": float(self.speed_spin.value()),
            "num_step": int(self.steps_spin.value()),
            "guidance_scale": float(self.guidance_spin.value()),
            "normalize": bool(self.normalize_check.isChecked()),
            "language": self.current_language(),
            "clones": self.clone_map(),
        }

    def apply_capabilities(self):
        """Disable what this backend cannot take instead of ignoring it silently."""
        caps = getattr(self.backend, "supports", {}) if self.backend else {}
        for key, widget in (
            ("speed", self.speed_spin),
            ("num_step", self.steps_spin),
            ("guidance", self.guidance_spin),
            ("language", self.language_combo),
        ):
            supported = bool(caps.get(key, False))
            widget.setEnabled(supported)
            widget.setToolTip("" if supported else "المحرك اللي متوصل مش بيدعم الإعداد ده")
        clone_ok = bool(caps.get("clone", False))
        for combo in self.voice_combos:
            if clone_ok:
                combo.setToolTip(
                    "التالت والرابع اختياريين، وبيشتغلوا لما اللي قبلهم يختار صوت.\n"
                    "الصوت اللي تختاره في مكان بيختفي من باقي الأماكن.\n"
                    "وفيه «صوت مستنسخ» لو عايز تستنسخ صوت من ملف عندك."
                )
            else:
                combo.setToolTip(
                    "التالت والرابع اختياريين، وبيشتغلوا لما اللي قبلهم يختار صوت.\n"
                    "الصوت اللي تختاره في مكان بيختفي من باقي الأماكن."
                )
        # Normalizing is Arabic work; with English selected it has nothing to do.
        arabic = self.current_language() != "en"
        # The switch stays clickable whatever the backend says: the setting is
        # the app's, and a dead control is worse than one with no effect yet.
        self.normalize_check.setEnabled(True)
        self.normalize_label.setEnabled(True)
        if not arabic:
            tip = "تطبيع النص للعربي بس، ومع الإنجليزي مفيش حاجة يتعمل."
        elif not bool(caps.get("normalize", False)):
            tip = "المحرك اللي متوصل مش بياخد إعداد التطبيع، فالبرنامج هيسيبه زي ما هو."
        else:
            tip = (
                "بيحوّل الأرقام والمواعيد والعملات والاختصارات لكلام منطوق: «3:30» تبقى «تلاتة ونص». "
                "اقفله لو السكريبت مكتوب بالكلام أصلاً."
            )
        self.normalize_check.setToolTip(tip)
        self.normalize_label.setToolTip(tip)

    # ------------------------------------------------------------------ playback
    def toggle_playback(self):
        if self.player is None:
            return
        if self.player.is_playing():
            self.player.stop()
            self.play_button.setText("▶ تشغيل")
            return
        path = self.current_out or self.path_edit.text().strip()
        if not path or not os.path.exists(path):
            return
        try:
            info = audio_probe(path)
        except Exception:  # noqa: BLE001
            info = {}
        self.player.load(path, float(info.get("seconds") or 0.0))
        if self.player.play():
            self.play_button.setText("■ إيقاف")
        else:
            self.play_button.setText("▶ تشغيل")
            self.status.setText("مش قادر أشغّل الصوت على الجهاز ده")

    def on_playback_position(self, position: float, total: float):
        total = total or 0.0
        if total > 0:
            self.play_bar.setValue(int(min(1000, position / total * 1000)))
        else:
            self.play_bar.setValue(0)
        self.play_time.setText(f"{_clock(position)} / {_clock(total)}")

    def on_playback_state(self, playing: bool):
        self.play_button.setText("■ إيقاف" if playing else "▶ تشغيل")

    def open_settings(self):
        dialog = SettingsDialog(
            str(self.settings.value("python", "") or ""),
            str(self.settings.value("voice_dir", "") or ""),
            self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            python_path, voice_dir = dialog.values()
            self.settings.setValue("python", python_path)
            self.settings.setValue("voice_dir", voice_dir)
            self.start_detection()

    def close_backend(self):
        """Exactly one worker at a time: the old one goes before a new search."""
        backend, self.backend = self.backend, None
        if backend is not None:
            try:
                backend.close()
            except Exception:  # noqa: BLE001
                pass

    def start_detection(self):
        if self.detect_job is not None and self.detect_job.isRunning():
            return
        if self.job is not None and self.job.isRunning():
            return
        self.close_backend()
        self.chip.setText("بيدوّر على VoiceTut…")
        self.chip.setObjectName("Chip")
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)
        preferred = str(self.settings.value("python", "") or "")
        voice_dir = str(self.settings.value("voice_dir", "") or "")
        self.detect_job = DetectJob(preferred, voice_dir, self.force_mock)
        self.detect_job.done.connect(self.on_detected)
        self.detect_job.start()

    def on_detected(self, detection):
        self.close_backend()
        self.backend = detection.backend
        if not detection.ok:
            self.chip.setText("مش لاقي VoiceTut")
            self.chip.setObjectName("ChipBad")
            self.chip.style().unpolish(self.chip)
            self.chip.style().polish(self.chip)
            self.banner.setText(
                "مش لاقي VoiceTut على الجهاز. لو مسطّب الباكدج:\n"
                "    pip install voicetut-tts\n"
                "ولو مسطّب audio.cpp: شغّل السيرفر الأول\n"
                "    audiocpp_server --config server.json\n"
                "بعدها دوس «جرّب تاني»."
            )
            self.banner_row.setVisible(True)
            self.start_button.setEnabled(False)
            self.status.setText("مش لاقي VoiceTut")
            return
        self.banner_row.setVisible(False)
        self.chip.setText(self.backend.status_ar())
        self.chip.setObjectName("Chip")
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)
        try:
            speakers = self.backend.speakers()
        except Exception as exc:  # noqa: BLE001
            speakers = []
            self.status.setText("مش قادر أجيب قايمة الأصوات")
        self.chip.setText(self.backend.status_ar())
        self.speakers = list(speakers)
        self.resolver = Resolver([speaker.name for speaker in self.speakers])
        self._fill_voice_combos(self._saved_voices())
        self._rebuild_resolver()
        # a fresh install starts on the first two voices, not on two empty boxes
        if self.speakers and not self.voice_combos[0].currentData():
            position = self.voice_combos[0].findData(self.speakers[0].name)
            if position >= 0:
                self.voice_combos[0].setCurrentIndex(position)
        if len(self.speakers) >= 2 and not self.voice_combos[1].currentData():
            position = self.voice_combos[1].findData(self.speakers[1].name)
            if position >= 0:
                self.voice_combos[1].setCurrentIndex(position)
        self.apply_capabilities()
        self.start_button.setEnabled(bool(speakers))
        self.status.setText(f"جاهز · {len(speakers)} صوت" if speakers else "جاهز")
        self.refresh_strip()

    # ------------------------------------------------------------------ script
    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "افتح سكريبت", "", "سكريبتات (*.txt *.pdf *.md)")
        if not path:
            return
        try:
            text, kind, notes = load_any(path)
        except LoadError as exc:
            QMessageBox.warning(self, "مش قادر أفتح الملف", str(exc))
            return
        if kind == "pdf":
            text, dropped = self.trim_preamble(text)
            if dropped:
                notes = list(notes) + [
                    f"شلت أول {dropped} سطر قبل أول اسم معروف، لأنهم عنوان أو مقدمة مش من الحوار."
                ]
        self.editor.setPlainText(text)
        base = os.path.splitext(os.path.basename(path))[0]
        self.path_edit.setText(os.path.join(os.path.dirname(self.path_edit.text()) or ".", f"{base}.mp3"))
        if notes:
            QMessageBox.information(self, "ملاحظات على الملف", "\n".join(notes))

    def insert_sample(self):
        """The «مثال» button: a sample that uses the voices chosen right now."""
        names = [
            self.resolver.display_ar(name) if self.resolver else name
            for name in self.selected()
        ]
        self.editor.setPlainText(sample_script(names))
        self.editor.setFocus()

    def trim_preamble(self, text: str):
        """Drop a PDF's title and duration lines that sit above the first speaker."""
        lines = text.split("\n")
        if self.resolver is None:
            return text, 0
        for index, line in enumerate(lines):
            match = LINE_RE.match(line.strip())
            if match and self.resolver.resolve(match.group("name")):
                return "\n".join(lines[index:]), index
        return text, 0

    def selected(self):
        """The voices actually chosen, in picker order, empty ones dropped."""
        names = []
        for index, combo in enumerate(self.voice_combos):
            data = combo.currentData()
            if data == CLONE_KEY:
                name = self.clone_name(index)
                if name:
                    names.append(name)
            elif data:
                names.append(data)
        return names

    # ------------------------------------------------------------------ voices
    # ------------------------------------------------------------------ clones
    def clone_name(self, index: int) -> str:
        """The name a cloned slot answers to in the script: its slot number."""
        return f"صوت{index + 1}"

    def clone_stem(self, index: int) -> str:
        """The chosen clip's own name, kept as a second way to write it."""
        path = (self.clones[index]["path"] or "").strip()
        if not path:
            return ""
        return os.path.splitext(os.path.basename(path))[0].strip()

    def clone_forms(self, index: int) -> list:
        """Every spelling that reaches this slot in a script."""
        number = index + 1
        forms = [f"صوت{number}", f"صوت {number}", f"voice{number}", f"voice {number}",
                 f"Voice {number}", f"VOICE{number}"]
        stem = self.clone_stem(index)
        if stem and stem not in [speaker.name for speaker in self.speakers]:
            forms.append(stem)
        return forms

    def clone_map(self):
        """speaker name -> reference clip, for the renderer."""
        out = {}
        for index, combo in enumerate(self.voice_combos):
            if combo.currentData() != CLONE_KEY:
                continue
            name = self.clone_name(index)
            if not (self.clones[index]["path"] or "").strip():
                continue
            out[name] = {
                "path": self.clones[index]["path"],
                "text": (self.clones[index]["text"] or "").strip(),
            }
        return out

    def _clone_label(self, index: int) -> str:
        return f"صوت مستنسخ: صوت{index + 1}"

    def _refresh_clone_slot(self, index: int, rebuild: bool = True):
        widgets = self.clone_widgets[index]
        clone = self.clones[index]
        is_clone = self.voice_combos[index].currentData() == CLONE_KEY
        widgets["box"].setVisible(is_clone)
        self.clone_panel.setVisible(
            any(combo.currentData() == CLONE_KEY for combo in self.voice_combos)
        )
        if not is_clone:
            return
        path = clone["path"] or ""
        widgets["label"].setText(os.path.basename(path) if path else "مفيش ملف")
        widgets["label"].setToolTip(path)
        if widgets["text"].toPlainText() != (clone["text"] or ""):
            widgets["text"].blockSignals(True)
            widgets["text"].setPlainText(clone["text"] or "")
            widgets["text"].blockSignals(False)
        name = self.clone_name(index)
        stem = self.clone_stem(index)
        builtin = [speaker.name for speaker in self.speakers]
        if not path:
            widgets["hint"].setText(f"اختار ملف صوتي الأول، وبعده اكتب في السكريبت: {name}: الكلام")
        elif stem and stem in builtin:
            widgets["hint"].setText(
                f"هيتكتب في السكريبت باسم: «{name}:». اسم الملف «{stem}» نفس اسم صوت جاهز، "
                f"فاكتب {name} عشان يوصل للمستنسخ."
            )
        elif stem and stem != name:
            widgets["hint"].setText(f"هيتكتب في السكريبت باسم: «{name}:» (أو باسم الملف: «{stem}:»)")
        else:
            widgets["hint"].setText(f"هيتكتب في السكريبت باسم: «{name}:»")
        combo = self.voice_combos[index]
        position = combo.findData(CLONE_KEY)
        if position >= 0:
            combo.blockSignals(True)
            combo.setItemText(position, self._clone_label(index))
            combo.blockSignals(False)
        if rebuild:
            self._rebuild_resolver()

    def choose_clone_file(self, index: int):
        path, _ = QFileDialog.getOpenFileName(self, "اختار ملف صوتي للاستنساخ", "", AUDIO_FILTER)
        if not path:
            return
        self.clones[index]["path"] = path
        self._refresh_clone_slot(index)
        self._save_voices()
        self.refresh_strip()

    def on_clone_text(self, index: int, value: str):
        self.clones[index]["text"] = value
        self._save_voices()

    def _rebuild_resolver(self):
        names = [speaker.name for speaker in self.speakers]
        aliases = {}
        for index, combo in enumerate(self.voice_combos):
            if combo.currentData() != CLONE_KEY:
                continue
            name = self.clone_name(index)
            if name not in names:
                names.append(name)
            for form in self.clone_forms(index):
                for key in (ar_key(form), lat_key(form)):
                    if key:
                        aliases.setdefault(key, name)
        self.resolver = Resolver(names) if names else None
        if self.resolver is not None:
            for key, name in aliases.items():
                self.resolver.lookup.setdefault(key, name)

    def _saved_voices(self):
        saved = [str(self.settings.value(f"voice_{number}", "") or "") for number in range(1, 5)]
        if not any(saved):
            # carry over a choice made before there were four pickers
            saved = [
                str(self.settings.value("voice_a", "") or ""),
                str(self.settings.value("voice_b", "") or ""),
                "",
                "",
            ]
        return saved

    def _save_voices(self):
        for number, combo in enumerate(self.voice_combos, start=1):
            self.settings.setValue(f"voice_{number}", combo.currentData() or "")
        for number, clone in enumerate(self.clones, start=1):
            self.settings.setValue(f"clone_path_{number}", clone.get("path", ""))
            self.settings.setValue(f"clone_text_{number}", clone.get("text", ""))

    def _clone_supported(self) -> bool:
        caps = getattr(self.backend, "supports", {}) if self.backend else {}
        return bool(caps.get("clone", False))

    def _update_voice_enabled(self):
        has_speakers = bool(self.speakers)
        for index, combo in enumerate(self.voice_combos):
            ready = index == 0 or bool(self.voice_combos[index - 1].currentData())
            combo.setEnabled(has_speakers and ready)

    def _fill_voice_combos(self, wanted=None):
        """Every picker lists the voices no other picker has taken."""
        current = [str(combo.currentData() or "") for combo in self.voice_combos]
        if wanted is not None:
            current = [str(name or "") for name in list(wanted)[:4]]
            current += [""] * (4 - len(current))
        for index, combo in enumerate(self.voice_combos):
            taken = {current[other] for other in range(len(current)) if other != index and current[other]}
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("بدون", "")
            if self._clone_supported():
                combo.addItem(self._clone_label(index), CLONE_KEY)
            for speaker in self.speakers:
                if speaker.name in taken:
                    continue
                combo.addItem(voice_label(speaker.name, self.resolver), speaker.name)
            position = combo.findData(current[index])
            combo.setCurrentIndex(position if position >= 0 else 0)
            combo.blockSignals(False)
        self._update_voice_enabled()
        for index in range(len(self.voice_combos)):
            self._refresh_clone_slot(index, rebuild=False)

    def on_voice_changed(self, index: int):
        if not self.voice_combos[index].currentData():
            # an empty picker takes its followers with it
            for later in self.voice_combos[index + 1:]:
                if later.currentData():
                    later.blockSignals(True)
                    later.setCurrentIndex(0)
                    later.blockSignals(False)
        self._fill_voice_combos()
        self._rebuild_resolver()
        self._save_voices()
        self.refresh_strip()

    def refresh_strip(self):
        if not self.resolver:
            self._set_strip("مستني الأصوات…", bad=False)
            return
        voices = [voice for voice in self.selected() if voice]
        if not self.editor.toPlainText().strip():
            self._set_strip("مفيش كلام لسه — اكتب سطر بالشكل: الاسم: الكلام", bad=False)
            return parse_script("", self.resolver, voices)
        result = parse_script(self.editor.toPlainText(), self.resolver, voices)
        text = result.summary_ar(self.resolver.display_ar)
        if result.blocked:
            text += " — لازم تتصلح قبل التسجيل"
        self._set_strip(text, bad=result.blocked)
        return result

    def _set_strip(self, text: str, bad: bool):
        self.strip.setText(text)
        self.strip.setObjectName("StripBad" if bad else "Hint")
        self.strip.style().unpolish(self.strip)
        self.strip.style().polish(self.strip)
        if bad:
            self.start_button.setToolTip("فيه سطور محتاجة تتصلح — اضغط وهتشوف السطور بالأرقام")
        else:
            self.start_button.setToolTip("")

    # ------------------------------------------------------------------ render
    def toggle_render(self):
        if self.job and self.job.isRunning():
            self.status.setText("بيوقف…")
            self.job.requestInterruption()
            if self.backend:
                self.backend.cancel()
            return
        try:
            self._start_render()
        except Exception as exc:  # noqa: BLE001 - a failed press must never be silent
            self.decline("مش قادر أبدأ", f"حصل خطأ قبل ما التسجيل يبدأ: {type(exc).__name__}: {exc}")

    def eventFilter(self, watched, event):
        """A click on the normalise label works like a click on its switch."""
        if watched is getattr(self, "normalize_label", None) and event.type() == QEvent.Type.MouseButtonRelease:
            self.normalize_check.toggle()
            return True
        return super().eventFilter(watched, event)

    def note(self, message: str):
        """Say something small in the status line and the log, without a dialog."""
        self.status.setText(message)
        self.log.appendPlainText(message)

    def decline(self, title: str, message: str):
        """Say why nothing started: in the log, in the status line, and in a dialog."""
        self.log.appendPlainText("مفيش تسجيل: " + message)
        self.status.setText(message)
        QMessageBox.warning(self, title, message)

    @staticmethod
    def _issues_text(issues) -> str:
        return "\n".join(f"سطر {issue.line}: {issue.detail}" for issue in list(issues)[:20])

    def _start_render(self):
        result = self.refresh_strip()
        if result is None:
            self.decline("مستني الأصوات", "لسه بدوّر على أصوات VoiceTut. استنى ثانية وجرّب تاني.")
            return
        if self.backend is None:
            self.decline(
                "مفيش محرك",
                "مفيش محرك VoiceTut متوصل. من الإعدادات حدد مكان بايثون اللي فيه VoiceTut، أو شغّل سيرفر audio.cpp.",
            )
            return
        for index, combo in enumerate(self.voice_combos):
            if combo.currentData() != CLONE_KEY:
                continue
            path = (self.clones[index]["path"] or "").strip()
            if not path:
                self.decline(
                    "ملف الاستنساخ ناقص",
                    f"الخانة {index + 1} صوت مستنسخ بس مفيش ملف صوتي. اختار الملف أو سيبه «بدون».",
                )
                return
            if not os.path.exists(path):
                self.decline(
                    "ملف الاستنساخ مش موجود",
                    f"ملف الاستنساخ في الخانة {index + 1} مش موجود على الجهاز: {path}",
                )
                return
        if not self.selected():
            # one voice is enough: a monologue, or one person telling a story
            self.decline("اختار صوت", "اختار صوت واحد على الأقل من فوق، وبعدها اضغط تاني.")
            return
        if not result.turns:
            self.decline("مفيش كلام", "مفيش ولا سطر بالشكل الصح (اسم: الكلام).")
            return
        if result.blocked:
            blocking = [
                issue for issue in result.issues
                if issue.kind in ("unknown_name", "third_voice", "no_speaker", "reordered", "reversed", "too_many")
            ] or list(result.issues)
            try:
                IssuesDialog(
                    blocking,
                    self.resolver,
                    self,
                    direction=self.script_dir,
                    align=self.script_align,
                ).exec()
            except Exception as exc:  # noqa: BLE001 - the dialog must never swallow the press
                self.decline(
                    "فيه سطور محتاجة تتصلح",
                    self._issues_text(blocking) + f"\n(مش قادر أعرض شاشة الأخطاء: {exc})",
                )
            return
        out_path = self.path_edit.text().strip()
        if not out_path.lower().endswith(".mp3"):
            out_path += ".mp3"
            self.path_edit.setText(out_path)
        folder = os.path.dirname(out_path) or "."
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            self.decline(
                "مش قادر أحفظ هناك",
                f"مش قادر أعمل مجلد الحفظ: {folder}\n{exc.strerror or exc}. اختار مكان تاني من «مكان تاني».",
            )
            return
        self.settings.setValue("outdir", os.path.dirname(out_path))
        self.settings.setValue("gap", float(self.gap_spin.value()))
        self._save_voices()
        if self.player is not None:
            self.player.stop()
        self.settings.setValue("speed", float(self.speed_spin.value()))
        self.settings.setValue("num_step", int(self.steps_spin.value()))
        self.settings.setValue("guidance", float(self.guidance_spin.value()))
        self.settings.setValue("normalize", bool(self.normalize_check.isChecked()))
        self.total_chars = max(result.chars, 1)
        self._turn_count = len(result.turns)
        self.progress.setRange(0, self.total_chars)
        self.progress.setValue(0)
        self.started_at = time.time()
        self.log.clear()
        self.log.appendPlainText(f"{len(result.turns)} جملة · {self.total_chars} حرف · 192 kbps")
        self.job = RenderJob(
            self.backend,
            result.turns,
            out_path,
            float(self.gap_spin.value()),
            os.path.basename(out_path),
            params=self.params(),
        )
        self.job.progress.connect(self.on_progress)
        self.job.tick.connect(self.on_tick)
        self.job.turn_done.connect(self.on_turn_done)
        self.job.finished_ok.connect(self.on_finished)
        self.job.failed.connect(self.on_failed)
        self.set_running(True)
        self.job.start()

    def set_running(self, running: bool):
        self.start_button.setText("إيقاف" if running else "ابدأ التسجيل")
        self.start_button.setObjectName("Stop" if running else "Primary")
        self.start_button.style().unpolish(self.start_button)
        self.start_button.style().polish(self.start_button)
        for widget in (self.editor, self.open_button, self.sample_button, self.clear_button,
                       *self.voice_combos, self.path_edit, self.browse_button, self.gap_spin):
            widget.setEnabled(not running)

    def on_progress(self, index, done, total, audio):
        base = sum(len(turn.text) for turn in self._turns_before(index))
        self.progress.setValue(min(self.total_chars, base + done))
        elapsed = time.time() - self.started_at
        completed = max(self.progress.value(), 1)
        remaining = max(0, (self.total_chars - completed) * (elapsed / completed))
        if remaining < 60:
            left = f"فاضل حوالي {int(remaining)} ث"
        else:
            left = f"فاضل حوالي {int(remaining // 60)} دقيقة"
        self.status.setText(
            f"الجملة {index + 1} من {self._turn_count} · {int(audio)} ث صوت · {left}"
        )

    def on_tick(self, index, elapsed, quiet):
        """Nothing new from the worker: say so, so a slow chunk never looks frozen."""
        if quiet > 120:
            self.status.setText(
                f"الجملة {index + 1} من {self._turn_count} · بيشتغل… {int(elapsed)} ث · بطيء بس لسه شغال"
            )
        else:
            self.status.setText(f"الجملة {index + 1} من {self._turn_count} · بيشتغل… {int(elapsed)} ث")

    def _turns_before(self, index):
        if not self.job:
            return []
        return self.job.turns[:index]

    def on_turn_done(self, index, speaker, seconds):
        name = self.resolver.display_ar(speaker) if self.resolver else speaker
        self.log.appendPlainText(f"{index + 1} · {name} · {seconds:.1f} ث")

    def on_finished(self, info):
        self.set_running(False)
        self.current_out = info.get("path", "")
        self.progress.setValue(self.progress.maximum())
        minutes = int(info.get("seconds", 0) // 60)
        seconds = int(info.get("seconds", 0) % 60)
        kbps = int(info.get("bit_rate", 0)) // 1000
        self.status.setText(f"تم · {minutes}:{seconds:02d} · {kbps} kbps")
        self.status.setToolTip(self.current_out)
        self.log.appendPlainText("خلص")
        self.log.appendPlainText(self.current_out)
        self.play_button.setEnabled(os.path.exists(self.current_out))
        if self.player is not None:
            self.player.load(self.current_out, float(info.get("seconds") or 0.0))
        self.job = None

    def on_failed(self, message):
        self.set_running(False)
        self.status.setText("اتوقف")
        self.log.appendPlainText(message)
        QMessageBox.warning(self, "التسجيل وقف", message)
        self.job = None

    def choose_output(self):
        path, _ = QFileDialog.getSaveFileName(self, "الملف الناتج", self.path_edit.text(), "MP3 (*.mp3)")
        if path:
            self.path_edit.setText(path)

    # ------------------------------------------------------------------ lifecycle
    def shutdown(self):
        """Stop the job and leave no worker process behind."""
        if self.player is not None:
            self.player.stop()
        if self.job is not None and self.job.isRunning():
            self.job.requestInterruption()
            if self.backend:
                self.backend.cancel()
            self.job.wait(3000)
        self.close_backend()

    def closeEvent(self, event):  # noqa: N802 - Qt naming
        try:
            self.shutdown()
        finally:
            super().closeEvent(event)
