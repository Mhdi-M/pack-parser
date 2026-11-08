"""Bird's-eye view, 3D-ish scene, object table and event indicator buttons."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from . import theme

#: Inferred from the observed geometry (see mf4.CLASS_LABELS).
CLASS_COLORS = {
    0: "#6b7280",
    1: "#4f9cf9",
    2: "#e3b341",
    3: "#6b7280",
    4: "#c084fc",
    5: "#f97362",
}

#: Typical height per class, only used for the 3D picture.
CLASS_HEIGHT = {0: 1.6, 1: 1.5, 2: 1.6, 3: 1.2, 4: 2.9, 5: 1.7}

EVENT_COLORS = {"AEB": "#ff5d52", "FCW": "#e3b341", "LDW": "#4f9cf9"}


def box_uid(box) -> int:
    """Stable UI identity: pack boxes expose ``uid``, MF4 boxes use the track id."""
    return int(getattr(box, "uid", box.object_id))


class EventBar(QWidget):
    """AEB / FCW / LDW indicators: lit when the MF4 says they are active."""

    jumpRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.buttons: dict[str, QPushButton] = {}
        for kind in ("AEB", "FCW", "LDW"):
            btn = QPushButton(kind)
            btn.setCheckable(False)
            btn.setMinimumWidth(64)
            btn.setToolTip(f"Jump to the first {kind} occurrence in the pack")
            btn.clicked.connect(lambda _=False, k=kind: self.jumpRequested.emit(k))
            lay.addWidget(btn)
            self.buttons[kind] = btn
        self.lbl = QLabel("no MF4")
        self.lbl.setObjectName("muted")
        lay.addSpacing(8)
        lay.addWidget(self.lbl)
        lay.addStretch(1)
        self._last_state: dict | None = None
        self.set_state({}, {})

    def set_state(self, active: dict, counts: dict) -> None:
        state = {k: (bool(active.get(k)), counts.get(k, 0)) for k in self.buttons}
        if state == self._last_state:
            return
        self._last_state = state
        for kind, btn in self.buttons.items():
            on, count = state[kind]
            colour = EVENT_COLORS[kind]
            btn.setText(f"{kind} ({count})" if count else kind)
            btn.setStyleSheet(
                f"QPushButton {{ background: {colour}; color: #0b0f14; font-weight: 600; }}"
                if on else
                f"QPushButton {{ border: 1px solid {colour}; color: {colour}; }}"
            )
            btn.setToolTip(
                f"Jump to the first {kind} occurrence in the pack"
                + (" — active at this moment" if on else "")
            )
            btn.setEnabled(count > 0)


class BevWidget(QWidget):
    """Top-down view: ego at the origin, lanes, boxes from the MF4 object list."""

    objectClicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 260)
        self.boxes: list = []
        self.mf4_time: float | None = None
        self.note = "no objects at this frame"
        self.lanes: list = []
        self.ego: dict = {}
        self.margins: dict = {}
        self.active: dict = {}
        self.selected_id: int | None = None
        self.hidden_ids: set[int] = set()
        self.trails: dict[int, list[tuple[float, float]]] = {}
        self._hit: list[tuple[int, QPolygonF]] = []

    def clear(self) -> None:
        self.boxes = []
        self.mf4_time = None
        self.note = "no objects at this frame"
        self.lanes = []
        self.ego = {}
        self.margins = {}
        self.active = {}
        self.trails = {}
        self._hit = []
        self.update()

    def set_trails(self, trails: dict | None) -> None:
        self.trails = dict(trails or {})
        self.update()

    def set_scene(self, boxes: list, mf4_time: float | None, note: str = "",
                  lanes=None, ego=None, margins=None, active=None) -> None:
        self.boxes = boxes
        self.mf4_time = mf4_time
        self.note = note or ("no objects at this time" if not boxes else "")
        self.lanes = lanes or []
        self.ego = ego or {}
        self.margins = margins or {}
        self.active = active or {}
        self.update()

    def set_selected(self, object_id: int | None) -> None:
        self.selected_id = object_id
        self.update()

    def set_hidden(self, ids: set[int]) -> None:
        self.hidden_ids = set(ids)
        self.update()

    # -- helpers -----------------------------------------------------------

    def _ranges(self) -> tuple[float, float, float]:
        x_max = 50.0
        y_abs = 8.0
        for b in self.boxes:
            if b.object_id in self.hidden_ids:
                continue
            x_max = max(x_max, b.dist_x + b.length / 2 + 8)
            y_abs = max(y_abs, abs(b.dist_y - b.width / 2) + 3,
                        abs(b.dist_y + b.width / 2) + 3)
        for lane in self.lanes:
            for x, y in lane["points"]:
                x_max = max(x_max, x + 4)
                y_abs = max(y_abs, abs(y) + 2)
        return -10.0, x_max, y_abs

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.BG))

        margin = 26
        w = max(1, self.width() - 2 * margin)
        h = max(1, self.height() - 2 * margin - 30)
        x_min, x_max, y_abs = self._ranges()
        scale = min(w / (x_max - x_min), h / (2 * y_abs))

        def to_screen(x: float, y: float) -> QPointF:
            px = margin + (x - x_min) * scale + (w - (x_max - x_min) * scale) / 2
            py = margin + 24 + h / 2 - y * scale
            return QPointF(px, py)

        # grid: distance rings every 10 m ahead of the ego
        p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DotLine))
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        p.setFont(font)
        x = 10.0
        while x < x_max:
            a = to_screen(x, -y_abs)
            b = to_screen(x, y_abs)
            p.drawLine(a, b)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(a.x() + 3, margin + 12), f"{x:.0f} m")
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DotLine))
            x += 10.0
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(to_screen(x_min, 0), to_screen(x_max, 0))

        # lane boundaries
        for lane in self.lanes:
            if lane["side"] == "center":
                continue
            pts = [to_screen(px_, py_) for px_, py_ in lane["points"]]
            if len(pts) < 2:
                continue
            colour = QColor("#dfe7f0") if lane["side"] in ("left", "right") else QColor("#7c8b9c")
            p.setPen(QPen(colour, 2.2 if lane["side"] in ("left", "right") else 1.2))
            p.drawPolyline(QPolygonF(pts))

        # motion trails: earlier positions already transformed into this ego frame
        for uid, points in self.trails.items():
            if uid in self.hidden_ids or len(points) < 2:
                continue
            cls = 0
            for box in self.boxes:
                if box_uid(box) == uid:
                    cls = box.cls
                    break
            colour = QColor(CLASS_COLORS.get(cls, "#6b7280"))
            selected = uid == self.selected_id
            colour.setAlpha(230 if selected else 150)
            p.setPen(QPen(QColor("#ffffff") if selected else colour,
                          2.4 if selected else 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF([to_screen(x_, y_) for x_, y_ in points]))

        # ego vehicle
        ego = QPolygonF([
            to_screen(2.2, 0.95), to_screen(2.2, -0.95),
            to_screen(-2.2, -0.95), to_screen(-2.2, 0.95),
        ])
        p.setPen(QPen(QColor(theme.ACCENT), 1.5))
        p.setBrush(QBrush(QColor(79, 156, 249, 60)))
        p.drawPolygon(ego)
        p.setPen(QColor(theme.MUTED))
        p.drawText(to_screen(-2.2, -1.9), "ego")

        # objects
        self._hit = []
        for box in self.boxes:
            uid = box_uid(box)
            if uid in self.hidden_ids:
                continue
            pts = [to_screen(x_, y_) for x_, y_ in box.outline()]
            poly = QPolygonF(pts)
            self._hit.append((uid, poly))
            colour = QColor(CLASS_COLORS.get(box.cls, "#6b7280"))
            selected = uid == self.selected_id
            fill = QColor(colour)
            fill.setAlpha(70 if selected else 45)
            p.setPen(QPen(QColor("#ffffff") if selected else colour, 3.0 if selected else 1.6))
            p.setBrush(QBrush(fill))
            p.drawPolygon(poly)

            anchor = max(pts, key=lambda q: -q.y())
            p.setPen(QColor(theme.TEXT) if selected else QColor("#c9d3de"))
            label = (
                f"{box.label}  {box.length * 100:.0f}x{box.width * 100:.0f} cm"
                f"  {box.distance:.1f} m"
            )
            p.drawText(QPointF(anchor.x() - 10, anchor.y() - 5), label)

        # header / HUD
        p.setPen(QColor(theme.MUTED))
        if self.mf4_time is None:
            p.drawText(margin, 18, self.note)
        else:
            p.drawText(margin, 18, f"t = {self.mf4_time:.2f} s")
            speed = self.ego.get("speed_kph")
            if speed is not None:
                p.drawText(margin, self.height() - 10, f"ego {speed:.0f} km/h")
            left = self.margins.get("left_m")
            right = self.margins.get("right_m")
            if left is not None or right is not None:
                text = f"LD margin  L {left if left is not None else '-'} m  R {right if right is not None else '-'} m"
                p.drawText(margin + 120, self.height() - 10, text)
        p.drawText(
            self.width() - margin - 120, 18,
            f"{len(self.boxes)} object(s)" if self.boxes else self.note,
        )

    # -- interaction -------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        for object_id, poly in reversed(self._hit):
            if poly.containsPoint(pos, Qt.FillRule.WindingFill):
                self.objectClicked.emit(object_id)
                return
        self.objectClicked.emit(-1)


class Scene3D(QWidget):
    """Perspective view: ego, lane boundaries and boxes with size in cm."""

    objectClicked = Signal(int)

    CAM_X = -9.0
    CAM_Z = 5.2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 260)
        self.boxes: list = []
        self.mf4_time: float | None = None
        self.lanes: list = []
        self.ego: dict = {}
        self.margins: dict = {}
        self.active: dict = {}
        self.selected_id: int | None = None
        self.hidden_ids: set[int] = set()
        self.trails: dict[int, list[tuple[float, float]]] = {}
        self._hit: list[tuple[int, QPolygonF]] = []

    def clear(self) -> None:
        self.boxes = []
        self.mf4_time = None
        self.lanes = []
        self.ego = {}
        self.margins = {}
        self.active = {}
        self.trails = {}
        self._hit = []
        self.update()

    def set_trails(self, trails: dict | None) -> None:
        self.trails = dict(trails or {})
        self.update()

    def set_scene(self, boxes: list, mf4_time: float | None, note: str = "",
                  lanes=None, ego=None, margins=None, active=None) -> None:
        self.boxes = boxes
        self.mf4_time = mf4_time
        self.lanes = lanes or []
        self.ego = ego or {}
        self.margins = margins or {}
        self.active = active or {}
        self.update()

    def set_selected(self, object_id: int | None) -> None:
        self.selected_id = object_id
        self.update()

    def set_hidden(self, ids: set[int]) -> None:
        self.hidden_ids = set(ids)
        self.update()

    # -- projection --------------------------------------------------------

    def _projector(self):
        w, h = max(1, self.width()), max(1, self.height())
        f = w * 0.9
        horizon = h * 0.30
        cam_x, cam_z = self.CAM_X, self.CAM_Z

        def project(x: float, y: float, z: float) -> QPointF:
            depth = max(1.0, x - cam_x)
            # Camera sits behind the ego looking toward +x. Ego y is positive to
            # the left, which must land on the left of the screen, hence the minus.
            px = w / 2 - f * y / depth
            py = horizon - f * (z - cam_z) / depth
            return QPointF(px, py)

        return project

    def _box_corners(self, box) -> list[tuple[float, float]]:
        return box.outline()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = theme.BG
        p.fillRect(self.rect(), QColor(grad))
        proj = self._projector()
        h = self.height()

        # horizon
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(0, int(h * 0.30), self.width(), int(h * 0.30))

        # ground grid every 10 m
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        p.setFont(font)
        for dist in range(10, 81, 10):
            a = proj(dist, -7.5, 0)
            b = proj(dist, 7.5, 0)
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DotLine))
            p.drawLine(a, b)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(a.x() + 4, a.y() - 3), f"{dist} m")

        # lane ribbon between the primary ego boundaries, then every lane side
        primary = {
            lane["side"]: lane
            for lane in self.lanes
            if lane["side"] in ("left", "right")
        }
        left, right = primary.get("left"), primary.get("right")
        if left is not None and right is not None:
            left_pts = [proj(x, y, 0.02) for x, y in left["points"]]
            right_pts = [proj(x, y, 0.02) for x, y in right["points"]]
            count = min(len(left_pts), len(right_pts))
            if count >= 2:
                poly = QPolygonF(left_pts[:count] + list(reversed(right_pts[:count])))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(52, 74, 96, 90)))
                p.drawPolygon(poly)
        for lane in self.lanes:
            if lane["side"] == "center":
                continue
            pts = [proj(x, y, 0.02) for x, y in lane["points"]]
            if len(pts) < 2:
                continue
            is_primary = lane["side"] in ("left", "right")
            p.setPen(
                QPen(
                    QColor("#dfe7f0") if is_primary else QColor("#7c8b9c"),
                    2 if is_primary else 1,
                )
            )
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF(pts))

        # motion trails projected on the ground plane
        for uid, points in self.trails.items():
            if uid in self.hidden_ids or len(points) < 2:
                continue
            cls = 0
            for box in self.boxes:
                if box_uid(box) == uid:
                    cls = box.cls
                    break
            colour = QColor(CLASS_COLORS.get(cls, "#6b7280"))
            selected = uid == self.selected_id
            colour.setAlpha(230 if selected else 150)
            p.setPen(QPen(QColor("#ffffff") if selected else colour,
                          2.4 if selected else 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(
                QPolygonF([proj(x_, y_, 0.05) for x_, y_ in points])
            )

        # ego box (4.4 x 1.9 x 1.5 m at the origin)
        self._draw_box(
            p, proj,
            [(-2.2, -0.95), (2.2, -0.95), (2.2, 0.95), (-2.2, 0.95)],
            0.0, 1.5, QColor(theme.ACCENT), selected=True, label=None,
        )

        # objects, far to near
        self._hit = []
        for box in sorted(self.boxes, key=lambda b: -b.dist_x):
            uid = box_uid(box)
            if uid in self.hidden_ids:
                continue
            height = CLASS_HEIGHT.get(box.cls, 1.6)
            half_l, half_w = box.length / 2, box.width / 2
            hx, hy = box.dist_x, box.dist_y
            corners = self._box_corners(box)
            if len(corners) < 3:
                corners = [
                    (hx - half_l, hy - half_w), (hx + half_l, hy - half_w),
                    (hx + half_l, hy + half_w), (hx - half_l, hy + half_w),
                ]
            colour = QColor(CLASS_COLORS.get(box.cls, "#6b7280"))
            selected = uid == self.selected_id
            screen = self._draw_box(
                p, proj, corners, 0.0, height, colour, selected,
                label=(f"{box.label}  {box.length * 100:.0f}x{box.width * 100:.0f} cm"
                       f"  {box.distance:.1f} m"),
            )
            self._hit.append((uid, screen))

        # HUD
        p.setPen(QColor(theme.TEXT))
        speed = self.ego.get("speed_kph")
        if speed is not None:
            f2 = QFont(self.font())
            f2.setPointSizeF(max(11.0, f2.pointSizeF() + 5))
            f2.setBold(True)
            p.setFont(f2)
            p.drawText(16, h - 16, f"{speed:.0f} km/h")
        p.setFont(font)
        p.setPen(QColor(theme.MUTED))
        if self.mf4_time is not None:
            p.drawText(self.width() - 150, 18, f"t = {self.mf4_time:.2f} s")
        left_m = self.margins.get("left_m")
        right_m = self.margins.get("right_m")
        if left_m is not None or right_m is not None:
            p.drawText(self.width() - 260, 34,
                       f"LD margin L {left_m if left_m is not None else '-'} m / "
                       f"R {right_m if right_m is not None else '-'} m")

    def _draw_box(self, p, proj, footprint, z0, z1, colour, selected,
                  label) -> QPolygonF:
        """Draw a prism from the real (rotated) footprint, not an AABB."""
        corners = list(footprint)
        if len(corners) < 3:
            return QPolygonF()
        bottom = [proj(x, y, z0) for x, y in corners]
        top = [proj(x, y, z1) for x, y in corners]
        fill = QColor(colour)
        fill.setAlpha(80 if selected else 40)
        p.setPen(QPen(QColor("#ffffff") if selected else colour, 2.2 if selected else 1.4))
        p.setBrush(QBrush(fill))
        p.drawPolygon(QPolygonF(top))
        for i in range(len(corners)):
            p.drawLine(bottom[i], top[i])
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QPolygonF(bottom))
        if label:
            anchor = min(top, key=lambda q: q.y())
            p.setPen(QColor(theme.TEXT) if selected else QColor("#c9d3de"))
            p.drawText(QPointF(anchor.x() - 10, anchor.y() - 6), label)
        xs = [q.x() for q in bottom + top]
        ys = [q.y() for q in bottom + top]
        return QPolygonF(
            QRectF(min(xs), min(ys), max(1.0, max(xs) - min(xs)),
                   max(1.0, max(ys) - min(ys)))
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        for object_id, poly in reversed(self._hit):
            if poly.containsPoint(pos, Qt.FillRule.WindingFill):
                self.objectClicked.emit(object_id)
                return
        self.objectClicked.emit(-1)


class ObjectTable(QTableWidget):
    """Bounding-box data: id, class, confidence, size, position, heading, speed."""

    COLUMNS = ["show", "id", "class", "conf", "label", "channel", "size cm",
               "px w x h", "dist x m", "dist y m", "distance m", "heading rad",
               "speed m/s", "age s"]

    visibilityToggled = Signal(int, bool)
    objectActivated = Signal(int)

    def __init__(self, parent=None):
        super().__init__(0, len(self.COLUMNS), parent)
        self.setHorizontalHeaderLabels(self.COLUMNS)
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.horizontalHeader().setStretchLastSection(True)
        self._hidden: set[int] = set()
        self._rows: list[int] = []
        self._syncing = False
        self.itemChanged.connect(self._item_changed)
        self.cellClicked.connect(self._cell_clicked)

    def hidden_ids(self) -> set[int]:
        return set(self._hidden)

    def set_hidden(self, ids: set[int]) -> None:
        self._hidden = set(ids)
        self._refresh_checkboxes()

    def show_all(self) -> None:
        self._hidden.clear()
        self._refresh_checkboxes()
        self.visibilityToggled.emit(-1, True)

    def hide_all(self) -> None:
        self._hidden = set(self._rows)
        self._refresh_checkboxes()
        self.visibilityToggled.emit(-1, False)

    def select_object(self, object_id: int | None) -> None:
        if object_id is None or object_id < 0:
            self.clearSelection()
            return
        try:
            row = self._rows.index(object_id)
        except ValueError:
            return
        self._syncing = True
        self.selectRow(row)
        self._syncing = False

    def set_objects(self, boxes: list, ages: dict | None = None) -> None:
        ages = ages or {}
        self._syncing = True
        self.setRowCount(len(boxes))
        self._rows = [box_uid(b) for b in boxes]
        for row, b in enumerate(boxes):
            uid = self._rows[row]
            check = QTableWidgetItem("")
            check.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            check.setCheckState(
                Qt.CheckState.Unchecked if uid in self._hidden
                else Qt.CheckState.Checked
            )
            self.setItem(row, 0, check)
            pixels = getattr(b, "pixel_size", None)
            conf = float(getattr(b, "conf", 0.0) or 0.0)
            # vehicle_result reports an integer level (0-10); other channels
            # may report a probability (0-1), so keep both readable.
            conf_text = f"{conf:.2f}" if 0.0 < conf <= 1.0 else (f"{conf:.0f}" if conf else "-")
            age = ages.get(uid)
            values = [
                b.object_id, b.cls, conf_text, b.label,
                getattr(b, "channel", "") or "-",
                f"{b.length * 100:.0f} x {b.width * 100:.0f}",
                f"{pixels[0]:.0f} x {pixels[1]:.0f}" if pixels else "-",
                f"{b.dist_x:.2f}", f"{b.dist_y:.2f}", f"{b.distance:.1f}",
                f"{b.heading:.3f}", f"{getattr(b, 'speed', 0.0):.2f}",
                f"{float(age):.1f}" if age is not None else "-",
            ]
            for col, value in enumerate(values, start=1):
                item = QTableWidgetItem(str(value))
                if col in (1, 2, 3, 6, 7, 8, 9, 10, 11, 12, 13):
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if col == 4:
                    item.setForeground(QColor(CLASS_COLORS.get(b.cls, "#6b7280")))
                item.setToolTip(
                    f"{b.label} · {getattr(b, 'channel', '') or 'pack'} · "
                    f"confidence {conf_text}"
                )
                if col == 3 and conf:
                    item.setToolTip(
                        "Confidence reported by the source channel "
                        "(vehicle_result uses a 0-10 level)"
                    )
                if col == 13 and age is not None:
                    item.setToolTip(
                        f"Track {b.object_id} has been continuously visible "
                        f"for {float(age):.1f} s"
                    )
                self.setItem(row, col, item)
        self._syncing = False

    def _refresh_checkboxes(self) -> None:
        self._syncing = True
        for row, object_id in enumerate(self._rows):
            item = self.item(row, 0)
            if item is not None:
                item.setCheckState(
                    Qt.CheckState.Unchecked if object_id in self._hidden
                    else Qt.CheckState.Checked
                )
        self._syncing = False

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing or item.column() != 0:
            return
        try:
            object_id = self._rows[item.row()]
        except IndexError:
            return
        visible = item.checkState() == Qt.CheckState.Checked
        if visible:
            self._hidden.discard(object_id)
        else:
            self._hidden.add(object_id)
        self.visibilityToggled.emit(object_id, visible)

    def _cell_clicked(self, row: int, column: int) -> None:
        if self._syncing or column == 0:
            return
        try:
            self.objectActivated.emit(self._rows[row])
        except IndexError:
            pass
