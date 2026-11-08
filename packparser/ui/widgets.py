"""Small reusable UI pieces: on/off switches and open/close section boxes."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class SwitchButton(QPushButton):
    """A checkable button that reads as a clear ON/OFF switch.

    The text and colour change with the state, so the control is never ambiguous:
    ``Boxes ON`` means the boxes are visible, ``Events OFF`` means the event rows
    are hidden.  It is deliberately separate from any nearby label or drawing so
    clicking it cannot also seek, select or collapse something else.
    """

    def __init__(self, label: str, checked: bool = True, parent=None):
        super().__init__(parent)
        self._label = label
        self.setObjectName("switchChip")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggled.connect(self._refresh)
        self.setChecked(checked)
        self._refresh(self.isChecked())

    def _refresh(self, checked: bool) -> None:
        self.setText(f"{self._label} {'ON' if checked else 'OFF'}")
        self.setToolTip(
            f"{self._label} is {'on' if checked else 'off'} — click to "
            f"turn it {'off' if checked else 'on'}"
        )

    def set_on(self, checked: bool) -> None:
        self.setChecked(bool(checked))


class CollapsibleBox(QFrame):
    """A titled section with its own open/close switch.

    Only the switch toggles the section.  The title itself is a plain label, so
    selecting text in the contents or clicking a title cannot accidentally close
    the section.  The header and body are visually separated by a rule and by
    explicit margins.
    """

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        expanded: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("boxCard")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.header = QFrame()
        self.header.setObjectName("boxHeader")
        head = QHBoxLayout(self.header)
        head.setContentsMargins(12, 9, 10, 9)
        head.setSpacing(12)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("boxTitle")
        text_col.addWidget(self.title_label)
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("muted")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setVisible(bool(subtitle))
        text_col.addWidget(self.subtitle_label)
        head.addLayout(text_col, 1)

        self.toggle = QPushButton()
        self.toggle.setObjectName("boxSwitch")
        self.toggle.setCheckable(True)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.toggled.connect(self._sync)
        head.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)

        self.rule = QFrame()
        self.rule.setObjectName("boxRule")
        self.rule.setFrameShape(QFrame.Shape.HLine)
        self.rule.setFrameShadow(QFrame.Shadow.Plain)

        self.body = QWidget()
        self.body.setObjectName("boxBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(12, 9, 12, 11)
        self.body_layout.setSpacing(8)

        outer.addWidget(self.header)
        outer.addWidget(self.rule)
        outer.addWidget(self.body)

        self.set_expanded(expanded)

    def _sync(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self.body.setVisible(bool(expanded))
        self.rule.setVisible(bool(expanded))
        self.toggle.setText("▲ Hide" if expanded else "▼ Show")
        self.toggle.setToolTip(
            "Close this section" if expanded else "Open this section"
        )

    def set_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        self.toggle.blockSignals(True)
        self.toggle.setChecked(expanded)
        self.toggle.blockSignals(False)
        self._sync(expanded)

    def is_expanded(self) -> bool:
        return self._expanded
