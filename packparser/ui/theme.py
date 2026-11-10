"""Shared light and dark styling for the desktop app.

Design rules (one place, so every panel looks the same):

* **Type scale** — 13 px body, 12 px secondary, 11 px captions, 15 px section
  titles, 22 px page title.  Nothing smaller than 11 px.
* **Controls** — one height (30 px) for buttons, inputs and combo boxes; compact
  controls are 26 px.  Corner radius 6 px everywhere.
* **Colour** — neutral surfaces, one accent colour for focus/selection/primary
  actions, and status colours (ok / warn / danger) only for status.  No
  gradients.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QSlider,
    QTabBar,
    QToolTip,
)

DARK = {
    "BG": "#14161a",
    "PANEL": "#1b1e23",
    "PANEL_ALT": "#23272e",
    "BORDER": "#30353e",
    "TEXT": "#e6e8eb",
    "MUTED": "#98a0ab",
    "ACCENT": "#4c8dff",
    "ACCENT_2": "#9a7bff",
    "OK": "#3fb27f",
    "WARN": "#e0a93b",
    "DANGER": "#ef5b5b",
    "PLAYHEAD": "#ffffff",
    "GRID": "#2a2f37",
    "LANE_BG": "#1d2127",
    "METRIC_TOP": "#1f2328",
    "METRIC_BOTTOM": "#1f2328",
    "HEADER_TOP": "#23272e",
    "HEADER_BOTTOM": "#23272e",
    "BTN_TOP": "#262a31",
    "BTN_BOTTOM": "#262a31",
    "BTN_BORDER": "#363c46",
    "BTN_HOVER_TOP": "#2d323a",
    "BTN_HOVER_BOTTOM": "#2d323a",
    "BTN_PRESSED": "#20242a",
    "PRIMARY_TOP": "#3d7bf0",
    "PRIMARY_BOTTOM": "#3d7bf0",
    "PRIMARY_BORDER": "#3d7bf0",
    "PRIMARY_HOVER_TOP": "#5089f3",
    "PRIMARY_HOVER_BOTTOM": "#5089f3",
    "PRIMARY_HOVER_BORDER": "#5089f3",
    "PRIMARY_TEXT": "#ffffff",
    "DANGER_BG": "#3a2124",
    "DANGER_BORDER": "#7a3439",
    "DANGER_TEXT": "#ffd9d9",
    "DANGER_HOVER_BG": "#4a272b",
    "DANGER_HOVER_BORDER": "#a3474e",
    "TOOLBAR_BG": "#1b1e23",
    "TOOLBAR_BORDER": "#30353e",
    "TOOLBAR_HOVER": "#262a31",
    "CHECKED_BG": "#1f2f4d",
    "CHECKED_BORDER": "#4c8dff",
    "CHECKED_TEXT": "#d6e4ff",
    "SWITCH_TEXT": "#d6e4ff",
    "SELECTION": "#2a4370",
    "SELECTION_TEXT": "#ffffff",
    "CODE_BG": "#111317",
    "CODE_SELECTION": "#284068",
    "CODE_PATH_TEXT": "#c9dbff",
    "SCROLL_HANDLE": "#3a404a",
    "SCROLL_HANDLE_HOVER": "#4a515c",
    "HIGHLIGHT_TEXT": "#ffffff",
    "TAB_HOVER": "#23272e",
    "TOOLTIP_BG": "#23272e",
    "TOOLTIP_TEXT": "#e6e8eb",
    "MENU_BG": "#1f2228",
}

LIGHT = {
    "BG": "#f3f4f6",
    "PANEL": "#ffffff",
    "PANEL_ALT": "#f1f3f6",
    "BORDER": "#d5d9e0",
    "TEXT": "#1c2026",
    "MUTED": "#5d6673",
    "ACCENT": "#2563eb",
    "ACCENT_2": "#7c3aed",
    "OK": "#16804b",
    "WARN": "#a8650a",
    "DANGER": "#c62f2f",
    "PLAYHEAD": "#1c2026",
    "GRID": "#e1e5ea",
    "LANE_BG": "#eef1f5",
    "METRIC_TOP": "#ffffff",
    "METRIC_BOTTOM": "#ffffff",
    "HEADER_TOP": "#f1f3f6",
    "HEADER_BOTTOM": "#f1f3f6",
    "BTN_TOP": "#ffffff",
    "BTN_BOTTOM": "#ffffff",
    "BTN_BORDER": "#cdd2da",
    "BTN_HOVER_TOP": "#f4f7fb",
    "BTN_HOVER_BOTTOM": "#f4f7fb",
    "BTN_PRESSED": "#e8ecf2",
    "PRIMARY_TOP": "#2563eb",
    "PRIMARY_BOTTOM": "#2563eb",
    "PRIMARY_BORDER": "#2563eb",
    "PRIMARY_HOVER_TOP": "#1d55d4",
    "PRIMARY_HOVER_BOTTOM": "#1d55d4",
    "PRIMARY_HOVER_BORDER": "#1d55d4",
    "PRIMARY_TEXT": "#ffffff",
    "DANGER_BG": "#fdecec",
    "DANGER_BORDER": "#e7a9a9",
    "DANGER_TEXT": "#7a1c1c",
    "DANGER_HOVER_BG": "#fadcdc",
    "DANGER_HOVER_BORDER": "#d27c7c",
    "TOOLBAR_BG": "#ffffff",
    "TOOLBAR_BORDER": "#d5d9e0",
    "TOOLBAR_HOVER": "#f1f4f9",
    "CHECKED_BG": "#e3ecfd",
    "CHECKED_BORDER": "#2563eb",
    "CHECKED_TEXT": "#123a8a",
    "SWITCH_TEXT": "#123a8a",
    "SELECTION": "#d3e2fd",
    "SELECTION_TEXT": "#0d2a66",
    "CODE_BG": "#f7f8fa",
    "CODE_SELECTION": "#c7dafc",
    "CODE_PATH_TEXT": "#123a8a",
    "SCROLL_HANDLE": "#c3c9d2",
    "SCROLL_HANDLE_HOVER": "#a9b1bd",
    "HIGHLIGHT_TEXT": "#ffffff",
    "TAB_HOVER": "#eceff4",
    "TOOLTIP_BG": "#1c2026",
    "TOOLTIP_TEXT": "#ffffff",
    "MENU_BG": "#ffffff",
}

PALETTES = {"dark": DARK, "light": LIGHT}
MODE = "dark"

STYLE_TEMPLATE = """
QWidget {
    background: @BG@;
    color: @TEXT@;
    font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog { background: @BG@; }
QWidget#notificationCenter { background: transparent; }
QWidget#newsPanel { background: @PANEL@; }
QLabel, QCheckBox, QRadioButton, QGroupBox { background: transparent; }

/* -- menus & main toolbar ------------------------------------------------ */
QMenuBar { background: @PANEL@; border-bottom: 1px solid @BORDER@; padding: 2px 4px; }
QMenuBar::item { background: transparent; padding: 5px 10px; border-radius: 4px; }
QMenuBar::item:selected { background: @PANEL_ALT@; }
QMenu {
    background: @MENU_BG@; border: 1px solid @BORDER@; border-radius: 6px;
    padding: 4px;
}
QMenu::item { padding: 6px 24px 6px 12px; border-radius: 4px; }
QMenu::item:selected { background: @SELECTION@; color: @SELECTION_TEXT@; }
QMenu::item:disabled { color: @MUTED@; }
QMenu::separator { height: 1px; background: @BORDER@; margin: 4px 6px; }
QMenu::indicator { width: 14px; height: 14px; left: 4px; }

QToolBar#mainToolbar {
    background: @PANEL@;
    border: none;
    border-bottom: 1px solid @BORDER@;
    padding: 6px 10px;
    spacing: 6px;
}
QToolBar#mainToolbar::separator {
    background: @BORDER@; width: 1px; margin: 4px 8px;
}
QToolBar#mainToolbar QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 5px 11px;
    min-height: 18px;
    font-size: 13px;
    font-weight: 600;
    color: @TEXT@;
}
QToolBar#mainToolbar QToolButton:hover { background: @PANEL_ALT@; border-color: @BORDER@; }
QToolBar#mainToolbar QToolButton:checked {
    background: @CHECKED_BG@; border-color: @CHECKED_BORDER@; color: @CHECKED_TEXT@;
}
QToolBar#mainToolbar QToolButton#primaryAction {
    background: @PRIMARY_TOP@; border-color: @PRIMARY_BORDER@; color: @PRIMARY_TEXT@;
}
QToolBar#mainToolbar QToolButton#primaryAction:hover {
    background: @PRIMARY_HOVER_TOP@; border-color: @PRIMARY_HOVER_BORDER@;
}
QToolBar#mainToolbar QToolButton:disabled { color: @MUTED@; }
QToolBar#mainToolbar QToolButton#primaryAction:disabled {
    background: @PANEL_ALT@; border-color: @BORDER@; color: @MUTED@;
}
QToolBar#mainToolbar QLabel#toolbarGroup {
    color: @MUTED@; font-size: 11px; font-weight: 600; padding: 0 2px 0 6px;
}
QToolButton#syncChip {
    background: @PANEL_ALT@;
    border: 1px solid @BORDER@;
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 600;
}
QToolButton#syncChip:hover { border-color: @ACCENT@; }

