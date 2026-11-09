"""Small reusable UI pieces: on/off switches, section boxes and the SWM spinner."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import theme


class FullTextToolTip(QObject):
    """Show the complete cell text when a narrow/elided table is hovered.

    Tables are often minimized or have narrow columns, so the visible text is
    shortened with an ellipsis.  Hovering a cell must still reveal the full
    signal name (and its value); this filter reads the underlying model instead
    of relying on the painted, clipped text.
    """

    def __init__(self, view, parent=None):
        super().__init__(parent or view)
        self.view = view

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.Type.ToolTip:
            try:
                index = self.view.indexAt(event.pos())
            except (AttributeError, TypeError):
                index = None
            if index is not None and index.isValid():
                text = index.data(Qt.ItemDataRole.DisplayRole)
                if text not in (None, ""):
                    tooltip = index.data(Qt.ItemDataRole.ToolTipRole)
                    QToolTip.showText(
                        event.globalPos(), str(tooltip or text), self.view
                    )
                    return True
        return super().eventFilter(obj, event)


def install_full_text_tooltips(view):
    """Enable full-text hover tooltips on a QTableWidget/QTableView/QTreeView."""
    if view is None:
        return None
    try:
        view.setMouseTracking(True)
        if view.viewport() is not None:
            view.viewport().setMouseTracking(True)
    except AttributeError:
        pass
    helper = FullTextToolTip(view)
    target = view.viewport() if view.viewport() is not None else view
    target.installEventFilter(helper)
    # Keep the filter alive for as long as the view lives.
    view._full_text_tooltip = helper
    return helper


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

        self.header.setToolTip(title)
        self.title_label.setToolTip(title)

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
        self.toggle.setText("▲ Collapse" if expanded else "▼ Expand")
        self.toggle.setToolTip(
            "Minimize this section and leave only its title"
            if expanded
            else "Show this section again"
        )

    def set_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        self.toggle.blockSignals(True)
        self.toggle.setChecked(expanded)
        self.toggle.blockSignals(False)
        self._sync(expanded)

    def is_expanded(self) -> bool:
        return self._expanded


class BusyOverlay(QWidget):
    """A non-blocking SWM loading card drawn over the main window.

    The card is deliberately not modal: the spinning arc and blue/white SWM
    wordmark communicate that a read, download or upload is still running, while
    the overlay ignores mouse events so the user can keep inspecting the app.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._message = "Loading..."
        self._angle = 0
        self._active = False
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)
        self.hide()

    # -- state --------------------------------------------------------------

    def show_busy(self, message: str = "Loading...") -> None:
        self._message = str(message or "Loading...")
        self._active = True
        self._angle = 0
        self._timer.start()
        self.show()
        self.raise_()
        self.update()

    def hide_busy(self) -> None:
        self._active = False
        self._timer.stop()
        self.hide()

    def is_busy(self) -> bool:
        return self._active

    def message(self) -> str:
        return self._message

    def set_message(self, message: str) -> None:
        self._message = str(message or "Loading...")
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    # -- painting -----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(8, 11, 16, 120))

        centre = self.rect().center()
        cx, cy = float(centre.x()), float(centre.y())
        card = QRectF(cx - 155, cy - 82, 310, 164)
        p.setPen(QPen(QColor(theme.ACCENT), 1.0))
        p.setBrush(QColor(27, 29, 33, 238))
        p.drawRoundedRect(card, 14, 14)

        ring = QRectF(cx - 35, cy - 60, 70, 70)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#2a3a52"), 6.0))
        p.drawArc(ring, 0, 360 * 16)
        p.setPen(QPen(
            QColor(theme.ACCENT), 6.0,
            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
        ))
        p.drawArc(ring, (90 - self._angle) * 16, 250 * 16)

        font = QFont(self.font())
        font.setBold(True)
        font.setPointSize(max(15, font.pointSize() + 5))
        p.setFont(font)
        p.setPen(QColor("#ffffff"))
        p.drawText(
            QRectF(cx - 42, cy - 44, 84, 38),
            Qt.AlignmentFlag.AlignCenter,
            "SWM",
        )

        message_font = QFont(self.font())
        message_font.setPointSize(max(9, message_font.pointSize()))
        p.setFont(message_font)
        p.setPen(QColor(theme.TEXT))
        p.drawText(
            QRectF(card.left() + 16, cy + 22, card.width() - 32, 34),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap,
            self._message,
        )
        hint = "Please wait — this can take a moment"
        p.setPen(QColor(theme.MUTED))
        p.drawText(
            QRectF(card.left() + 16, card.bottom() - 30, card.width() - 32, 20),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            hint,
        )
        p.end()
