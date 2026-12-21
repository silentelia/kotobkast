#!/usr/bin/env python3
"""Entry point: python3 -m kotobkast [--mock] [--version]"""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from . import __version__
from .ui import APP_NAME, MainWindow, app_icon, install_arrow_style, pick_font


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {__version__}")
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--mock", action="store_true", help="use the test tone backend")
    args, qt_args = parser.parse_known_args(argv)

    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0

    # Before the QApplication exists: this ties the window to
    # /usr/share/applications/kotobkast.desktop, so the dock shows the app icon
    # and name instead of a generic gear.
    QApplication.setDesktopFileName("kotobkast")
    # argv[0] and applicationName become the two halves of WM_CLASS. Both are
    # "kotobkast" so the desktop entry's StartupWMClass matches the window
    # exactly, whichever half the shell decides to look at.
    app = QApplication(["kotobkast"] + qt_args)
    app.setApplicationName("kotobkast")
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName("kotobkast")
    app.setWindowIcon(app_icon())
    app.setApplicationVersion(__version__)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setFont(pick_font())
    install_arrow_style()

    window = MainWindow(force_mock=args.mock)
    app.aboutToQuit.connect(window.shutdown)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
