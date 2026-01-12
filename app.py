from __future__ import annotations

import sys
from PySide6 import QtWidgets

from gui.main_window import MainWindow


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    win = MainWindow()
    win.resize(1100, 700)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
