"""Small reusable UI pieces: on/off switches, section boxes and the SWM spinner."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QPainter,
    QPen,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import theme


class ElidingLabel(QLabel):
    """A one-line label that shows an ellipsis instead of clipping or growing.

    Section headers are often squeezed by the splitter handles.  A normal QLabel
    either keeps its full size (and pushes the neighbouring buttons out of the
    section) or clips the last word with no hint that more text exists.  This
    label always keeps its full text in a tooltip and paints an ellipsis when the
    available width is too small.
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = ""
        self._elide_mode = Qt.TextElideMode.ElideRight
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(18)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt API
        self._full_text = str(text or "")
        super().setText(self._full_text)
        self._update_elision()

    def fullText(self) -> str:  # noqa: N802 - mirror Qt naming
        return self._full_text

    def set_elide_mode(self, mode: Qt.TextElideMode) -> None:
        self._elide_mode = mode
        self._update_elision()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        hint = super().sizeHint()
        return QSize(min(hint.width(), 640), hint.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        hint = super().minimumSizeHint()
        return QSize(18, hint.height())

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._update_elision()

    def _update_elision(self) -> None:
        if self.textFormat() == Qt.TextFormat.RichText:
            return
        width = max(0, self.contentsRect().width())
        if width <= 0:
            return
        elided = self.fontMetrics().elidedText(
            self._full_text, self._elide_mode, width
        )
        if elided != super().text():
            super().setText(elided)
        if elided != self._full_text:
            self.setToolTip(self._full_text)


class OverflowBar(QWidget):
    """A horizontal row that moves controls that no longer fit into a "…" menu.

    Qt layouts shrink buttons until their text is clipped, which looks like one
    control is painted on top of another when the viewer is narrow.  Instead of
    clipping, this row keeps the most important controls visible and puts the
    rest (buttons, switches, combo boxes, labels) into a compact overflow menu.
    """

    def __init__(self, parent=None, spacing: int = 8):
        super().__init__(parent)
        self._items: list[tuple[QWidget, int]] = []
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(max(0, spacing))
        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setMinimumWidth(0)
        self._more = QToolButton()
        self._more.setText("…")
        self._more.setToolTip("More controls")
        self._more.setAccessibleName("More controls")
        self._more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._menu = QMenu(self._more)
        self._more.setMenu(self._menu)
        self._more.hide()
        # Controls keep their natural width and sit at the start of the row;
        # the stretch takes the spare space instead of inflating every button.
        self._layout.addStretch(1)
        self._layout.addWidget(self._more)
        self._relayout_pending = False
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    # -- construction -------------------------------------------------------

    def addWidget(self, widget: QWidget, priority: int = 0) -> None:  # noqa: N802
        """Add a control; lower priority values move into the menu first."""
        if widget is None or widget is self._more:
            return
        self._items.append((widget, int(priority)))
        # Labels that elide (Ignored/Expanding width) absorb the spare space;
        # buttons and combo boxes keep their natural width.
        policy = widget.sizePolicy().horizontalPolicy()
        stretch = 1 if policy in (
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        ) else 0
        self._layout.insertWidget(max(0, self._layout.count() - 2), widget, stretch)

    def set_priority(self, widget: QWidget, priority: int) -> None:
        """Raise or lower a control so an active one stays out of the menu."""
        for index, (existing, _old) in enumerate(self._items):
            if existing is widget:
                self._items[index] = (widget, int(priority))
                self._schedule_relayout()
                return

    def add_layout(self, layout, priority: int = 0) -> None:
        """Add a small layout as controls; each child is added individually."""
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self.addWidget(widget, priority)
            elif item.layout() is not None:
                self.add_layout(item.layout(), priority)

    def overflow_button(self) -> QToolButton:
        return self._more

    def hidden_widgets(self) -> list[QWidget]:
        return [widget for widget, _priority in self._items if widget.isHidden()]

    def clear(self) -> None:
        for widget, _priority in self._items:
            self._layout.removeWidget(widget)
            widget.setParent(None)
            widget.deleteLater()
        self._items.clear()
        self._menu.clear()
        self._more.hide()

    # -- layout -------------------------------------------------------------

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        if not self._items:
            return QSize(0, super().sizeHint().height())
        width = 0
        for widget, _priority in self._items:
            width += max(0, widget.sizeHint().width())
        width += max(0, len(self._items) - 1) * self._layout.spacing()
        height = max(
            [widget.sizeHint().height() for widget, _ in self._items]
            + [self._more.sizeHint().height(), super().sizeHint().height()]
        )
        return QSize(width, height)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(
            self._more.sizeHint().width(),
            max(self._more.sizeHint().height(), super().minimumSizeHint().height()),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._schedule_relayout()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._schedule_relayout()

    def event(self, event) -> bool:
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Show):
            self._schedule_relayout()
        return super().event(event)

    def _schedule_relayout(self) -> None:
        if self._relayout_pending:
            return
        self._relayout_pending = True
        QTimer.singleShot(0, self._relayout)

    def _relayout(self) -> None:
        self._relayout_pending = False
        if not self._items or not self.isVisible():
            return
        available = max(0, self.contentsRect().width())
        if available <= 0:
            return
        spacing = self._layout.spacing()
        margin = self._layout.contentsMargins()
        available -= margin.left() + margin.right()
        more_width = self._more.sizeHint().width()

        widths = {widget: max(0, widget.sizeHint().width())
                  for widget, _priority in self._items}
        wanted = sum(widths.values()) + max(0, len(self._items) - 1) * spacing
        if wanted <= available:
            for widget, _priority in self._items:
                widget.show()
            self._more.hide()
            self._rebuild_menu()
            return

        # Keep the highest-priority controls.  Ties are resolved in layout
        # order: controls towards the right are the first to move into "…".
        order = sorted(
            enumerate(self._items),
            key=lambda pair: (-pair[1][1], -pair[0]),
        )
        hidden: set[QWidget] = set()
        used = 0
        keep = set()
        budget = max(0, available - more_width - spacing)
        for index, (widget, _priority) in order:
            cost = widths[widget] + (spacing if keep else 0)
            if used + cost <= budget:
                keep.add(widget)
                used += cost
            else:
                hidden.add(widget)
        for widget, _priority in self._items:
            widget.setVisible(widget in keep)
        self._more.setVisible(bool(hidden))
        self._rebuild_menu()

    def _rebuild_menu(self) -> None:
        self._menu.clear()
        hidden = [widget for widget, _priority in self._items if widget.isHidden()]
        for widget in hidden:
            if isinstance(widget, QComboBox):
                submenu = self._menu.addMenu(self._combo_title(widget))
                for index in range(widget.count()):
                    action = submenu.addAction(widget.itemText(index))
                    action.setCheckable(True)
                    action.setChecked(index == widget.currentIndex())
                    action.setEnabled(widget.isEnabled())
                    action.triggered.connect(
                        lambda _checked=False, w=widget, i=index: w.setCurrentIndex(i)
                    )
                continue
            if isinstance(widget, QAbstractButton):
                text = widget.text().strip() or widget.toolTip() or "Control"
                action = self._menu.addAction(text)
                action.setEnabled(widget.isEnabled())
                if widget.isCheckable():
                    action.setCheckable(True)
                    action.setChecked(widget.isChecked())
                    action.triggered.connect(
                        lambda checked=False, w=widget: w.setChecked(bool(checked))
                    )
                else:
                    action.triggered.connect(widget.click)
                continue
            if isinstance(widget, QLabel):
                text = widget.text().strip()
                action = self._menu.addAction(text or widget.toolTip() or "—")
                action.setEnabled(False)
                continue
            action = self._menu.addAction(widget.toolTip() or "Control")
            action.setEnabled(False)

    @staticmethod
    def _combo_title(combo: QComboBox) -> str:
        if combo.accessibleName():
            return combo.accessibleName()
        label = combo.toolTip().split(".", 1)[0].strip()
        if label:
            return label
        return f"{combo.count()} choices"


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
        head.setContentsMargins(10, 4, 8, 4)
        head.setSpacing(8)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(0)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("boxTitle")
        text_col.addWidget(self.title_label)
        self.subtitle_label = ElidingLabel(subtitle)
        self.subtitle_label.setObjectName("muted")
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
        self.body_layout.setContentsMargins(10, 6, 10, 8)
        self.body_layout.setSpacing(6)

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


class NotificationCenter(QWidget):
    """Stacked, closable activity cards anchored to the bottom-right corner.

    Errors stay until the reader closes them; information and warnings fade after
    a few seconds.  Every card owns its close button at the top, so the newest
    message can never cover the way to dismiss an older one.
    """

    _KINDS = {
        "info": ("Notice", "#4da3ff", 7000),
        "success": ("Done", "#3fb950", 6000),
        "warning": ("Warning", "#e3b341", 12000),
        "error": ("Error", "#ff5d52", 0),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("notificationCenter")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(9)
        self._cards: list[QFrame] = []
        self._timers: dict[QFrame, QTimer] = {}
        self.hide()

    def show_message(
        self,
        kind: str,
        title: str,
        message: str = "",
        timeout_ms: int | None = None,
    ) -> None:
        kind = kind if kind in self._KINDS else "info"
        default_title, colour, default_timeout = self._KINDS[kind]
        title = str(title or default_title)
        message = str(message or "").strip()

        card = QFrame()
        card.setObjectName("noticeCard")
        card.setProperty("kind", kind)
        card.setStyleSheet(self._card_style(colour))
        outer = QVBoxLayout(card)
        outer.setContentsMargins(13, 9, 9, 12)
        outer.setSpacing(5)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        badge = QLabel(default_title.upper())
        badge.setObjectName("noticeBadge")
        badge.setStyleSheet(f"color: {colour}; font-size: 10px; font-weight: 800;"
                            " letter-spacing: 1px;")
        top.addWidget(badge, 1)
        close = QPushButton("×")
        close.setObjectName("noticeClose")
        close.setFixedSize(24, 24)
        close.setToolTip("Close this message")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(lambda _=False, c=card: self.dismiss(c))
        top.addWidget(close, 0)
        outer.addLayout(top)

        heading = QLabel(title)
        heading.setObjectName("noticeTitle")
        heading.setWordWrap(True)
        outer.addWidget(heading)

        if message:
            body = QLabel(message)
            body.setObjectName("noticeBody")
            body.setWordWrap(True)
            body.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByMouse
            )
            outer.addWidget(body)

        self._lay.addWidget(card)
        self._cards.append(card)
        while len(self._cards) > 4:
            self.dismiss(self._cards[0], immediate=True)

        timeout = default_timeout if timeout_ms is None else int(timeout_ms)
        if timeout > 0:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda c=card: self.dismiss(c))
            timer.start(timeout)
            self._timers[card] = timer

        self.show()
        self.raise_()
        self.reposition()
        card.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def _card_style(self, colour: str) -> str:
        return (
            "QFrame#noticeCard {"
            f" background: {theme.PANEL};"
            f" border: 1px solid {colour}; border-left: 4px solid {colour};"
            " border-radius: 10px; }"
            " QLabel { background: transparent; }"
            " QLabel#noticeTitle { font-size: 13.5px; font-weight: 750;"
            f" color: {theme.TEXT}; }}"
            f" QLabel#noticeBody {{ color: {theme.MUTED}; font-size: 12.5px; }}"
            " QPushButton#noticeClose { background: transparent; border: none;"
            f" color: {theme.MUTED}; font-size: 18px; font-weight: 700; padding: 0;"
            " min-height: 0; }"
            f" QPushButton#noticeClose:hover {{ color: {theme.TEXT};"
            f" background: {theme.PANEL_ALT}; border-radius: 12px; }}"
        )

    def dismiss(self, card: QFrame, immediate: bool = False) -> None:
        if card not in self._cards:
            return
        timer = self._timers.pop(card, None)
        if timer is not None:
            timer.stop()
        self._cards.remove(card)
        self._lay.removeWidget(card)
        card.hide()
        card.deleteLater()
        if not self._cards:
            self.hide()
        else:
            self.reposition()

    def clear_all(self) -> None:
        for card in list(self._cards):
            self.dismiss(card, immediate=True)

    def count(self) -> int:
        return len(self._cards)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        width = max(300, min(460, parent.width() - 36))
        self.setFixedWidth(width)
        self._lay.activate()
        wanted = max(self.sizeHint().height(), 64)
        max_height = max(100, parent.height() - 94)
        height = min(wanted, max_height)
        self.setFixedHeight(height)
        x = max(12, parent.width() - width - 18)
        y = max(12, parent.height() - height - 48)
        self.move(x, y)
        self.raise_()