/* -- docks & frames -------------------------------------------------------- */
QDockWidget { color: @TEXT@; font-weight: 600; font-size: 12px; }
QDockWidget::title {
    background: @PANEL@;
    border-bottom: 1px solid @BORDER@;
    padding: 7px 10px;
    text-align: left;
}
QDockWidget::close-button, QDockWidget::float-button {
    background: transparent; border: none; border-radius: 4px; padding: 2px;
}
QDockWidget::close-button:hover, QDockWidget::float-button:hover {
    background: @PANEL_ALT@;
}
QMainWindow::separator { background: @BORDER@; width: 1px; height: 1px; }
QMainWindow::separator:hover { background: @ACCENT@; width: 3px; height: 3px; }
QFrame#panel { background: @PANEL@; border: none; }
QFrame#timelinePanel, QFrame#framePanel {
    background: @PANEL@;
    border: 1px solid @BORDER@;
    border-radius: 8px;
}
QLabel#toolbarTitle {
    color: @MUTED@; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;
}
QLabel#frameProgress {
    color: @TEXT@;
    background: @PANEL_ALT@;
    border: 1px solid @BORDER@;
    border-radius: 6px;
    padding: 3px 8px;
    font-size: 12px;
    font-weight: 600;
}
QFrame#boxCard { background: @PANEL@; border: 1px solid @BORDER@; border-radius: 8px; }
QFrame#metricTile { background: @METRIC_TOP@; border: 1px solid @BORDER@; border-radius: 8px; }
QLabel#metricTitle { color: @MUTED@; font-size: 11px; font-weight: 600; letter-spacing: 0.5px; }
QLabel#metricValue { color: @TEXT@; font-size: 22px; font-weight: 700; }
QLabel#metricUnit { color: @MUTED@; font-size: 12px; font-weight: 600; }
QLabel#metricDetail { color: @MUTED@; font-size: 12px; }
QFrame#boxHeader {
    background: @HEADER_TOP@;
    border: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}
