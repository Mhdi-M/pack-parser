"""Shared dark styling for the desktop app."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

BG = "#11161d"
PANEL = "#1a212b"
PANEL_ALT = "#222b37"
BORDER = "#2e3948"
TEXT = "#eef3f9"
MUTED = "#9aa8b8"
ACCENT = "#4da3ff"
ACCENT_2 = "#8b5cf6"
OK = "#3fb950"
WARN = "#e3b341"
DANGER = "#ff5d52"

STYLESHEET = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif;
    font-size: 14.5px;
}}
QMainWindow, QDialog {{ background: {BG}; }}
QWidget#notificationCenter {{ background: transparent; }}
QWidget#newsPanel {{ background: {PANEL}; }}
QLabel, QCheckBox, QRadioButton, QGroupBox {{ background: transparent; }}
QLabel {{ padding: 1px 0; }}
QDockWidget {{ color: {TEXT}; font-weight: 700; }}
QDockWidget::title {{
    background: {PANEL_ALT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 11px;
    text-align: left;
}}
QDockWidget::close-button, QDockWidget::float-button {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 4px;
}}
QDockWidget::close-button:hover, QDockWidget::float-button:hover {{
    border-color: {ACCENT};
}}
QMainWindow::separator {{ background: {BORDER}; width: 5px; height: 5px; }}
QMainWindow::separator:hover {{ background: {ACCENT}; }}
QFrame#panel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#timelinePanel, QFrame#framePanel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#boxCard {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#metricTile {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #222d3a, stop:1 #18212c);
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
QLabel#metricTitle {{ color: {MUTED}; font-size: 10.5px; font-weight: 800;
    letter-spacing: 1px; }}
QLabel#metricValue {{ color: {TEXT}; font-size: 23px; font-weight: 850; }}
QLabel#metricUnit {{ color: {MUTED}; font-size: 11.5px; font-weight: 650; }}
QLabel#metricDetail {{ color: {MUTED}; font-size: 11.5px; }}
QFrame#boxHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #293443, stop:1 {PANEL_ALT});
    border: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
}}
QFrame#boxBody {{ background: transparent; border: none; }}
QFrame#boxHeader QLabel {{ background: transparent; }}
QFrame#boxRule {{ color: {BORDER}; background: {BORDER}; max-height: 1px; }}
QLabel#boxTitle {{ font-size: 15px; font-weight: 750; color: {TEXT}; }}
QPushButton#boxSwitch {{
    min-height: 22px;
    padding: 3px 11px;
    font-size: 12px;
    font-weight: 650;
    border-radius: 11px;
}}
QPushButton#switchChip {{
    min-height: 18px;
    padding: 4px 11px;
    font-size: 12px;
    font-weight: 600;
    border-radius: 11px;
    color: {MUTED};
    background: {PANEL_ALT};
    border: 1px solid {BORDER};
}}
QPushButton#switchChip:checked {{
    color: #b7f3c9;
    background: #1f4d32;
    border-color: #3fb950;
}}
QPushButton#switchChip:hover {{ border-color: {ACCENT}; }}
QLabel#title {{ font-size: 27px; font-weight: 650; }}
QLabel#subtitle, QLabel#muted {{ color: {MUTED}; }}
QLabel#sectionTitle {{ font-size: 16.5px; font-weight: 700; color: {TEXT};
    padding: 4px 0 7px 0; }}
QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #2d3848, stop:1 #202832);
    border: 1px solid #3b485a;
    border-radius: 8px;
    padding: 8px 16px;
    min-height: 24px;
    font-weight: 650;
    color: {TEXT};
}}
QPushButton:hover {{
    border-color: {ACCENT};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #37465b, stop:1 #26313e);
}}
QPushButton:pressed {{ background: #1d2530; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {MUTED}; border-color: {BORDER}; background: {PANEL}; }}
QPushButton#primary {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #69b5ff, stop:1 #2f84e8);
    border: 1px solid #83c0ff;
    color: #08111d;
    font-weight: 800;
}}
QPushButton#primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #86c5ff, stop:1 #3e91ef);
    border-color: #b7dcff;
}}
QPushButton#danger {{
    background: #6e2a2a;
    border: 1px solid #b34b4b;
    color: #ffe8e8;
    font-weight: 700;
}}
QPushButton#danger:hover {{ background: #863333; border-color: #e06060; }}
QPushButton#ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {MUTED};
    padding: 6px 10px;
}}
QPushButton#ghost:hover {{ color: {TEXT}; border-color: {BORDER}; background: {PANEL_ALT}; }}
QPushButton#toolbar {{
    background: #2c3139;
    border: 1px solid #3f4650;
    padding: 7px 12px;
    font-weight: 650;
}}
QPushButton#toolbar:hover {{ border-color: {ACCENT}; background: #353c46; }}
QToolButton {{
    background: {PANEL_ALT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 11px;
    font-weight: 650;
    color: {TEXT};
}}
QToolButton:hover {{ border-color: {ACCENT}; background: #30353c; }}
QToolButton::menu-indicator {{ image: none; width: 0px; }}
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox {{
    background: {PANEL_ALT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 6px 8px;
    min-height: 20px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border-color: {ACCENT};
}}
QComboBox::drop-down {{ border: none; width: 22px; }}
QTreeWidget, QTreeView, QListWidget, QTableWidget, QTextBrowser {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 7px;
    alternate-background-color: {PANEL_ALT};
    selection-background-color: #2f4f74;
}}
QTreeWidget::item, QListWidget::item, QTableWidget::item {{
    padding: 5px 6px;
}}
QTreeWidget::item:selected, QListWidget::item:selected, QTableWidget::item:selected {{
    background: #2f4f74;
    color: {TEXT};
}}
QHeaderView::section {{
    background: {PANEL_ALT};
    border: none;
    border-right: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER};
    padding: 6px 7px;
    font-weight: 600;
}}
QGroupBox {{
    border: 1px solid {BORDER};
    border-radius: 8px;
    margin-top: 16px;
    padding: 12px 10px 8px 10px;
    background: {PANEL};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 7px;
    color: {TEXT};
    font-weight: 650;
}}
QCheckBox, QRadioButton {{ spacing: 9px; padding: 1px 0; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 17px; height: 17px; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 7px; }}
QTabBar::tab {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-bottom: none;
    padding: 8px 17px;
    margin-right: 2px;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
}}
QTabBar::tab:hover {{ background: {PANEL_ALT}; }}
QTabBar::tab:selected {{ background: {PANEL_ALT}; color: {TEXT};
    border-top: 2px solid {ACCENT}; }}
QSlider::groove:horizontal {{ height: 5px; background: {BORDER}; border-radius: 3px; }}
QSlider::handle:horizontal {{
    background: {ACCENT}; width: 14px; margin: -5px 0; border-radius: 7px;
}}
QSplitter::handle {{ background: #26313e; border: 1px solid {BORDER}; }}
QSplitter::handle:horizontal {{ width: 7px; margin: 2px 1px; }}
QSplitter::handle:vertical {{ height: 7px; margin: 1px 2px; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
QScrollArea {{ border: none; background: transparent; }}
QLabel#codePath {{
    background: {PANEL_ALT};
    border: 1px solid {BORDER};
    border-left: 3px solid {ACCENT};
    border-radius: 7px;
    padding: 8px 11px;
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 12.5px;
    color: #cfe3ff;
}}
QPlainTextEdit#codeEditor {{
    background: #0d131b;
    border: 1px solid {BORDER};
    border-radius: 8px;
    selection-background-color: #24486e;
    padding: 9px;
}}
QScrollBar:vertical {{ background: {BG}; width: 12px; }}
QScrollBar::handle:vertical {{ background: #3d434c; border-radius: 6px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: #4a515c; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QStatusBar {{ color: {MUTED}; padding: 2px 6px; }}
QToolTip {{ background: {PANEL_ALT}; color: {TEXT}; border: 1px solid {BORDER};
    padding: 5px 7px; }}
"""


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(PANEL))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(PANEL_ALT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(PANEL_ALT))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#0b1220"))
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)
