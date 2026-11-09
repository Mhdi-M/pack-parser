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
from .widgets import ElidingLabel, OverflowBar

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
    pageChanged = Signal(str)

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
        self.pageChanged.emit(self.page())


class SplitView(QWidget):
    objectSelected = Signal(int)
    egoSourceChanged = Signal(str)
    speedHudMoved = Signal(float, float)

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
        self._last_scene: dict | None = None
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
            widgets["camera"].speedHudMoved.connect(self.speedHudMoved)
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
        self.hint = ElidingLabel(
            "Any two panels in any arrangement — place either pane left, right, "
            "above or below the other. Each pane keeps its own zoom."
        )
        self.hint.setObjectName("muted")
        self.orientation_combo = QComboBox()
        self.orientation_combo.setAccessibleName("Split orientation")
        self.orientation_combo.addItem("Side by side", "horizontal")
        self.orientation_combo.addItem("Stacked", "vertical")
        self.orientation_combo.setToolTip(
            "Choose whether the two panes share the width (side by side) or "
            "the height (stacked). Use Swap to put either pane first."
        )
        self.orientation_combo.currentIndexChanged.connect(
            self._orientation_changed
        )
        self.swap_button = QPushButton("Swap panes")
        self.swap_button.setObjectName("toolbar")
        self.swap_button.setToolTip(
            "Exchange the two selected panels; together with the orientation "
            "this places either panel on any side of the other."
        )
        self.swap_button.clicked.connect(self.swap)
        self.controls = OverflowBar(spacing=8)
        self.controls.addWidget(self.orientation_combo, priority=30)
        self.controls.addWidget(self.swap_button, priority=30)
        head = QHBoxLayout()
        head.setContentsMargins(8, 6, 8, 0)
        head.setSpacing(10)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        text.addWidget(title)
        text.addWidget(self.hint)
        head.addLayout(text, 1)
        head.addWidget(self.controls, 0, Qt.AlignmentFlag.AlignTop)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addLayout(head)
        lay.addWidget(self.splitter, 1)
        self.panes = panes
        left.pageChanged.connect(lambda _page: self._refresh_pane(0))
        right.pageChanged.connect(lambda _page: self._refresh_pane(1))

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
        self._last_scene = {
            "image": image,
            "boxes": boxes,
            "lanes": lanes,
            "ego": ego,
            "homography": homography,
            "source_size": source_size,
            "t": t,
            "active": active,
            "margins": margins,
            "index": index,
            "trails": trails or {},
            "ages": ages or {},
            "plot_time": plot_time,
            "hidden": set(hidden or ()),
            "selected": selected,
            "projection": projection,
        }
        for pane_index in range(len(self.panes)):
            self._refresh_pane(pane_index)

    def _refresh_pane(self, pane_index: int) -> None:
        """Refresh only the page the user can actually see in this pane.

        Updating all seven hidden widgets in both panes on every frame was the
        reason split view dropped frames: two hidden CAN tables and two plot
        canvases were rebuilt even though only camera + plots were visible.
        """
        scene = self._last_scene
        if scene is None or not (0 <= pane_index < len(self.panes)):
            return
        page = self.panes[pane_index].page()
        widgets = self._pages[pane_index]
        if page == "camera":
            camera = widgets["camera"]
            if scene["image"]:
                camera.set_jpeg(scene["image"])
            else:
                camera.clear()
            camera.set_boxes(scene["boxes"])
            camera.set_lanes(
                scene["lanes"], scene["homography"], scene["source_size"],
                scene["projection"],
            )
            camera.set_ego(scene["ego"])
            camera.set_hidden(scene["hidden"])
            camera.set_selected(scene["selected"])
        elif page == "objects":
            table = widgets["objects"]
            table.set_objects(scene["boxes"], scene["ages"])
            table.set_hidden(scene["hidden"])
            table.select_object(scene["selected"])
        elif page in ("bev", "3d"):
            view = widgets[page]
            view.set_scene(
                scene["boxes"], scene["t"], lanes=scene["lanes"],
                ego=scene["ego"], margins=scene["margins"],
                active=scene["active"],
            )
            view.set_trails(scene["trails"])
            view.set_hidden(scene["hidden"])
            view.set_selected(scene["selected"])
        elif page == "can":
            widgets["can"].set_frame(scene["index"])
        elif page == "odometry":
            widgets["odometry"].set_frame(scene["index"])
        elif page == "plots":
            widgets["plots"].set_time(scene["plot_time"])

    def needs_image(self) -> bool:
        return any(pane.page() == "camera" for pane in getattr(self, "panes", []))

    def needs_object_data(self) -> bool:
        return any(
            pane.page() in ("objects", "bev", "3d")
            for pane in getattr(self, "panes", [])
        )

    def set_speed_hud(self, nx: float, ny: float) -> None:
        """Move the live speed badge in both split camera panes."""
        for widgets in self._pages:
            widgets["camera"].set_speed_hud(nx, ny)

    def clear(self) -> None:
        self._last_scene = None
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

    def set_orientation(self, orientation) -> None:
        """Arrange the panes left/right (horizontal) or top/bottom (vertical)."""
        if isinstance(orientation, str):
            orientation = (
                Qt.Orientation.Vertical
                if orientation.lower() in ("vertical", "stacked", "top", "bottom")
                else Qt.Orientation.Horizontal
            )
        self.splitter.setOrientation(orientation)
        data = (
            "vertical"
            if orientation == Qt.Orientation.Vertical
            else "horizontal"
        )
        index = self.orientation_combo.findData(data)
        if index >= 0 and self.orientation_combo.currentIndex() != index:
            self.orientation_combo.blockSignals(True)
            self.orientation_combo.setCurrentIndex(index)
            self.orientation_combo.blockSignals(False)

    def orientation(self) -> Qt.Orientation:
        return self.splitter.orientation()

    def _orientation_changed(self, _index: int) -> None:
        data = self.orientation_combo.currentData()
        self.set_orientation(str(data or "horizontal"))

    def move_pane(self, pane_index: int, position: str) -> None:
        """Place a pane at left/right/top/bottom of the other one."""
        if pane_index not in (0, 1):
            return
        position = str(position or "").lower()
        vertical = position in ("top", "bottom", "above", "below")
        self.set_orientation(
            Qt.Orientation.Vertical if vertical else Qt.Orientation.Horizontal
        )
        first = position in ("left", "top", "above")
        if (pane_index == 0 and not first) or (pane_index == 1 and first):
            self.swap()