QFrame#boxBody { background: transparent; border: none; }
QFrame#boxHeader QLabel { background: transparent; }
QFrame#boxRule { color: @BORDER@; background: @BORDER@; max-height: 1px; }
QLabel#boxTitle { font-size: 13px; font-weight: 600; color: @TEXT@; }
QLabel#title { font-size: 22px; font-weight: 700; }
QLabel#subtitle, QLabel#muted { color: @MUTED@; }
QLabel#fieldLabel { color: @MUTED@; font-size: 12px; }
QLabel#sectionTitle { font-size: 15px; font-weight: 600; color: @TEXT@; padding: 2px 0 6px 0; }
QLabel#groupLabel {
    color: @MUTED@; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;
    padding-top: 6px;
}

/* -- buttons --------------------------------------------------------------- */
QPushButton {
    background: @BTN_TOP@;
    border: 1px solid @BTN_BORDER@;
    border-radius: 6px;
    padding: 5px 12px;
    min-height: 18px;
    font-size: 13px;
    font-weight: 500;
    color: @TEXT@;
}
QPushButton:hover { border-color: @ACCENT@; background: @BTN_HOVER_TOP@; }
QPushButton:pressed { background: @BTN_PRESSED@; }
QPushButton:focus { border-color: @ACCENT@; }
QPushButton:checked {
    background: @CHECKED_BG@; border-color: @CHECKED_BORDER@; color: @CHECKED_TEXT@;
}
QPushButton:disabled { color: @MUTED@; border-color: @BORDER@; background: @PANEL@; }
QPushButton#primary {
    background: @PRIMARY_TOP@;
    border: 1px solid @PRIMARY_BORDER@;
    color: @PRIMARY_TEXT@;
    font-weight: 600;
}
QPushButton#primary:hover {
    background: @PRIMARY_HOVER_TOP@; border-color: @PRIMARY_HOVER_BORDER@;
}
QPushButton#primary:disabled { background: @PANEL_ALT@; color: @MUTED@; border-color: @BORDER@; }
QPushButton#danger {
    background: @DANGER_BG@; border: 1px solid @DANGER_BORDER@; color: @DANGER_TEXT@;
    font-weight: 600;
}
QPushButton#danger:hover { background: @DANGER_HOVER_BG@; border-color: @DANGER_HOVER_BORDER@; }
QPushButton#ghost {
    background: transparent; border: 1px solid transparent; color: @MUTED@;
}
QPushButton#ghost:hover { color: @TEXT@; border-color: @BORDER@; background: @PANEL_ALT@; }
QPushButton#toolbar {
    background: @TOOLBAR_BG@;
    border: 1px solid @TOOLBAR_BORDER@;
    padding: 4px 12px;
    min-height: 18px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#toolbar:hover { border-color: @ACCENT@; background: @TOOLBAR_HOVER@; }
