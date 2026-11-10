"""One page for everything MF4: signals, plots, compare, events and sync.

The MF4 tools used to be scattered between the viewer and the workbench.  They
now live in this single dock, opened from the ``Sync with MF4`` toolbar action,
and the Join tab makes the synchronised pack+MF4 table explicit — that merged
view is the data an offline MF4 tool cannot show on its own.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


class Mf4Workspace(QWidget):
    """Signals, plots, compare, events, explain and the joined pack table."""

    loadRequested = Signal()
    autoAlignRequested = Signal()

    def __init__(
        self,
        signals,
        plots,
        compare,
        events,
        explain,
        join,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("panel")
        self.signals = signals
        self.plots = plots
        self.compare = compare
        self.events = events
        self.explain = explain
        self.join = join

        self.lbl_state = QLabel("No MF4 loaded")
        self.lbl_state.setObjectName("muted")
        self.lbl_sync = QLabel("")
        self.lbl_sync.setWordWrap(True)
        self.lbl_sync.setObjectName("muted")
        self.btn_load = QPushButton("Load MF4…")
        self.btn_load.setObjectName("primary")
        self.btn_load.clicked.connect(self.loadRequested)
        self.btn_align = QPushButton("Auto align")
        self.btn_align.clicked.connect(self.autoAlignRequested)
        self.btn_align.setEnabled(False)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        bar.addWidget(self.lbl_state, 0)
        bar.addWidget(self.lbl_sync, 1)
        bar.addWidget(self.btn_align, 0)
        bar.addWidget(self.btn_load, 0)

        self.tabs = QTabWidget()
        self.tabs.addTab(join, "Pack + MF4")
        self.tabs.addTab(signals, "Signals")
        self.tabs.addTab(plots, "Plots")
        self.tabs.addTab(compare, "Compare")
        self.tabs.addTab(events, "Events")
        self.tabs.addTab(explain, "Explain")
        self.tabs.setMovable(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addWidget(self.tabs, 1)

    # -- state --------------------------------------------------------------

    def set_context(self, pack=None, mf4=None, offset: float = 0.0) -> None:
        if mf4 is not None:
            try:
                channels = len(mf4.signal_names())
                duration = mf4.duration()
                self.lbl_state.setText(
                    f"MF4: {mf4.path.name}  ·  {channels:,} channels  ·  {duration:.1f} s"
                )
            except Exception:  # noqa: BLE001 - the bar must never break loading
                self.lbl_state.setText(f"MF4: {getattr(mf4, 'path', 'loaded')}")
            self.btn_align.setEnabled(pack is not None)
        else:
            self.lbl_state.setText("No MF4 loaded — open an .mf4 to enable signals, plots, compare and events")
            self.btn_align.setEnabled(False)
        if mf4 is not None and pack is not None:
            self.lbl_sync.setText(
                f"Pack {pack.path.name}  ·  MF4 time = pack time + {offset:+.3f} s  ·  "
                "frames, signals and events share one timeline"
            )
        elif pack is not None:
            self.lbl_sync.setText(
                f"Pack {pack.path.name}  ·  load an MF4 to join its signals with these frames"
            )
        else:
            self.lbl_sync.setText("Open a pack to synchronise its frames with the measurement")

    def show_page(self, name: str) -> None:
        wanted = {
            "join": 0, "pack+mf4": 0, "signals": 1, "plots": 2,
            "compare": 3, "events": 4, "explain": 5,
        }.get(str(name).strip().lower())
        if wanted is not None:
            self.tabs.setCurrentIndex(wanted)
