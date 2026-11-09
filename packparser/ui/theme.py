"""Shared dark styling for the desktop app."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

BG = "#1b1d21"
PANEL = "#23262b"
PANEL_ALT = "#2a2e34"
BORDER = "#343941"
TEXT = "#e6e8ea"
MUTED = "#9aa2ad"
ACCENT = "#4f9cf9"

STYLESHEET = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif;
    font-size: 13.5px;
}}
QMainWindow, QDialog {{ background: {BG}; }}
QLabel, QCheckBox, QRadioButton, QGroupBox {{ background: transparent; }}
QLabel {{ padding: 1px 0; }}
QFrame#panel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
QFrame#timelinePanel, QFrame#framePanel {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
QFrame#boxCard {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
QFrame#boxHeader {{
    background: {PANEL_ALT};
    border: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}}
QFrame#boxBody {{ background: transparent; border: none; }}
QFrame#boxHeader QLabel {{ background: transparent; }}
QFrame#boxRule {{ color: {BORDER}; background: {BORDER}; max-height: 1px; }}
QLabel#boxTitle {{ font-size: 14px; font-weight: 700; color: {TEXT}; }}
QPushButton#boxSwitch {{
    min-height: 18px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
    border-radius: 10px;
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
QLabel#sectionTitle {{ font-size: 15px; font-weight: 700; color: {TEXT};
    padding: 4px 0 6px 0; }}
QPushButton {{
    background: {PANEL_ALT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 8px 16px;
    min-height: 24px;
    font-weight: 600;
    color: {TEXT};
}}
QPushButton:hover {{ border-color: {ACCENT}; background: #30353c; }}
QPushButton:pressed {{ background: #24282e; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {MUTED}; border-color: {BORDER}; background: {PANEL}; }}
QPushButton#primary {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: #0b1220;
    font-weight: 800;
}}
QPushButton#primary:hover {{ background: #6aacff; border-color: #8bbdff; }}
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
    padding: 3px 4px;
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
QCheckBox {{ spacing: 7px; }}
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
QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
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