QPushButton#toolbar:checked {
    background: @CHECKED_BG@; border-color: @CHECKED_BORDER@; color: @CHECKED_TEXT@;
}
QPushButton#mini {
    padding: 3px 9px;
    min-height: 16px;
    min-width: 20px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#mini:checked { background: @CHECKED_BG@; border-color: @CHECKED_BORDER@; }
QPushButton#boxSwitch {
    min-height: 14px; padding: 2px 8px; font-size: 11px; font-weight: 600;
    border-radius: 10px;
}
QPushButton#switchChip {
    min-height: 16px;
    padding: 3px 11px;
    font-size: 12px;
    font-weight: 600;
    border-radius: 12px;
    color: @MUTED@;
    background: @PANEL_ALT@;
    border: 1px solid @BORDER@;
}
QPushButton#switchChip:checked {
    color: @SWITCH_TEXT@; background: @CHECKED_BG@; border-color: @CHECKED_BORDER@;
}
QPushButton#switchChip:hover { border-color: @ACCENT@; }
QToolButton {
    background: @PANEL_ALT@;
    border: 1px solid @BORDER@;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 500;
    color: @TEXT@;
}
QToolButton:hover { border-color: @ACCENT@; background: @TOOLBAR_HOVER@; }
QToolButton:checked { background: @CHECKED_BG@; border-color: @CHECKED_BORDER@; color: @CHECKED_TEXT@; }
QToolButton::menu-indicator { image: none; width: 0px; }

