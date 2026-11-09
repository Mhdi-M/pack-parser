"""Two independent viewer panes shown side by side.

The app already has camera, BEV, 3D, objects, CAN, plots and odometry pages.
This page lets any two of them be compared without switching tabs, which is the
fastest way to answer "what did the camera see when the CAN speed dropped?".
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .bev import BevWidget, ObjectTable, Scene3D
from .can_panel import CanPanel
from .odometry_panel import OdometryPanel
from .plots_panel import PlotsPanel

PAGES = (
    ("camera", "Camera"),
    ("bev", "BEV"),
    ("3d", "3D"),
    ("objects", "Objects"),
    ("can", "CAN"),
    ("plots", "Plots"),
    ("odometry", "Odometry"),
)


class SplitPane(QFrame):
    def __init__(self, widgets: dict[str, QWidget], page: str, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.widgets = widgets
        self.stack = QStackedWidget()
        self.combo = QComboBox()
        for key, title in PAGES:
            self.combo.addItem(title, key)
            self.stack.addWidget(widgets[key])
        self.combo.currentIndexChanged.connect(self._changed)
        head = QHBoxLayout()
        head.setContentsMargins(9, 7, 9, 3)
        head.setSpacing(8)
        label = QLabel("Pane")
        label.setObjectName("muted")
        head.addWidget(label)
        head.addWidget(self.combo, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(head)
        lay.addWidget(self.stack, 1)
        self.set_page(page)

    def set_page(self, page: str) -> None:
        index = self.combo.findData(page)
        if index < 0:
            index = 0
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(index)
        self.combo.blockSignals(False)
        self.stack.setCurrentIndex(index)

    def page(self) -> str:
        return str(self.combo.currentData())

    def _changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)


class SplitView(QWidget):
    objectSelected = Signal(int)
    egoSourceChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Imported here to avoid a viewer/split-view circular import at module
        # load time (ImageCanvas lives in viewer.py).
        from .viewer import ImageCanvas

        self.pack = None
        self.mf4 = None
        self.offset = 0.0
        self.ego_source = "pack"
        self._pages = []
        panes = []
        for _ in range(2):
            widgets = {
                "camera": ImageCanvas(),
                "bev": BevWidget(),
                "3d": Scene3D(),
                "objects": ObjectTable(),
                "can": CanPanel(),
                "plots": PlotsPanel(),
                "odometry": OdometryPanel(),
            }
            widgets["camera"].objectClicked.connect(self.objectSelected)
            widgets["bev"].objectClicked.connect(self.objectSelected)
            widgets["3d"].objectClicked.connect(self.objectSelected)
            widgets["objects"].objectActivated.connect(self.objectSelected)
            widgets["odometry"].sourceChanged.connect(self._pane_source_changed)
            self._pages.append(widgets)

        left = SplitPane(self._pages[0], "camera")
        right = SplitPane(self._pages[1], "plots")
        panes.extend([left, right])

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setSizes([560, 560])

        title = QLabel("Split view")
        title.setObjectName("sectionTitle")
        hint = QLabel(
            "Any two panels side by side — camera + plots, camera + CAN, "
            "BEV + 3D, or any other pair. Each pane keeps its own zoom."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        swap = QPushButton("Swap panes")
        swap.setToolTip("Exchange the two selected panels")
        swap.clicked.connect(self.swap)
        head = QHBoxLayout()
        head.setContentsMargins(8, 6, 8, 0)
        head.setSpacing(10)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        text.addWidget(title)
        text.addWidget(hint)
        head.addLayout(text, 1)
        head.addWidget(swap, 0, Qt.AlignmentFlag.AlignTop)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addLayout(head)
        lay.addWidget(self.splitter, 1)
        self.panes = panes

    # -- data ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack = pack
        for widgets in self._pages:
            widgets["can"].set_pack(pack)
            widgets["plots"].set_pack(pack)
            widgets["odometry"].set_pack(pack)
            widgets["objects"].set_objects([])

    def set_context(self, mf4, offset: float) -> None:
        self.mf4 = mf4
        self.offset = float(offset or 0.0)
        if mf4 is None and self.ego_source == "mf4":
            self.ego_source = "pack"
        for widgets in self._pages:
            widgets["can"].set_context(mf4, self.offset)
            widgets["plots"].set_context(mf4, self.offset)
            widgets["odometry"].set_context(mf4, self.offset)
            widgets["odometry"].set_source(self.ego_source)

    def set_ego_source(self, source: str) -> None:
        source = source if source in ("pack", "mf4") else "pack"
        if source == "mf4" and self.mf4 is None:
            source = "pack"
        self.ego_source = source
        for widgets in self._pages:
            widgets["odometry"].set_source(source)

    def _pane_source_changed(self, source: str) -> None:
        source = source if source in ("pack", "mf4") else "pack"
        self.ego_source = source
        for widgets in self._pages:
            if widgets["odometry"].source != source:
                widgets["odometry"].set_source(source)
        self.egoSourceChanged.emit(source)

    def set_label_mode(self, mode: str) -> None:
        for widgets in self._pages:
            widgets["camera"].set_label_mode(mode)
            widgets["bev"].set_label_mode(mode)
            widgets["3d"].set_label_mode(mode)

    def set_scene(
        self,
        *,
        image: bytes | None,
        boxes: list,
        lanes: list,
        ego: dict,
        homography,
        source_size,
        t: float | None,
        active: dict,
        margins: dict,
        index: int,
        trails: dict | None = None,
        ages: dict | None = None,
        plot_time: float | None = None,
        hidden: set[int] | None = None,
        selected: int | None = None,
        projection: dict | None = None,
    ) -> None:
        hidden = set(hidden or ())
        for widgets in self._pages:
            camera = widgets["camera"]
            if image:
                camera.set_jpeg(image)
            else:
                camera.clear()
            camera.set_boxes(boxes)
            camera.set_lanes(lanes, homography, source_size, projection)
            camera.set_ego(ego)
            camera.set_hidden(hidden)
            camera.set_selected(selected)

            widgets["objects"].set_objects(boxes, ages or {})
            widgets["objects"].set_hidden(hidden)
            widgets["objects"].select_object(selected)

            for key in ("bev", "3d"):
                view = widgets[key]
                view.set_scene(boxes, t, lanes=lanes, ego=ego,
                               margins=margins, active=active)
                view.set_trails(trails or {})
                view.set_hidden(hidden)
                view.set_selected(selected)

            widgets["can"].set_frame(index)
            widgets["odometry"].set_frame(index)
            widgets["plots"].set_time(plot_time)

    def clear(self) -> None:
        for widgets in self._pages:
            widgets["camera"].clear()
            widgets["bev"].clear()
            widgets["3d"].clear()
            widgets["objects"].set_objects([])
            widgets["odometry"].clear()
            widgets["plots"].set_time(None)

    def set_hidden(self, hidden: set[int]) -> None:
        for widgets in self._pages:
            for key in ("camera", "bev", "3d", "objects"):
                widgets[key].set_hidden(hidden)
            widgets["camera"].update()

    def set_selected(self, selected: int | None) -> None:
        for widgets in self._pages:
            widgets["camera"].set_selected(selected)
            widgets["bev"].set_selected(selected)
            widgets["3d"].set_selected(selected)
            widgets["objects"].select_object(selected)

    def swap(self) -> None:
        left, right = self.panes
        a, b = left.page(), right.page()
        left.set_page(b)
        right.set_page(a)

    def set_pages(self, left: str, right: str) -> None:
        self.panes[0].set_page(left)
        self.panes[1].set_page(right)