class NewsPanel(QWidget):
    """Scrollable in-dock message log used for every warning and notice.

    The old floating notification stack covered camera labels, tables and the
    bottom sections.  Keeping messages in their own tab means a warning can
    never paint over working content, while the unread count still makes a new
    message obvious.
    """

    unreadChanged = Signal(int)

    _KINDS = {
        "info": ("Notice", "#4da3ff"),
        "success": ("Done", "#3fb950"),
        "warning": ("Warning", "#e3b341"),
        "error": ("Error", "#ff5d52"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("newsPanel")
        self._cards: list[QFrame] = []
        self._unread = 0

        head = QHBoxLayout()
        head.setContentsMargins(10, 8, 10, 4)
        head.setSpacing(9)
        title = QLabel("Logs")
        title.setObjectName("sectionTitle")
        hint = ElidingLabel("Warnings, errors and notices stay here until you clear them.")
        hint.setObjectName("muted")
        self.btn_clear = QPushButton("Clear all")
        self.btn_clear.setObjectName("toolbar")
        self.btn_clear.setToolTip("Remove every message from the log")
        self.btn_clear.clicked.connect(self.clear_all)
        head.addWidget(title)
        head.addWidget(hint, 1)
        head.addWidget(self.btn_clear)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._list = QWidget()
        self._lay = QVBoxLayout(self._list)
        self._lay.setContentsMargins(10, 4, 10, 12)
        self._lay.setSpacing(8)
        self._empty = QLabel(
            "No messages yet. Warnings and activity notices appear here instead "
            "of covering the camera, tables or sections."
        )
        self._empty.setObjectName("muted")
        self._empty.setWordWrap(True)
        self._lay.addWidget(self._empty)
        self._lay.addStretch(1)
        self.scroll.setWidget(self._list)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(self.scroll, 1)

    def show_message(
        self,
        kind: str,
        title: str,
        message: str = "",
        timeout_ms: int | None = None,
    ) -> None:
        del timeout_ms  # messages stay until dismissed or cleared
        kind = kind if kind in self._KINDS else "info"
        default_title, colour = self._KINDS[kind]
        title = str(title or default_title)
        message = str(message or "").strip()

        card = QFrame()
        card.setObjectName("newsCard")
        card.setProperty("kind", kind)
        card.setStyleSheet(self._card_style(colour))
        outer = QVBoxLayout(card)
        outer.setContentsMargins(12, 8, 9, 10)
        outer.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        badge = QLabel(default_title.upper())
        badge.setObjectName("noticeBadge")
        badge.setStyleSheet(
            f"color: {colour}; font-size: 10.5px; font-weight: 800;"
            " letter-spacing: 1px;"
        )
        top.addWidget(badge, 1)
        close = QPushButton("×")
        close.setObjectName("noticeClose")
        close.setFixedSize(24, 24)
        close.setToolTip("Dismiss this message")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(lambda _=False, c=card: self.dismiss(c))
        top.addWidget(close, 0)
        outer.addLayout(top)

        heading = QLabel(title)
        heading.setObjectName("noticeTitle")
        heading.setWordWrap(True)
        outer.addWidget(heading)

        if message:
            body = QLabel(message)
            body.setObjectName("noticeBody")
            body.setWordWrap(True)
            body.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByMouse
            )
            outer.addWidget(body)

        self._empty.hide()
        self._lay.insertWidget(0, card)
        self._cards.insert(0, card)
        self._unread += 1
        self.unreadChanged.emit(self._unread)
        QTimer.singleShot(0, self._scroll_to_top)

    def _scroll_to_top(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.minimum())

    def _card_style(self, colour: str) -> str:
        return (
            "QFrame#newsCard {"
            f" background: {theme.PANEL};"
            f" border: 1px solid {colour}; border-left: 4px solid {colour};"
            " border-radius: 8px; }"
            " QLabel { background: transparent; }"
            " QLabel#noticeTitle { font-size: 14.5px; font-weight: 750;"
            f" color: {theme.TEXT}; }}"
            f" QLabel#noticeBody {{ color: {theme.MUTED}; font-size: 13.5px; }}"
            " QPushButton#noticeClose { background: transparent; border: none;"
            f" color: {theme.MUTED}; font-size: 18px; font-weight: 700; padding: 0;"
            " min-height: 0; }"
            f" QPushButton#noticeClose:hover {{ color: {theme.TEXT};"
            f" background: {theme.PANEL_ALT}; border-radius: 12px; }}"
        )

    def dismiss(self, card: QFrame) -> None:
        if card not in self._cards:
            return
        self._cards.remove(card)
        self._lay.removeWidget(card)
        card.hide()
        card.deleteLater()
        if not self._cards:
            self._empty.show()

    def refresh_theme(self) -> None:
        """Recolour cards created before a light/dark theme switch."""
        for card in list(self._cards):
            kind = str(card.property("kind") or "info")
            _, colour = self._KINDS.get(kind, self._KINDS["info"])
            card.setStyleSheet(self._card_style(colour))

    def clear_all(self) -> None:
        for card in list(self._cards):
            self.dismiss(card)
        self._unread = 0
        self.unreadChanged.emit(0)

    def count(self) -> int:
        return len(self._cards)

    def unread_count(self) -> int:
        return self._unread

    def mark_read(self) -> None:
        if self._unread:
            self._unread = 0
            self.unreadChanged.emit(0)

    def reposition(self) -> None:
        """Compatibility with the old floating centre; nothing to reposition."""
        return


_ROUTING = {"installed": False}


def install_message_routing(window) -> bool:
    """Route information/warning/error dialogs to the window's Logs tab.

    File pickers and confirmation questions stay modal; only the one-button
    message boxes are converted. This keeps every panel's feedback inside the
    scrollable Logs tab instead of painting it over the camera or tables.
    """
    if _ROUTING.get("installed"):
        return True
    centre = getattr(window, "notifications", None)
    if centre is None:
        return False

    original = {
        "information": QMessageBox.information,
        "warning": QMessageBox.warning,
        "critical": QMessageBox.critical,
    }
    kind_for = {
        "information": "info",
        "warning": "warning",
        "critical": "error",
    }

    def make_router(name):
        def routed(parent, title, text, *args, **kwargs):
            target = None
            try:
                target = parent.window() if parent is not None else None
            except (AttributeError, RuntimeError):
                target = None
            notifier = getattr(target, "notifications", None)
            if notifier is None:
                active = QApplication.activeWindow()
                notifier = getattr(active, "notifications", None)
            if notifier is not None:
                notifier.show_message(kind_for[name], str(title), str(text))
                return QMessageBox.StandardButton.Ok
            return original[name](parent, title, text, *args, **kwargs)

        return staticmethod(routed)

    try:
        QMessageBox.information = make_router("information")
        QMessageBox.warning = make_router("warning")
        QMessageBox.critical = make_router("critical")
    except (AttributeError, TypeError):
        return False
    _ROUTING["installed"] = True
    return True


class CodeSnippetDialog(QDialog):
    """A focused code subpage: path header, highlighted range and copy action."""

    def __init__(
        self,
        path: str,
        text: str,
        start: int | None = None,
        end: int | None = None,
        note: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.path = str(path or "code")
        self.text = str(text or "")
        self.setWindowTitle(f"Code — {self.path}")
        self.resize(1080, 760)
        self.setMinimumSize(620, 420)
        self.setObjectName("codeSnippetDialog")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(9)

        top = QHBoxLayout()
        top.setSpacing(10)
        path_label = QLabel(self.path)
        path_label.setObjectName("codePath")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        top.addWidget(path_label, 1)
        self.btn_copy = QPushButton("Copy code")
        self.btn_copy.setObjectName("ghost")
        self.btn_copy.clicked.connect(self._copy)
        top.addWidget(self.btn_copy, 0)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        top.addWidget(close, 0)
        outer.addLayout(top)

        if note:
            note_label = QLabel(note)
            note_label.setObjectName("muted")
            note_label.setWordWrap(True)
            outer.addWidget(note_label)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("codeEditor")
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        try:
            font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        except (AttributeError, TypeError):
            font = QFont("Consolas")
        font.setPointSize(max(10, font.pointSize()))
        self.editor.setFont(font)
        self.editor.setPlainText(self.text)
        outer.addWidget(self.editor, 1)

        self._highlight(start, end)

    def _highlight(self, start, end) -> None:
        total = max(1, self.editor.document().blockCount())
        try:
            first = max(1, min(int(start), total)) if start else None
            last = max(1, min(int(end), total)) if end else first
        except (TypeError, ValueError):
            first = last = None
        if first is None:
            return
        block = self.editor.document().findBlockByNumber(first - 1)
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        count = max(0, (last or first) - first)
        if count:
            cursor.movePosition(
                QTextCursor.MoveOperation.Down,
                QTextCursor.MoveMode.KeepAnchor,
                count,
            )
        selection = QTextEdit.ExtraSelection()
        selection.cursor = cursor
        selection.format.setBackground(QColor("#3a3218"))
        selection.format.setForeground(QColor("#fff4c7"))
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self.editor.setExtraSelections([selection])
        self.editor.setTextCursor(cursor)
        self.editor.centerCursor()

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.text)
        self.btn_copy.setText("Copied")
        QTimer.singleShot(1300, lambda: self.btn_copy.setText("Copy code"))


def show_code_snippet(
    parent,
    path: str,
    text: str,
    start: int | None = None,
    end: int | None = None,
    note: str = "",
) -> CodeSnippetDialog:
    """Open (or reuse) the code subpage and keep a reference on the window."""
    window = parent.window() if parent is not None else None
    old = getattr(window, "_code_dialog", None)
    if old is not None:
        try:
            old.close()
        except RuntimeError:
            pass
    dialog = CodeSnippetDialog(
        path, text, start=start, end=end, note=note, parent=window
    )
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    if window is not None:
        window._code_dialog = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