/* -- inputs ------------------------------------------------------------------ */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: @PANEL@;
    border: 1px solid @BTN_BORDER@;
    border-radius: 6px;
    padding: 5px 8px;
    min-height: 18px;
    selection-background-color: @ACCENT@;
    selection-color: #ffffff;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QComboBox:focus { border-color: @ACCENT@; }
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    color: @MUTED@; background: @PANEL_ALT@;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: @MENU_BG@; border: 1px solid @BORDER@; selection-background-color: @SELECTION@;
    selection-color: @SELECTION_TEXT@; padding: 2px;
}
QPushButton#toolbar, QComboBox#toolbar { font-size: 12px; }
QComboBox#toolbar { padding: 3px 8px; }

/* -- item views -------------------------------------------------------------- */
QTreeWidget, QTreeView, QListWidget, QListView, QTableWidget, QTableView, QTextBrowser {
    background: @PANEL@;
    border: 1px solid @BORDER@;
    border-radius: 6px;
    alternate-background-color: @PANEL_ALT@;
    selection-background-color: @SELECTION@;
    selection-color: @SELECTION_TEXT@;
    gridline-color: @BORDER@;
}
QTreeWidget::item, QListWidget::item, QTableWidget::item { padding: 4px 6px; }
QTreeWidget::item:selected, QListWidget::item:selected, QTableWidget::item:selected {
    background: @SELECTION@; color: @SELECTION_TEXT@;
}
QHeaderView::section {
    background: @PANEL_ALT@;
    border: none;
    border-right: 1px solid @BORDER@;
    border-bottom: 1px solid @BORDER@;
    padding: 6px 8px;
    font-size: 12px;
    font-weight: 600;
    color: @MUTED@;
}
QGroupBox {
    border: 1px solid @BORDER@;
    border-radius: 8px;
    margin-top: 16px;
    padding: 12px 10px 8px 10px;
    background: @PANEL@;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    color: @TEXT@;
    font-weight: 600;
}
QCheckBox, QRadioButton { spacing: 8px; padding: 2px 0; }
QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; }

/* -- tabs ------------------------------------------------------------------- */
QTabWidget::pane { border: 1px solid @BORDER@; border-radius: 6px; top: -1px; background: @PANEL@; }
QTabBar { qproperty-drawBase: 0; }
QTabBar::tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 14px;
    margin-right: 2px;
    color: @MUTED@;
    font-weight: 600;
}
QTabBar::tab:hover { color: @TEXT@; background: @TAB_HOVER@; }
QTabBar::tab:selected { color: @TEXT@; border-bottom: 2px solid @ACCENT@; }

