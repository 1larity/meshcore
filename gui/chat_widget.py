\
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from PySide6 import QtCore, QtWidgets


@dataclass(frozen=True)
class ChatLine:
    ts: int
    sender: str
    direction: str  # in/out
    text: str
    snr: Optional[float] = None
    path_len: Optional[int] = None


class ChatWidget(QtWidgets.QWidget):
    sendRequested = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)

        self._title = QtWidgets.QLabel("Chat")
        self._title.setStyleSheet("font-weight:600;")

        self._view = QtWidgets.QTextBrowser()
        self._view.setOpenExternalLinks(False)

        self._edit = QtWidgets.QLineEdit()
        self._edit.setPlaceholderText("Type a message...")
        self._btn_send = QtWidgets.QPushButton("Send")
        self._btn_send.clicked.connect(self._on_send)
        self._edit.returnPressed.connect(self._on_send)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._edit, 1)
        row.addWidget(self._btn_send)

        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(self._title)
        lay.addWidget(self._view, 1)
        lay.addLayout(row)

    def set_title(self, text: str) -> None:
        self._title.setText(text)

    def clear(self) -> None:
        self._view.clear()

    def append_line(self, line: ChatLine) -> None:
        t = datetime.utcfromtimestamp(max(0, int(line.ts))).strftime("%H:%M:%S") if line.ts else "--:--:--"
        meta = []
        if line.snr is not None:
            meta.append(f"SNR={line.snr}")
        if line.path_len is not None:
            meta.append(f"path={line.path_len}")
        meta_s = f" ({', '.join(meta)})" if meta else ""
        prefix = "←" if line.direction == "in" else "→"
        html = f"<div><b>{prefix} {t} {line.sender}</b>{meta_s}: {self._escape(line.text)}</div>"
        self._view.append(html)

    def _escape(self, s: str) -> str:
        return (
            s.replace("&", "&amp;")
             .replace("<", "&lt;")
             .replace(">", "&gt;")
             .replace('"', "&quot;")
        )

    def _on_send(self) -> None:
        text = self._edit.text().strip()
        if not text:
            return
        self._edit.clear()
        self.sendRequested.emit(text)