QSlider::groove:horizontal { height: 4px; background: @BORDER@; border-radius: 2px; }
QSlider::handle:horizontal {
    background: @ACCENT@; width: 14px; margin: -5px 0; border-radius: 7px;
}
QSplitter::handle { background: @BORDER@; }
QSplitter::handle:horizontal { width: 1px; }
QSplitter::handle:vertical { height: 1px; }
QSplitter::handle:hover { background: @ACCENT@; }
QTextBrowser#guideBrowser { padding: 12px; }
QScrollArea { border: none; background: transparent; }
QFrame#drop {
    border: 1px dashed @BTN_BORDER@;
    border-radius: 10px;
    background: @PANEL@;
}
QLabel#codePath {
    background: @PANEL_ALT@;
    border: 1px solid @BORDER@;
    border-left: 3px solid @ACCENT@;
    border-radius: 6px;
    padding: 8px 11px;
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 12px;
    color: @CODE_PATH_TEXT@;
}
QPlainTextEdit#codeEditor {
    background: @CODE_BG@;
    border: 1px solid @BORDER@;
    border-radius: 6px;
    selection-background-color: @CODE_SELECTION@;
    padding: 9px;
}
QProgressBar {
    background: @PANEL_ALT@; border: 1px solid @BORDER@; border-radius: 6px;
    text-align: center; min-height: 14px; font-size: 11px;
}
QProgressBar::chunk { background: @ACCENT@; border-radius: 5px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: @SCROLL_HANDLE@; border-radius: 5px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: @SCROLL_HANDLE_HOVER@; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: @SCROLL_HANDLE@; border-radius: 5px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: @SCROLL_HANDLE_HOVER@; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QStatusBar { background: @PANEL@; color: @MUTED@; border-top: 1px solid @BORDER@; font-size: 12px; }
QStatusBar QLabel { color: @MUTED@; padding: 0 8px; font-size: 12px; }
QStatusBar::item { border: none; }
QStatusBar QLabel#credit {
    color: @MUTED@; font-size: 11px; padding: 0 10px; border-left: 1px solid @BORDER@;
}
QToolTip {
    background: @TOOLTIP_BG@; color: @TOOLTIP_TEXT@; border: 1px solid @BORDER@;
    padding: 5px 8px; border-radius: 4px; font-size: 12px;
}
"""


def build_stylesheet(colours: dict) -> str:
    qss = STYLE_TEMPLATE
    for key, value in colours.items():
        qss = qss.replace(f"@{key}@", value)
    return qss


def _set_globals(colours: dict) -> None:
    for key, value in colours.items():
        globals()[key] = value


_set_globals(DARK)
STYLESHEET = build_stylesheet(DARK)


class NoToolTips(QObject):
    """Keep hover help on interactive controls only.

    Headings, labels and panels never pop up explanatory text, but buttons,
    inputs and tabs still explain what they do, as a professional desktop app
    is expected to.
    """

    _ALLOWED = (QAbstractButton, QComboBox, QAbstractSpinBox, QLineEdit, QSlider, QTabBar)

    def eventFilter(self, obj, event):  # noqa: N802 - Qt signature
        if event.type() == QEvent.Type.ToolTip:
            if isinstance(obj, self._ALLOWED):
                return False
            QToolTip.hideText()
            return True
        return False


#: The top-level window that carries the stylesheet (see :func:`apply`).
_TARGET = None


def set_target(window) -> None:
    """Style ``window`` (and everything under it) instead of the whole app.

    An application-wide stylesheet change re-polishes every widget at once,
    hidden panels included: about 3 s with ~1,250 widgets.  A stylesheet on the
    main window is applied to visible widgets first and to hidden ones when
    they are shown, so a theme switch takes a fraction of a second.  Dialogs,
    menus and popups are children of the window and inherit it; tooltips take
    their colours from the palette.
    """
    global _TARGET
    _TARGET = window
    app = QApplication.instance()
    if window is not None:
        window.setStyleSheet(STYLESHEET)
        if app is not None and app.styleSheet():
            app.setStyleSheet("")


def apply(app: QApplication, mode: str | None = None) -> str:
    """Apply the dark or light palette, persist it, and return the mode used."""
    global MODE, STYLESHEET
    if mode is None:
        from PySide6.QtCore import QSettings

        mode = QSettings("pack-parser", "pack-parser").value("theme", "dark")
    mode = str(mode or "dark").strip().lower()
    if mode not in PALETTES:
        mode = "dark"
    colours = PALETTES[mode]
    MODE = mode
    _set_globals(colours)
    STYLESHEET = build_stylesheet(colours)

    if getattr(app, "_pp_style", None) != "Fusion":
        app.setStyle("Fusion")  # once: re-setting the style re-polishes everything
        app._pp_style = "Fusion"  # type: ignore[attr-defined]
    if not getattr(app, "_no_tooltips", None):
        app._no_tooltips = NoToolTips(app)  # type: ignore[attr-defined]
        app.installEventFilter(app._no_tooltips)  # type: ignore[attr-defined]
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(colours["BG"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(colours["TEXT"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(colours["PANEL"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(colours["PANEL_ALT"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(colours["TEXT"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(colours["PANEL_ALT"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(colours["TEXT"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(colours["ACCENT"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(colours["HIGHLIGHT_TEXT"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(colours["TOOLTIP_BG"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(colours["TOOLTIP_TEXT"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(colours["MUTED"]))
    app.setPalette(palette)
    QToolTip.setPalette(palette)
    target = _TARGET
    if target is not None:
        try:
            target.setStyleSheet(STYLESHEET)
        except RuntimeError:  # the window was deleted
            app.setStyleSheet(STYLESHEET)
    else:
        app.setStyleSheet(STYLESHEET)
    return mode
