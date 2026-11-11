"""Center viewer: camera image, decoded message tree, pack overview."""

from __future__ import annotations

import math

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import proto
from ..channels import merge_ego_sources, project_ground
from ..objects import BOX3D_EDGES
from ..pack import Pack, jpeg_size
from ..tracks import TrackIndex
from . import theme
from .bev import (
    CLASS_COLORS,
    LABEL_MODES,
    BevWidget,
    ObjectTable,
    Scene3D,
    box_uid,
    draw_label_badges,
    label_ids_for_mode,
    lane_colour,
)
from .can_panel import CanPanel
from .compare_panel import ComparePanel
from .join_panel import JoinPanel
from .odometry_panel import OdometryPanel
from .plots_panel import PlotsPanel
from .signals import SignalsPanel
from .timeline import EVENT_COLORS, TimelineStrip
from .widgets import ElidingLabel, OverflowBar, SwitchButton

WIRE_NAMES = {0: "varint", 1: "fixed64", 2: "bytes", 5: "fixed32"}


def _preview(f: proto.Field) -> str:
    if isinstance(f.value, list):
        return f"{len(f.value)} fields"
    if isinstance(f.value, bytes):
        txt = f.as_text()
        if txt is not None:
            return f'"{txt}"'
        return f"<{len(f.value)} bytes>"
    if f.wire == proto.WIRE_FIXED32:
        return f"{f.value:.6g}"
    return str(f.value)


class FieldItem(QTreeWidgetItem):
    """One decoded protobuf field. Children are materialised on expansion."""

    def __init__(self, f: proto.Field, parent=None):
        super().__init__(parent)
        self.field = f
        self.loaded = False
        self.setText(0, f"#{f.number}")
        self.setText(1, WIRE_NAMES.get(f.wire, str(f.wire)))
        self.setText(2, _preview(f))
        self.setToolTip(2, _preview(f))
        if isinstance(f.value, list) and f.value:
            QTreeWidgetItem(self)  # placeholder so the expand arrow shows

    def populate(self) -> None:
        if self.loaded or not isinstance(self.field.value, list):
            return
        self.loaded = True
        self.takeChildren()
        for child in self.field.value:
            FieldItem(child, self)


class MessageTree(QTreeWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(3)
        self.setHeaderLabels(["field", "wire", "value"])
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.itemExpanded.connect(self._on_expanded)

    def _on_expanded(self, item: QTreeWidgetItem) -> None:
        if isinstance(item, FieldItem):
            item.populate()

    def set_fields(self, fields: list, title: str = "") -> None:
        self.clear()
        if title:
            self.setHeaderLabels(["field", "wire", f"value - {title}"])
        for f in fields:
            FieldItem(f, self)


#: Camera overlay line widths: deliberately hairline so the image stays readable.
BOX_PEN = 0.8
BOX_PEN_SELECTED = 1.3
#: Traffic signs / lights (raw detector, image space only).
SIGN_COLORS = {"Traffic light": "#7ee787", "Traffic light lens": "#7ee787"}
SIGN_COLOR = "#f0abfc"

#: Camera border while an MF4 warning / intervention is active.
ALERT_COLORS = {"FCW": "#ffd400", "AEB": "#ff2d2d"}
ALERT_WIDTH = 1.0
#: One FCW pulse (bright -> dim -> bright), seconds.
ALERT_PULSE_S = 0.8


class ImageCanvas(QWidget):
    """Zoomable / pannable camera image with pack bounding boxes on top."""

    objectClicked = Signal(int)
    speedHudMoved = Signal(float, float)
    #: A plain click on the image (not on a box, not a drag): play / pause.
    playToggleRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self._pix: QPixmap | None = None
        self._zoom = 1.0
        self._offset = QPointF(0, 0)
        self._fit = True
        self._drag_from: QPointF | None = None
        self._press_at: QPointF | None = None
        self._dragged = False
        self.boxes: list = []
        self.hidden_ids: set[int] = set()
        self.selected_id: int | None = None
        self.lanes: list = []
        self.homography = None
        self.source_size: tuple[float, float] | None = None
        self.projection: dict = {}
        self.label_mode = "all"
        self.ego: dict = {}
        self.signs: list[dict] = []
        self.signs_visible = True
        self._hit: list[tuple[int, QPolygonF]] = []
        self._s = 1.0
        self._ox = 0.0
        self._oy = 0.0
        self.speed_hud = QPointF(0.5, 0.5)
        self._hud_rect = QRectF()
        self._hud_drag = False
        # FCW / AEB border: AEB is a steady red frame, FCW a pulsing yellow one.
        self.alert: str | None = None
        self._pulse_clock = QElapsedTimer()
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(40)
        self._pulse_timer.timeout.connect(self.update)
        # A single click toggles playback, but only once it is clear the
        # click is not the first half of a double-click (which fits the view).
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self.playToggleRequested)
        self.setToolTip(
            "Click to play / pause. Click a box to select it; drag to pan; "
            "double-click to fit. Drag the live speed badge to move it, "
            "double-click the badge to reset. With an MF4, the border pulses "
            "yellow during FCW and turns solid red during AEB."
        )

    # -- api ---------------------------------------------------------------

    def clear(self) -> None:
        self._pix = None
        self._fit = True
        self._zoom = 1.0
        self._offset = QPointF(0, 0)
        self.boxes = []
        self.gt_boxes = []
        self.lanes = []
        self.homography = None
        self.projection = {}
        self.ego = {}
        self._hit = []
        self._hud_rect = QRectF()
        self._hud_drag = False
        self.update()

    def set_valid_size(self, size) -> None:
        """Only this top-left region of the JPEG holds camera pixels."""
        self._valid_size = tuple(size) if size else None

    def set_jpeg(self, data: bytes) -> bool:
        img = QImage.fromData(data, "JPG")
        if img.isNull():
            return False
        valid = getattr(self, "_valid_size", None)
        if valid:
            width = min(img.width(), int(valid[0]))
            height = min(img.height(), int(valid[1]))
            if (width, height) != (img.width(), img.height()) and width > 0 and height > 0:
                img = img.copy(0, 0, width, height)
        self._pix = QPixmap.fromImage(img)
        self.update()
        return True

    def set_boxes(self, boxes: list) -> None:
        self.boxes = boxes
        self.update()

    def set_signs(self, signs: list[dict]) -> None:
        self.signs = list(signs or [])
        self.update()

    def set_signs_visible(self, visible: bool) -> None:
        self.signs_visible = bool(visible)
        self.update()

    def set_ground_truth(self, boxes: list, source_size=None) -> None:
        """Projected MF4 objects (dashed, orange) drawn over the detector boxes."""
        self.gt_boxes = list(boxes or [])
        self._gt_source = source_size
        self.update()

    def set_lanes(self, lanes: list, homography=None,
                  source_size: tuple[float, float] | None = None,
                  projection: dict | None = None) -> None:
        self.lanes = lanes or []
        self.homography = homography
        self.source_size = source_size
        self.projection = dict(projection or {})
        self.update()

    def set_projection(self, projection: dict | None) -> None:
        self.projection = dict(projection or {})
        self.update()

    def set_label_mode(self, mode: str) -> None:
        self.label_mode = mode if mode in dict(LABEL_MODES) else "all"
        self.update()

    def set_ego(self, ego: dict | None) -> None:
        self.ego = dict(ego or {})
        self.update()

    def set_hidden(self, ids: set[int]) -> None:
        self.hidden_ids = set(ids)
        self.update()

    def set_selected(self, object_id: int | None) -> None:
        self.selected_id = object_id
        self.update()

    def set_speed_hud(self, nx: float, ny: float) -> None:
        """Place the live speed badge at a normalised image position."""
        try:
            self.speed_hud = QPointF(
                max(0.03, min(0.97, float(nx))),
                max(0.03, min(0.97, float(ny))),
            )
        except (TypeError, ValueError):
            self.speed_hud = QPointF(0.5, 0.5)
        self.update()

    def reset_speed_hud(self) -> None:
        self.set_speed_hud(0.5, 0.5)
        self.speedHudMoved.emit(0.5, 0.5)

    def fit(self) -> None:
        self._fit = True
        self._zoom = 1.0
        self._offset = QPointF(0, 0)
        self.update()

    def zoom_by(self, factor: float) -> None:
        self._fit = False
        self._zoom = max(0.05, min(20.0, self._zoom * factor))
        self.update()

    def has_image(self) -> bool:
        return self._pix is not None

    def set_alert(self, kind: str | None) -> None:
        """Show the FCW (pulsing yellow) or AEB (steady red) border, or none."""
        kind = (kind or "").upper() or None
        if kind not in ALERT_COLORS:
            kind = None
        if kind == self.alert:
            return
        self.alert = kind
        if kind == "FCW":
            self._pulse_clock.start()
            self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
        self.update()

    def _paint_alert(self, p: QPainter, x: float, y: float, w: float, h: float) -> None:
        if self.alert is None:
            return
        colour = QColor(ALERT_COLORS[self.alert])
        if self.alert == "FCW":
            t = self._pulse_clock.elapsed() / 1000.0 if self._pulse_clock.isValid() else 0.0
            level = 0.5 + 0.5 * math.cos(2 * math.pi * t / ALERT_PULSE_S)
            colour.setAlphaF(0.25 + 0.75 * level)
        pen = QPen(colour, ALERT_WIDTH)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        half = ALERT_WIDTH / 2
        # Keep the frame on screen even when the image is zoomed past the edges.
        left = max(x, 0.0) + half
        top = max(y, 0.0) + half
        right = min(x + w, float(self.width())) - half
        bottom = min(y + h, float(self.height())) - half
        if right > left and bottom > top:
            p.drawRect(QRectF(left, top, right - left, bottom - top))

    # -- painting ----------------------------------------------------------

    def _scale(self) -> float:
        if self._pix is None:
            return 1.0
        if not self._fit:
            return self._zoom
        s = min(self.width() / self._pix.width(), self.height() / self._pix.height())
        return max(0.01, s)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BG))
        if self._pix is None:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "no image")
            return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        s = self._scale()
        w = self._pix.width() * s
        h = self._pix.height() * s
        cx = self.width() / 2 + self._offset.x()
        cy = self.height() / 2 + self._offset.y()
        ox, oy = cx - w / 2, cy - h / 2
        self._s, self._ox, self._oy = s, ox, oy
        p.drawPixmap(int(ox), int(oy), int(w), int(h), self._pix)
        self._paint_lanes(p, s, ox, oy)
        self._paint_boxes(p, s, ox, oy)
        self._paint_signs(p, s, ox, oy)
        self._paint_ground_truth(p, s, ox, oy)
        self._paint_hud(p, s, ox, oy)
        self._paint_alert(p, ox, oy, w, h)

    def _paint_ground_truth(self, p: QPainter, s: float, ox: float, oy: float) -> None:
        boxes = getattr(self, "gt_boxes", None)
        size = getattr(self, "_gt_source", None)
        if not boxes or not size or self._pix is None:
            return
        sw, sh = size
        iw = self._pix.width() * s
        ih = self._pix.height() * s
        colour = QColor("#ff9f1c")
        p.save()
        p.setClipRect(QRectF(ox, oy, iw, ih))
        pen = QPen(colour, BOX_PEN, Qt.PenStyle.DashLine)
        font = self.font()
        font.setPointSizeF(max(6.5, font.pointSizeF() - 2.0))
        p.setFont(font)
        for box in boxes:
            u0, v0, u1, v1 = box["rect"]
            rect = QRectF(
                QPointF(ox + u0 / sw * iw, oy + v0 / sh * ih),
                QPointF(ox + u1 / sw * iw, oy + v1 / sh * ih),
            )
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(rect)
            text = f"MF4 #{box.get('id')}  {box.get('distance_m', 0):.1f} m"
            metrics = p.fontMetrics()
            tag = QRectF(rect.left(), rect.bottom() + 1,
                         metrics.horizontalAdvance(text) + 6, metrics.height())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 15, 15, 140))
            p.drawRoundedRect(tag, 2, 2)
            p.setPen(colour)
            p.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()

    def _paint_lanes(self, p: QPainter, s: float, ox: float, oy: float) -> None:
        if not self.lanes or self._pix is None:
            return
        sw, sh = self.source_size or (1824.0, 940.0)
        if sw <= 0 or sh <= 0:
            return
        iw = self._pix.width() * s
        ih = self._pix.height() * s
        p.save()
        p.setClipRect(QRectF(ox, oy, iw, ih))
        for index, lane in enumerate(self.lanes):
            if lane.get("side") == "center":
                continue
            points = []
            # Prefer the detector's own image-space contour.  The world-space
            # polynomial starts at x=1 m, but the cam_freespace homography is
            # fitted around x=10..60 m; extrapolating it to the bumper bends
            # the near-field lane line.  The contour is already in pixels, so it
            # is exact at every reported point.
            image_points = lane.get("image_points") or []
            if image_points:
                for u, v in image_points:
                    if -sw * 0.25 <= u <= sw * 1.25 and -sh * 0.25 <= v <= sh * 1.25:
                        points.append(QPointF(ox + (u / sw) * iw,
                                              oy + (v / sh) * ih))
            elif self.homography:
                from ..channels import project_lane_points

                for u, v in project_lane_points(
                    self.homography, lane.get("points") or [], self.projection, (sw, sh)
                ):
                    points.append(QPointF(ox + (u / sw) * iw, oy + (v / sh) * ih))
            if len(points) < 2:
                continue
            colour = QColor(lane_colour(lane, index))
            p.setPen(QPen(colour, 2.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF(points))
        p.restore()

    def _paint_hud(self, p: QPainter, s: float, ox: float, oy: float) -> None:
        if self._pix is None:
            return
        iw = self._pix.width() * s
        ih = self._pix.height() * s
        cx = ox + iw * self.speed_hud.x()
        cy = oy + ih * self.speed_hud.y()
        p.save()
        p.setClipRect(QRectF(ox, oy, iw, ih))
        guide = QColor(theme.ACCENT)
        guide.setAlpha(125)
        p.setPen(QPen(guide, 1.2, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx, oy + 4), QPointF(cx, oy + ih - 4))
        speed = self.ego.get("speed_abs_kph")
        if speed is None and self.ego.get("speed_kph") is not None:
            try:
                speed = abs(float(self.ego.get("speed_kph")))
            except (TypeError, ValueError):
                speed = None
        gear = self.ego.get("gear") or "N"
        text = "— km/h" if speed is None else f"{float(speed):.1f} km/h  [{gear}]"
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(max(10.0, font.pointSizeF() + 1))
        p.setFont(font)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(text) + 22
        height = metrics.height() + 12
        rect = QRectF(cx - width / 2, cy - height / 2, width, height)
        if rect.left() < ox + 2:
            rect.moveLeft(ox + 2)
        if rect.right() > ox + iw - 2:
            rect.moveLeft(ox + iw - width - 2)
        if rect.top() < oy + 2:
            rect.moveTop(oy + 2)
        if rect.bottom() > oy + ih - 2:
            rect.moveTop(oy + ih - height - 2)
        self._hud_rect = QRectF(rect)
        p.setPen(QPen(QColor(theme.ACCENT), 1.2))
        p.setBrush(QColor(9, 15, 24, 225))
        p.drawRoundedRect(rect, 8.0, 8.0)
        if gear == "R":
            p.setPen(QColor("#ff8a80"))
        elif gear == "D":
            p.setPen(QColor("#7ee787"))
        else:
            p.setPen(QColor(theme.WARN))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        # Per-frame lane / homography quality.  A weak fit is visible instead
        # of silently drawing a lane metres away from the road.
        confs = []
        for lane in self.lanes:
            try:
                value = float(lane.get("confidence") or 0.0)
            except (TypeError, ValueError):
                continue
            if value > 0.0:
                confs.append(value)
        confidence = sum(confs) / len(confs) if confs else None
        residual = self.projection.get("residual_px")
        fallback = int(self.projection.get("fallback_frames") or 0)
        if not self.lanes:
            quality_text = "lanes: none"
            warning = True
        elif residual is None:
            quality_text = f"lanes {len(self.lanes)}"
            if confidence is not None:
                quality_text += f"  conf {confidence:.2f}"
            if self.projection.get("reason") == "image contours":
                quality_text += "  detector px"
                warning = confidence is not None and confidence < 0.55
            else:
                quality_text += "  H n/a"
                warning = True
        else:
            quality_text = f"lanes {len(self.lanes)}"
            if confidence is not None:
                quality_text += f"  conf {confidence:.2f}"
            quality_text += f"  H {float(residual):.1f} px"
            if fallback:
                quality_text += f"  (-{fallback}f)"
            warning = (
                float(residual) > 1.5
                or fallback > 0
                or (confidence is not None and confidence < 0.55)
            )
        small = QFont(self.font())
        small.setPointSizeF(max(7.5, small.pointSizeF() - 0.5))
        p.setFont(small)
        small_metrics = QFontMetrics(small)
        chip_w = small_metrics.horizontalAdvance(quality_text) + 14
        chip_h = small_metrics.height() + 7
        chip = QRectF(ox + 8, oy + 8, chip_w, chip_h)
        p.setPen(QPen(QColor(theme.WARN if warning else theme.BORDER), 1.0))
        chip_bg = QColor(theme.PANEL)
        chip_bg.setAlpha(230)
        p.setBrush(chip_bg)
        p.drawRoundedRect(chip, 5.0, 5.0)
        p.setPen(QColor(theme.WARN if warning else theme.MUTED))
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, quality_text)
        p.restore()

    def _paint_boxes(self, p: QPainter, s: float, ox: float, oy: float) -> None:
        self._hit = []
        if not self.boxes or self._pix is None:
            return
        iw = self._pix.width() * s
        ih = self._pix.height() * s
        base = self.font()
        base.setPointSizeF(max(6.5, base.pointSizeF() - 2.0))
        p.setFont(base)
        p.save()
        p.setClipRect(QRectF(ox, oy, iw, ih))
        labels = []
        label_ids = label_ids_for_mode(
            self.boxes, self.label_mode, self.selected_id, self.hidden_ids
        )
        for box in self.boxes:
            uid = box_uid(box)
            if uid in self.hidden_ids:
                continue
            colour = QColor(CLASS_COLORS.get(box.cls, "#6b7280"))
            selected = uid == self.selected_id
            p.setPen(QPen(QColor("#ffffff") if selected else colour,
                          BOX_PEN_SELECTED if selected else BOX_PEN))
            p.setBrush(Qt.BrushStyle.NoBrush)

            # Box pixels are in the perception image space; the JPEG is a preview.
            norm = getattr(box, "norm_rect", None)
            size = getattr(box, "pixel_size", None)
            poly: QPolygonF | None = None
            if norm is not None:
                left, top, right, bottom = norm
                x0, y0 = ox + left * iw, oy + top * ih
                x1, y1 = ox + right * iw, oy + bottom * ih
                poly = QPolygonF([
                    QPointF(x0, y0), QPointF(x1, y0),
                    QPointF(x1, y1), QPointF(x0, y1),
                ])
                if selected:
                    fill = QColor(colour)
                    fill.setAlpha(28)
                    p.setBrush(fill)
                p.drawPolygon(poly)
                p.setBrush(Qt.BrushStyle.NoBrush)
                self._hit.append((uid, poly))

                if uid in label_ids:
                    text = box.label
                    if size is not None:
                        text += f"  {size[0]:.0f}x{size[1]:.0f} px"
                    labels.append((x0, y0, text, colour.name(), selected))

            # The source draws the detector rectangle on the camera.  The 3D
            # wireframe is often a few pixels outside it; drawing both made the
            # object look like it had two offset boxes.  Use the wireframe only
            # when the image rectangle is missing.
            norm_corners = getattr(box, "norm_corners", None) or []
            if norm is None and len(norm_corners) == 8:
                corners = [
                    QPointF(ox + x * iw, oy + y * ih) for x, y in norm_corners
                ]
                p.setPen(QPen(QColor("#ffffff") if selected else colour,
                              BOX_PEN_SELECTED if selected else BOX_PEN))
                for a, b in BOX3D_EDGES:
                    p.drawLine(corners[a], corners[b])
                self._hit.append((uid, QPolygonF(corners)))
                if uid in label_ids:
                    top = min(corners, key=lambda q: q.y())
                    labels.append((top.x(), top.y(), box.label,
                                   colour.name(), selected))
        p.restore()
        draw_label_badges(p, labels, QRectF(self.rect()), base, compact=True)

    def _paint_signs(self, p: QPainter, s: float, ox: float, oy: float) -> None:
        """Traffic signs / lights: hairline box and a tiny 'kind · side' tag."""
        if not self.signs or not self.signs_visible or self._pix is None:
            return
        iw = self._pix.width() * s
        ih = self._pix.height() * s
        font = self.font()
        font.setPointSizeF(max(6.5, font.pointSizeF() - 2.0))
        p.save()
        p.setClipRect(QRectF(ox, oy, iw, ih))
        p.setFont(font)
        metrics = p.fontMetrics()
        for sign in self.signs:
            norm = sign.get("norm_rect")
            if not norm:
                continue
            colour = QColor(SIGN_COLORS.get(sign.get("kind"), SIGN_COLOR))
            rect = QRectF(QPointF(ox + norm[0] * iw, oy + norm[1] * ih),
                          QPointF(ox + norm[2] * iw, oy + norm[3] * ih))
            p.setPen(QPen(colour, BOX_PEN))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(rect)
            text = str(sign.get("kind") or "sign")
            if sign.get("side"):
                text += f" · {sign['side']}"
            tag = QRectF(rect.left(), rect.top() - metrics.height() - 1,
                         metrics.horizontalAdvance(text) + 6, metrics.height())
            if tag.top() < oy:
                tag.moveTop(rect.bottom() + 1)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 15, 15, 140))
            p.drawRoundedRect(tag, 2, 2)
            p.setPen(colour)
            p.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()

    # -- interaction -------------------------------------------------------

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self._pix is None:
            return
        self._fit = False
        self._zoom = max(0.05, min(20.0, self._zoom * (1.15 if event.angleDelta().y() > 0 else 1 / 1.15)))
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._hud_rect.contains(event.position()):
                self._hud_drag = True
                self._drag_from = None
                self._press_at = None
                self.setCursor(Qt.CursorShape.SizeAllCursor)
                event.accept()
                return
            self._drag_from = event.position()
            self._press_at = event.position()
            self._dragged = False

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._hud_drag:
            if self._pix is not None and self._s > 0:
                iw = self._pix.width() * self._s
                ih = self._pix.height() * self._s
                if iw > 0 and ih > 0:
                    nx = (event.position().x() - self._ox) / iw
                    ny = (event.position().y() - self._oy) / ih
                    self.set_speed_hud(nx, ny)
                    self.speedHudMoved.emit(self.speed_hud.x(), self.speed_hud.y())
            event.accept()
            return
        if self._drag_from is not None:
            if self._press_at is not None:
                delta = event.position() - self._press_at
                if abs(delta.x()) + abs(delta.y()) > 4:
                    self._dragged = True
            delta = event.position() - self._drag_from
            self._offset += delta
            self._drag_from = event.position()
            self.update()
            return
        if self._hud_rect.contains(event.position()):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._hud_drag:
            self._hud_drag = False
            self.unsetCursor()
            event.accept()
            return
        if self._drag_from is not None and not self._dragged:
            pos = event.position()
            for uid, poly in reversed(self._hit):
                if poly.containsPoint(pos, Qt.FillRule.WindingFill):
                    self.objectClicked.emit(uid)
                    break
            else:
                self.objectClicked.emit(-1)
                if self._pix is not None:
                    from PySide6.QtWidgets import QApplication

                    self._click_timer.start(QApplication.doubleClickInterval())
        self._drag_from = None
        self._press_at = None

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._click_timer.stop()  # a double-click fits; it never plays
        if self._hud_rect.contains(event.position()):
            self.reset_speed_hud()
        else:
            self.fit()


class Overview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["property", "value"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.table)

    def set_pack(self, pack: Pack) -> None:
        from PySide6.QtWidgets import QTableWidgetItem

        s = pack.summary()
        rows = [
            ("file", pack.path.name),
            ("size", f"{s['size']:,} bytes"),
            ("frames", str(s["frames"])),
            ("camera images", str(s["images"])),
            ("protobuf messages", str(s["messages"])),
            ("opaque blocks", f"{s['opaque_blocks']} ({s['opaque_bytes']:,} bytes)"),
            ("channels", str(s["channels"])),
            ("image bytes", f"{s['image_bytes']:,}"),
        ]
        try:
            stop = pack.stop_distance()
        except Exception:  # noqa: BLE001
            stop = {}
        if stop.get("found"):
            target = stop.get("target") or {}
            rows += [
                ("stop distance (cm)", str(stop.get("stop_distance_cm"))),
                ("target centre (cm)", str(stop.get("distance_cm"))),
                ("stop target", f"{target.get('label', 'target')} "
                                 f"({target.get('type', '')})"),
                ("stop frame", f"{stop.get('stop_frame')} "
                               f"({stop.get('stop_time_s')} s)"),
                ("stop result", "likely contact" if stop.get("likely_impact")
                               else "no contact detected"),
            ]
        elif stop.get("reason"):
            rows.append(("stop distance (cm)", f"n/a — {stop['reason']}"))
        rows += [(f"channel: {c.name}", f"{c.count} frames") for c in pack.channels()[:40]]
        self.table.setRowCount(len(rows))
        for r, (k, v) in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(k))
            self.table.setItem(r, 1, QTableWidgetItem(v))


class Viewer(QWidget):
    frameChanged = Signal(int)
    mf4Requested = Signal()
    plotRequested = Signal(list)
    objectSelected = Signal(object)
    compareRequested = Signal()
    speedHudChanged = Signal(float, float)
    viewsChanged = Signal()
    #: CAN and Message live in the Browser panel; asks the window to show one.
    browserPageRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack: Pack | None = None
        self.mf4 = None
        self.offset = 0.0
        self.frame_index = 0
        self._objects_cache: dict[int, list] = {}
        self._frame_times: list[float | None] = []
        self._play_rate = 1.0
        self.selected_id: int | None = None
        self.track_index: TrackIndex | None = None

        self.canvas = ImageCanvas()
        self.tree = MessageTree()
        self.overview = Overview()
        self.objects = ObjectTable()
        self.bev = BevWidget()
        self.scene3d = Scene3D()
        self.signals = SignalsPanel()
        self.can_panel = CanPanel()
        self.timeline = TimelineStrip()
        self.compare_panel = ComparePanel()
        self.join_panel = JoinPanel()
        self.plots = PlotsPanel()
        self.odometry = OdometryPanel()
        self.odometry.sourceChanged.connect(self._odometry_source_changed)
        self.canvas.speedHudMoved.connect(self._speed_hud_moved)

        # Secondary views live beside the always-visible camera.  The camera
        # is deliberately not a tab: it can never be covered or left behind.
        # CAN and Message are frame-level tables: they sit in the Browser
        # panel after Channels, Frames and MF4 (see MainWindow).
        self.browser_pages = (self.can_panel, self.tree)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.objects, "Objects")
        self.tabs.addTab(self.bev, "BEV")
        self.tabs.addTab(self.scene3d, "3D")
        self.tabs.addTab(self.overview, "Pack info")
        self.tabs.addTab(self.odometry, "Odometry")
        self.tabs.setMovable(True)
        self.tabs.tabBar().setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.tabBar().setUsesScrollButtons(True)
        self.tabs.currentChanged.connect(self._tab_changed)
        for _index in range(self.tabs.count()):
            self.tabs.tabBar().setTabVisible(_index, False)

        # -- view controls ---------------------------------------------------
        # The scene views sit across the top of the camera where they are
        # always in reach.  CAN and Message open from the Toolbars menu, so
        # the camera keeps its full width and the first screen is camera +
        # workbench only.
        self.view_buttons: dict[QWidget, QPushButton] = {}
        self._view_priorities: dict[QWidget, tuple[OverflowBar, int]] = {}
        self.camera_views = OverflowBar(spacing=5)
        for label, page in (
            ("Objects", self.objects),
            ("BEV", self.bev),
            ("3D", self.scene3d),
            ("Pack info", self.overview),
            ("Odometry", self.odometry),
        ):
            button = QPushButton(label)
            button.setObjectName("toolbar")
            button.setCheckable(True)
            button.toggled.connect(
                lambda checked, widget=page: self._view_toggled(widget, checked)
            )
            self.camera_views.addWidget(button, priority=70)
            self._view_priorities[page] = (self.camera_views, 70)
            self.view_buttons[page] = button
        self.box_switch = SwitchButton("Boxes", checked=True)
        self.box_switch.toggled.connect(self._toggle_all_boxes)
        self.box_switch.toggled.connect(lambda on: self.canvas.set_signs_visible(on))
        self.camera_views.addWidget(self.box_switch, priority=30)
        self.gt_switch = SwitchButton("MF4 truth", checked=False)
        self.gt_switch.setToolTip(
            "Overlay the MF4 fusion objects projected into the camera (dashed "
            "orange boxes) to compare them with the detector boxes. Needs an MF4."
        )
        self.gt_switch.setEnabled(False)
        self.gt_switch.toggled.connect(self._ground_truth_toggled)
        self.camera_views.addWidget(self.gt_switch, priority=25)

        self.camera_top = QWidget()
        top_lay = QHBoxLayout(self.camera_top)
        top_lay.setContentsMargins(0, 0, 0, 0)
        top_lay.setSpacing(8)
        top_lay.addWidget(self.camera_views)
        top_lay.addStretch(1)

        # -- camera controls (small, below the image) -----------------------
        self.lbl_frame = ElidingLabel("No pack loaded")
        self.lbl_frame.setObjectName("frameProgress")
        self.lbl_image_info = ElidingLabel("")
        self.lbl_image_info.setObjectName("muted")
        self.lbl_image_info.setMinimumWidth(90)

        self.btn_zoom_out = QPushButton("Zoom −")
        self.btn_zoom_out.setObjectName("mini")
        self.btn_zoom_out.clicked.connect(lambda: self.canvas.zoom_by(1 / 1.25))
        self.btn_zoom_in = QPushButton("Zoom +")
        self.btn_zoom_in.setObjectName("mini")
        self.btn_zoom_in.clicked.connect(lambda: self.canvas.zoom_by(1.25))
        self.btn_fit = QPushButton("Fit")
        self.btn_fit.setObjectName("mini")
        self.btn_fit.clicked.connect(self.canvas.fit)
        self.btn_view_out = QPushButton("View −")
        self.btn_view_out.setObjectName("mini")
        self.btn_view_out.clicked.connect(lambda: self._spatial_zoom(1 / 1.2))
        self.btn_view_in = QPushButton("View +")
        self.btn_view_in.setObjectName("mini")
        self.btn_view_in.clicked.connect(lambda: self._spatial_zoom(1.2))
        self.btn_view_reset = QPushButton("Reset")
        self.btn_view_reset.setObjectName("mini")
        self.btn_view_reset.clicked.connect(self._spatial_reset)

        self.combo_labels = QComboBox()
        self.combo_labels.setObjectName("toolbar")
        self.combo_labels.setAccessibleName("Labels")
        self.combo_labels.setMaximumWidth(120)
        for key, label in LABEL_MODES:
            self.combo_labels.addItem(label, key)
        self.combo_labels.currentIndexChanged.connect(self._label_mode_changed)
        self.combo_ego = QComboBox()
        self.combo_ego.setObjectName("toolbar")
        self.combo_ego.setAccessibleName("Ego source")
        self.combo_ego.setMaximumWidth(132)
        self.combo_ego.addItem("Ego: Pack", "pack")
        self.combo_ego.addItem("Ego: MF4", "mf4")
        self.combo_ego.setEnabled(False)
        self.combo_ego.currentIndexChanged.connect(self._ego_source_changed)
        self.ego_source = "pack"

        self.camera_footer = OverflowBar(spacing=4)
        self.camera_footer.addWidget(self.btn_zoom_out, priority=90)
        self.camera_footer.addWidget(self.btn_zoom_in, priority=90)
        self.camera_footer.addWidget(self.btn_fit, priority=80)
        self.camera_footer.addWidget(self.btn_view_out, priority=60)
        self.camera_footer.addWidget(self.btn_view_in, priority=60)
        self.camera_footer.addWidget(self.btn_view_reset, priority=50)
        self.camera_footer.addWidget(QLabel("Labels"), priority=20)
        self.camera_footer.addWidget(self.combo_labels, priority=40)
        self.camera_footer.addWidget(self.combo_ego, priority=30)
        self.camera_footer.addWidget(self.lbl_image_info, priority=10)

        self.camera_pane = QWidget()
        self.camera_pane.setMinimumWidth(320)
        camera_lay = QVBoxLayout(self.camera_pane)
        camera_lay.setContentsMargins(0, 0, 0, 0)
        camera_lay.setSpacing(4)
        camera_lay.addWidget(self.camera_top)
        camera_lay.addWidget(self.canvas, 1)
        camera_lay.addWidget(self.camera_footer)

        # -- secondary views -------------------------------------------------
        self.view_pane = QWidget()
        self.view_pane.setMinimumWidth(260)
        view_lay = QVBoxLayout(self.view_pane)
        view_lay.setContentsMargins(0, 0, 0, 0)
        view_lay.addWidget(self.tabs)
        self.view_pane.setVisible(False)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.camera_pane)
        self.splitter.addWidget(self.view_pane)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)

        # -- frame controls + timeline scrubber ------------------------------
        self.btn_prev = QPushButton("◀")
        self.btn_prev.setObjectName("mini")
        self.btn_prev.setFixedWidth(30)
        self.btn_prev.setToolTip("Previous frame (Up arrow)")
        self.btn_prev.clicked.connect(lambda: self.step(-1))
        self.btn_next = QPushButton("▶")
        self.btn_next.setObjectName("mini")
        self.btn_next.setFixedWidth(30)
        self.btn_next.setToolTip("Next frame (Down arrow)")
        self.btn_next.clicked.connect(lambda: self.step(1))
        self.btn_play = QPushButton("Play")
        self.btn_play.setObjectName("mini")
        self.btn_play.setCheckable(True)
        self.btn_play.setMinimumWidth(54)
        self.btn_play.setMaximumWidth(64)
        self.btn_play.toggled.connect(self._toggle_play)

        self.frame_spin = QSpinBox()
        self.frame_spin.setRange(0, 0)
        self.frame_spin.setKeyboardTracking(False)
        self.frame_spin.setFixedWidth(68)
        self.frame_spin.valueChanged.connect(self._frame_spin_changed)

        self.combo_rate = QComboBox()
        self.combo_rate.setObjectName("toolbar")
        self.combo_rate.setAccessibleName("Speed")
        self.combo_rate.setMinimumWidth(62)
        self.combo_rate.setMaximumWidth(76)
        self.combo_rate.setToolTip("Replay speed relative to the pack timestamps")
        for label, rate in (
            ("0.25×", 0.25),
            ("0.5×", 0.5),
            ("1×", 1.0),
            ("1.5×", 1.5),
            ("2×", 2.0),
            ("4×", 4.0),
        ):
            self.combo_rate.addItem(label, rate)
        self.combo_rate.setCurrentIndex(self.combo_rate.findData(1.0))
        self.combo_rate.currentIndexChanged.connect(self._play_rate_changed)

        self.speed_switch = SwitchButton("Curve", checked=True)
        self.speed_switch.setToolTip("Show or hide the speed curve on the timeline")
        self.speed_switch.toggled.connect(self.timeline.set_speed_visible)
        self.events_switch = SwitchButton("Events", checked=True)
        self.events_switch.toggled.connect(self.timeline.set_events_visible)

        self.frame_bar = OverflowBar(spacing=4)
        self.frame_bar.addWidget(self.btn_prev, priority=90)
        self.frame_bar.addWidget(self.btn_play, priority=90)
        self.frame_bar.addWidget(self.btn_next, priority=90)
        self.frame_bar.addWidget(QLabel("Frame"), priority=40)
        self.frame_bar.addWidget(self.frame_spin, priority=60)
        self.lbl_frame.setMinimumWidth(120)
        self.lbl_frame.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.frame_bar.addWidget(self.lbl_frame, priority=75)
        self.frame_bar.addWidget(QLabel("Speed"), priority=50)
        self.frame_bar.addWidget(self.combo_rate, priority=55)
        self.frame_bar.addWidget(self.speed_switch, priority=30)
        self.frame_bar.addWidget(self.events_switch, priority=30)

        self.timeline.setMinimumHeight(128)
        self.timeline.setMaximumHeight(220)
        self.frame_box = QFrame()
        self.frame_box.setObjectName("framePanel")
        frame_lay = QVBoxLayout(self.frame_box)
        frame_lay.setContentsMargins(7, 4, 7, 4)
        frame_lay.setSpacing(3)
        frame_lay.addWidget(self.frame_bar)
        frame_lay.addWidget(self.timeline)

        # object selection is shared by the table and both drawings
        self.objects.visibilityToggled.connect(self._objects_hidden_changed)
        self.objects.objectActivated.connect(self._select_object)
        self.canvas.objectClicked.connect(self._select_object)
        self.canvas.playToggleRequested.connect(self.toggle_play)
        self.bev.objectClicked.connect(self._select_object)
        self.scene3d.objectClicked.connect(self._select_object)
        self.timeline.seekRequested.connect(self._seek_time)
        self.compare_panel.openRequested.connect(self.compareRequested)
        self.plots.maximizeToggled.connect(self._plots_maximized)
        self.signals.plotRequested.connect(self._plot_signals)

        from PySide6.QtCore import QTimer

        self.play_timer = QTimer(self)
        self.play_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.play_timer.setInterval(40)
        self.play_timer.timeout.connect(self._tick)

        from PySide6.QtGui import QKeySequence, QShortcut

        self._space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._space.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._space.activated.connect(self.toggle_play)

        self._prev_key = QShortcut(QKeySequence(Qt.Key.Key_Up), self)
        self._prev_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._prev_key.activated.connect(lambda: self.step(-1))
        self._next_key = QShortcut(QKeySequence(Qt.Key.Key_Down), self)
        self._next_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._next_key.activated.connect(lambda: self.step(1))

        self.page_keys = {
            self.can_panel: "can",
            self.objects: "objects",
            self.bev: "bev",
            self.scene3d: "3d",
            self.tree: "message",
            self.overview: "pack",
            self.odometry: "odometry",
        }

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.splitter, 1)
        lay.addWidget(self.frame_box)

    # -- api ---------------------------------------------------------------

    def set_pack(self, pack: Pack) -> None:
        self.pack = pack
        self._objects_cache.clear()
        try:
            self.canvas.set_valid_size(pack.preview_valid_size() if pack is not None else None)
        except Exception:  # noqa: BLE001 - fall back to the full JPEG
            self.canvas.set_valid_size(None)
        self._frame_times = list(pack.frame_times()) if pack is not None else []
        self.track_index = TrackIndex(pack) if pack is not None else None
        self.play_timer.stop()
        self.btn_play.setChecked(False)
        self.overview.set_pack(pack)
        self.can_panel.set_pack(pack)
        self.timeline.set_pack(pack)
        self.compare_panel.set_pack(pack)
        self.join_panel.set_pack(pack)
        self.plots.set_pack(pack)
        self.odometry.set_pack(pack)
        self.frame_spin.blockSignals(True)
        self.frame_spin.setRange(0, max(0, len(pack.frames) - 1))
        self.frame_spin.setValue(0)
        self.frame_spin.blockSignals(False)
        self.show_camera()
        self._set_page_enabled(self.signals, self.mf4 is not None)
        self._set_page_enabled(self.plots, pack is not None)
        self.set_frame(0)

    def set_context(self, mf4, offset: float) -> None:
        """Attach an MF4 recording; boxes are sampled at offset + frame time."""
        self.mf4 = mf4
        self.offset = offset
        self._objects_cache.clear()
        self._set_page_enabled(self.signals, mf4 is not None)
        self.can_panel.set_context(mf4, offset)
        self.timeline.set_offset(offset)
        self.join_panel.set_context(mf4, offset)
        self.plots.set_context(mf4, offset)
        self.odometry.set_context(mf4, offset)
        self.combo_ego.setEnabled(mf4 is not None)
        self.gt_switch.setEnabled(mf4 is not None)
        if mf4 is None and self.gt_switch.isChecked():
            self.gt_switch.setChecked(False)
        self._update_alert()
        if mf4 is None and self.ego_source == "mf4":
            self.ego_source = "pack"
            self._set_ego_combo("pack")
        if self.pack is not None:
            self._load_objects(self.frame_index)

    def set_events(self, events, offset: float | None = None) -> None:
        self.timeline.set_events(events, offset)
        self.plots.set_events(events)
        windows = []
        for event in events or []:
            kind = str(getattr(event, "kind", "") or "").upper()
            if kind not in ("AEB", "FCW"):
                continue
            try:
                windows.append((kind, float(event.start), float(event.end)))
            except (TypeError, ValueError, AttributeError):
                continue
        self._alert_windows = windows
        self._update_alert()

    def alert_at(self, index: int | None = None) -> str | None:
        """'AEB', 'FCW' or None for a frame (MF4 decision windows, synced clock)."""
        if self.pack is None or self.mf4 is None:
            return None
        windows = getattr(self, "_alert_windows", None) or []
        if not windows:
            return None
        index = self.frame_index if index is None else index
        times = self._frame_times
        if not (0 <= index < len(times)) or times[index] is None:
            return None
        t = float(times[index]) + float(self.offset)
        active = {kind for kind, start, end in windows if start <= t <= end}
        if "AEB" in active:
            return "AEB"  # the intervention outranks the warning
        return "FCW" if "FCW" in active else None

    def _update_alert(self) -> None:
        self.canvas.set_alert(self.alert_at())

    def set_reviews(self, reviews: dict | None) -> None:
        self.timeline.set_reviews(reviews)

    def set_tab(self, index: int) -> None:
        """Legacy index-based selector used by old session files."""
        legacy = [
            self.canvas, self.can_panel, self.objects, self.bev, self.scene3d,
            None, self.tree, self.overview, None, None, None,
            self.odometry,
        ]
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = 0
        if 0 <= index < len(legacy) and legacy[index] is not None:
            if legacy[index] is self.canvas:
                self.show_camera()
            else:
                self.show_page(legacy[index])
        elif index == 0:
            self.show_camera()

    def set_page(self, widget: QWidget) -> None:
        """Select a viewer page by widget, independent of its tab position."""
        self.show_page(widget)

    def show_page(self, widget: QWidget) -> None:
        """Reveal one secondary view beside the camera and select it."""
        if widget in self.browser_pages:
            self.browserPageRequested.emit(widget)
            self.refresh_browser_page(widget)
            return
        index = self.tabs.indexOf(widget)
        if index < 0:
            if widget is self.canvas:
                self.show_camera()
            return
        button = self.view_buttons.get(widget)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        else:
            self._view_toggled(widget, True)
        self.tabs.setCurrentIndex(index)
        self._tab_changed(index)

    def show_camera(self) -> None:
        """Close every secondary view; the camera stays visible throughout."""
        for button in self.view_buttons.values():
            if button.isChecked():
                button.blockSignals(True)
                button.setChecked(False)
                button.blockSignals(False)
        for index in range(self.tabs.count()):
            self.tabs.tabBar().setTabVisible(index, False)
        self.view_pane.setVisible(False)
        self.viewsChanged.emit()

    def refresh_browser_page(self, widget: QWidget | None = None) -> None:
        """Bring CAN / Message (Browser panel) up to the current frame."""
        if self.pack is None:
            return
        if widget is self.can_panel or (widget is None and self.can_panel.isVisible()):
            self.can_panel.set_frame(self.frame_index)
        if widget is self.tree or (widget is None and self.tree.isVisible()):
            self._load_message(self.frame_index)

    def current_key(self) -> str:
        """Stable name of the visible secondary view ('camera' when closed)."""
        if not self.view_pane.isVisible():
            return "camera"
        return self.page_keys.get(self.tabs.currentWidget(), "camera")

    def show_key(self, key: str) -> None:
        if not key or key == "camera":
            self.show_camera()
            return
        for page, name in self.page_keys.items():
            if name == key:
                self.show_page(page)
                return
        self.show_camera()

    def _view_toggled(self, page: QWidget, checked: bool) -> None:
        index = self.tabs.indexOf(page)
        if index < 0:
            return
        button = self.view_buttons.get(page)
        bar_priority = self._view_priorities.get(page)
        if button is not None and bar_priority is not None:
            bar, base = bar_priority
            bar.set_priority(button, 120 if checked else base)
        self.tabs.tabBar().setTabVisible(index, bool(checked))
        if checked:
            if not self.view_pane.isVisible():
                self.view_pane.setVisible(True)
                half = max(280, self.width() // 2)
                self.splitter.setSizes([half, half])
            self.tabs.setCurrentIndex(index)
            self._tab_changed(index)
            self.viewsChanged.emit()
            return
        if self.tabs.currentWidget() is not page:
            self.viewsChanged.emit()
            return
        for other in range(self.tabs.count()):
            if self.tabs.tabBar().isTabVisible(other):
                self.tabs.setCurrentIndex(other)
                self._tab_changed(other)
                break
        else:
            self.view_pane.setVisible(False)
        self.viewsChanged.emit()

    def current_page(self) -> QWidget | None:
        return self.tabs.currentWidget()

    def _page_is(self, widget: QWidget) -> bool:
        return self.tabs.currentWidget() is widget

    def _page_index(self, widget: QWidget) -> int:
        return self.tabs.indexOf(widget)

    def _set_page_enabled(self, widget: QWidget, enabled: bool) -> None:
        index = self._page_index(widget)
        if index >= 0:
            self.tabs.setTabEnabled(index, bool(enabled))

    def _spatial_widgets(self) -> list:
        page = self.tabs.currentWidget()
        if page is self.bev:
            return [self.bev]
        if page is self.scene3d:
            return [self.scene3d]
        return []

    def _spatial_zoom(self, factor: float) -> None:
        for widget in self._spatial_widgets():
            widget.zoom_by(factor)

    def _spatial_reset(self) -> None:
        for widget in self._spatial_widgets():
            widget.reset_view()

    def _seek_time(self, pack_time: float) -> None:
        if self.pack is None:
            return
        times = self.pack.frame_times()
        best = None
        for index, stamp in enumerate(times):
            if stamp is None:
                continue
            delta = abs(float(stamp) - float(pack_time))
            if best is None or delta < best[0]:
                best = (delta, index)
        if best is not None:
            self.set_frame(best[1])

    def step(self, delta: int) -> None:
        if self.pack is None:
            return
        target = max(0, min(len(self.pack.frames) - 1, self.frame_index + delta))
        if target != self.frame_index:
            self.set_frame(target)

    def _update_camera(self, index: int) -> None:
        """Decode the current JPEG only when a camera pane is actually visible."""
        if self.pack is None:
            return
        frame = self.pack.frame(index)
        if frame.image is not None:
            ok = self.canvas.set_jpeg(frame.image.payload)
            w, h = jpeg_size(frame.image.payload) or (0, 0)
            valid = getattr(self.canvas, "_valid_size", None)
            size = f"{w}x{h}"
            if valid and (int(valid[0]), int(valid[1])) != (w, h):
                size = f"{int(valid[0])}x{int(valid[1])} (of {w}x{h})"
            self.lbl_image_info.setText(
                f"{size}  {frame.image.length / 1024:.1f} KB"
                if ok else "undecodable JPEG"
            )
        else:
            self.canvas.clear()
            self.lbl_image_info.setText("no image on this frame")

    def set_frame(self, index: int) -> None:
        if self.pack is None:
            return
        self.frame_index = index
        # The camera pane is permanent, so its JPEG is always refreshed.
        self._update_camera(index)

        times = self.pack.frame_times()
        t = times[index] if 0 <= index < len(times) else None
        last = max(0, len(self.pack.frames) - 1)
        stamp = f"{t:0.3f} s" if t is not None else "--.--- s"
        self.lbl_frame.setText(f"{index:04d} / {last:04d}   ·   {stamp}")
        self.frame_spin.blockSignals(True)
        self.frame_spin.setValue(index)
        self.frame_spin.blockSignals(False)
        self._load_objects(index)
        self._update_alert()
        self.timeline.set_frame(index)
        if self.join_panel.isVisible():
            self.join_panel.set_current_frame(index)
        if self.can_panel.isVisible():
            self.can_panel.set_frame(index)
        if self.tree.isVisible():
            self._load_message(index)
        self.frameChanged.emit(index)

    def _toggle_play(self, playing: bool) -> None:
        self.btn_play.setText("Pause" if playing else "Play")
        self.signals.set_paused(playing)
        if not playing:
            self.play_timer.stop()
            if self.can_panel.isVisible() and self.pack is not None:
                self.can_panel.set_frame(self.frame_index)
            return
        if self.pack is None:
            self.btn_play.setChecked(False)
            return
        if self.frame_index >= len(self.pack.frames) - 1:
            self.set_frame(0)
        self.play_timer.setInterval(self._playback_interval_ms())
        self.play_timer.start()

    def _tick(self) -> None:
        if self.pack is None:
            self.play_timer.stop()
            return
        if self.frame_index >= len(self.pack.frames) - 1:
            self.btn_play.setChecked(False)
            return
        self.step(1)
        if self.play_timer.isActive():
            self.play_timer.setInterval(self._playback_interval_ms())

    def toggle_play(self) -> None:
        self.btn_play.setChecked(not self.btn_play.isChecked())

    def _play_rate_changed(self, _index: int | None = None) -> None:
        self.set_playback_rate(self.combo_rate.currentData())

    def set_playback_rate(self, rate) -> None:
        """Select replay speed; 1x follows the pack frame timestamps."""
        try:
            rate = float(rate)
        except (TypeError, ValueError):
            rate = 1.0
        self._play_rate = max(0.1, min(8.0, rate))
        index = self.combo_rate.findData(self._play_rate)
        if index >= 0 and self.combo_rate.currentIndex() != index:
            self.combo_rate.blockSignals(True)
            self.combo_rate.setCurrentIndex(index)
            self.combo_rate.blockSignals(False)
        if self.play_timer.isActive():
            self.play_timer.setInterval(self._playback_interval_ms())

    def playback_rate(self) -> float:
        return self._play_rate

    def _playback_interval_ms(self) -> int:
        """Milliseconds until the next frame at the selected playback rate."""
        if self.pack is None:
            return max(10, int(round(40 / self._play_rate)))
        index = self.frame_index
        if 0 <= index + 1 < len(self._frame_times):
            a = self._frame_times[index]
            b = self._frame_times[index + 1]
            if a is not None and b is not None:
                delta = float(b) - float(a)
                if delta > 1e-6:
                    return max(5, int(round(delta * 1000.0 / self._play_rate)))
        return max(5, int(round(40.0 / self._play_rate)))

    def set_speed_hud(self, nx: float, ny: float) -> None:
        self.canvas.set_speed_hud(nx, ny)

    def _speed_hud_moved(self, nx: float, ny: float) -> None:
        self.canvas.set_speed_hud(nx, ny)
        self.speedHudChanged.emit(float(nx), float(ny))

    # -- object selection ---------------------------------------------------

    def _objects_hidden_changed(self, object_id: int, visible: bool) -> None:
        hidden = self.objects.hidden_ids()
        self.canvas.set_hidden(hidden)
        self.bev.set_hidden(hidden)
        self.scene3d.set_hidden(hidden)

    def _label_mode_changed(self, _index: int | None = None) -> None:
        mode = self.combo_labels.currentData() or "all"
        self.canvas.set_label_mode(mode)
        self.bev.set_label_mode(mode)
        self.scene3d.set_label_mode(mode)

    def _set_ego_combo(self, source: str) -> None:
        index = self.combo_ego.findData(source)
        if index < 0:
            index = 0
        if self.combo_ego.currentIndex() != index:
            self.combo_ego.blockSignals(True)
            self.combo_ego.setCurrentIndex(index)
            self.combo_ego.blockSignals(False)

    def _ego_source_changed(self, _index: int | None = None) -> None:
        source = self.combo_ego.currentData() or "pack"
        if source == "mf4" and self.mf4 is None:
            source = "pack"
            self._set_ego_combo(source)
        self.ego_source = source
        self.odometry.set_source(source)
        if self.pack is not None:
            self._load_objects(self.frame_index)

    def _odometry_source_changed(self, source: str) -> None:
        source = source if source in ("pack", "mf4") else "pack"
        self.ego_source = source
        self._set_ego_combo(source)
        self.odometry.set_source(source)
        if self.pack is not None:
            self._load_objects(self.frame_index)

    def _ground_truth_toggled(self, _checked: bool) -> None:
        if self.pack is not None:
            self._load_objects(self.frame_index)

    def set_ground_truth_visible(self, visible: bool) -> bool:
        if visible and self.mf4 is None:
            return False
        self.gt_switch.setChecked(bool(visible))
        return self.gt_switch.isChecked()

    def _ground_truth_at(self, index: int) -> list:
        if self.mf4 is None or not self.gt_switch.isChecked() or self.pack is None:
            return []
        times = self._frame_times or self.pack.frame_times()
        t = times[index] if 0 <= index < len(times) else None
        if t is None:
            return []
        from ..channels import ground_truth_boxes

        homography = self.pack.camera_projection_at(index).get("homography")
        try:
            objects = self.mf4.objects_at(float(t) + float(self.offset))
        except Exception:  # noqa: BLE001 - an overlay must never blank the view
            return []
        return ground_truth_boxes(objects, homography)

    def _toggle_all_boxes(self, visible: bool) -> None:
        if visible:
            self.objects.show_all()
        else:
            self.objects.hide_all()

    def set_boxes_visible(self, visible: bool) -> None:
        """Show/hide every box and keep the Boxes ON/OFF switch in sync."""
        visible = bool(visible)
        self.canvas.set_signs_visible(visible)
        if self.box_switch.isChecked() != visible:
            self.box_switch.setChecked(visible)
        else:
            self._toggle_all_boxes(visible)

    def _select_object(self, object_id) -> None:
        if object_id is not None and int(object_id) >= 0:
            self.selected_id = int(object_id)
        else:
            self.selected_id = None
        self.objects.select_object(self.selected_id)
        self.canvas.set_selected(self.selected_id)
        self.bev.set_selected(self.selected_id)
        self.scene3d.set_selected(self.selected_id)
        self.objectSelected.emit(self.selected_id)

    # -- events -------------------------------------------------------------

    def _event_frames(self, kind: str) -> list[int]:
        """Pack frames that carry an event of ``kind``."""
        if self.pack is None:
            return []
        if self.mf4 is not None:
            out: list[int] = []
            times = self.pack.frame_times()
            for event in self.mf4.event_windows().get(kind, []):
                for index, frame_time in enumerate(times):
                    if frame_time is None:
                        continue
                    t = self.offset + frame_time
                    if t < event.start - 1e-9:
                        continue
                    if t > event.end + 1e-9:
                        break
                    out.append(index)
            return sorted(set(out))
        return [
            index for index in range(len(self.pack.frames))
            if self.pack.events_at(index).get(kind)
        ]

    def _jump_event(self, kind: str) -> None:
        frames = self._event_frames(kind)
        if not frames:
            return
        self.btn_play.setChecked(False)
        self.set_frame(frames[0])

    def _clear_scene(self) -> None:
        self.objects.set_objects([])
        self.canvas.set_boxes([])
        self.canvas.set_lanes([])
        self.canvas.set_ego({})
        self.bev.clear()
        self.scene3d.clear()
        self.odometry.clear()
        self.signals.set_time(None)
        self.plots.set_time(None)
        self.timeline.set_pack(None)
        self.tabs.setTabText(self._page_index(self.objects), "Objects")
        self.tabs.setTabText(self._page_index(self.bev), "BEV")
        self.tabs.setTabText(self._page_index(self.scene3d), "3D")

    def _load_objects(self, index: int) -> None:
        if self.pack is None:
            self._clear_scene()
            return

        times = self.pack.frame_times()
        t = None
        if 0 <= index < len(times) and times[index] is not None:
            t = times[index]

        # The pack is the first-class source: boxes, lanes and ego motion are
        # decoded from its own channel payloads.
        boxes: list = []
        lanes: list = []
        ego: dict = {}
        active: dict = {}
        try:
            boxes = self.pack.objects_at(index)
            lanes = self.pack.lanes_at(index)
            ego = self.pack.ego_at(index) or {}
            active = self.pack.events_at(index) or {}
        except Exception:  # noqa: BLE001 - a single bad channel must not blank the view
            boxes = []
        pack_counts = dict(self.pack.event_counts())
        counts = dict(pack_counts)
        sources = {kind: "pack" for kind in ("AEB", "FCW", "LDW")}
        margins: dict = {}
        source = "pack"

        # Optional MF4 overlay.  When an MF4 is loaded the AEB/FCW/LDW
        # indicators follow its safety-decision signals (the pack's `aeb_flag`
        # is a vision flag and turns on later), but the pack counts stay
        # available so an MF4-only event is visibly marked as unconfirmed.
        if self.mf4 is not None and t is not None:
            mf4_time = self.offset + t
            if 0.0 <= mf4_time <= self.mf4.duration():
                try:
                    active = self.mf4.active_events(mf4_time)
                    mf4_counts = {
                        kind: len(windows)
                        for kind, windows in self.mf4.event_windows().items()
                    }
                    counts = {
                        kind: max(pack_counts.get(kind, 0), mf4_counts.get(kind, 0))
                        for kind in ("AEB", "FCW", "LDW")
                    }
                    sources = {
                        kind: (
                            "MF4 only"
                            if pack_counts.get(kind, 0) == 0 and mf4_counts.get(kind, 0) > 0
                            else "both"
                            if mf4_counts.get(kind, 0) > 0
                            else "pack"
                        )
                        for kind in ("AEB", "FCW", "LDW")
                    }
                    source = "pack+mf4"
                    if not boxes:
                        boxes = self.mf4.objects_at(mf4_time)
                        lanes = lanes or self.mf4.lanes_at(mf4_time)
                        ego = ego or self.mf4.ego_at(mf4_time)
                        margins = self.mf4.lane_margins(lanes)
                        source = "mf4"
                    if self.ego_source == "mf4":
                        # MF4 supplies motion values; merge_ego_sources keeps
                        # the pack's gear/direction and path authoritative.
                        ego = merge_ego_sources(ego, self.mf4.ego_at(mf4_time))
                        source += "+mf4-motion"
                except Exception:  # noqa: BLE001
                    pass

        current = self.tabs.currentWidget()
        camera_visible = True
        need_tracking = current in (self.objects, self.bev, self.scene3d)

        signal_time = self.offset + t if (self.mf4 is not None and t is not None) else None
        if self.signals.isVisible():
            self.signals.set_time(signal_time)
        plot_time = None
        if t is not None:
            plot_time = (self.offset + t) if self.mf4 is not None else t
        if self.plots.isVisible():
            self.plots.set_time(plot_time)

        ages: dict[int, float] = {}
        trails: dict[int, list] = {}
        if need_tracking and boxes and self.track_index is not None:
            try:
                for box in boxes:
                    uid = box_uid(box)
                    age = self.track_index.age_seconds(index, uid, max_seconds=3.0)
                    if age is not None:
                        ages[uid] = age
                    trail = self.track_index.trail(index, uid, seconds=2.0, step=2)
                    if len(trail) >= 2:
                        trails[uid] = trail
            except Exception:  # noqa: BLE001 - trails must never blank the view
                ages, trails = {}, {}

        hidden = self.objects.hidden_ids()
        source_size = self.pack.source_image_size()
        projection: dict = {}
        if camera_visible:
            if lanes and all(lane.get("image_points") for lane in lanes):
                # Every drawable lane already has detector-space pixels; the
                # homography is only needed for world-space fallback lanes.
                projection = {"reason": "image contours"}
            elif lanes:
                projection = self.pack.camera_projection_at(index)
        homography = projection.get("homography")

        if camera_visible:
            self.canvas.set_lanes(lanes, homography, source_size, projection)
            self.canvas.set_ego(ego)
            self.canvas.set_boxes(boxes)
            try:
                self.canvas.set_signs(self.pack.signs_at(index))
            except Exception:  # noqa: BLE001 - signs are optional evidence
                self.canvas.set_signs([])
            self.canvas.set_ground_truth(self._ground_truth_at(index), source_size)
            self.canvas.set_hidden(hidden)
            self.canvas.set_selected(self.selected_id)
        if current is self.objects:
            self.objects.set_objects(boxes, ages)
            self.objects.select_object(self.selected_id)
        if current is self.bev:
            self.bev.set_scene(boxes, t, lanes=lanes, ego=ego,
                               margins=margins, active=active)
            self.bev.set_trails(trails)
            self.bev.set_hidden(hidden)
            self.bev.set_selected(self.selected_id)
        if current is self.scene3d:
            self.scene3d.set_scene(boxes, t, lanes=lanes, ego=ego,
                                   margins=margins, active=active)
            self.scene3d.set_trails(trails)
            self.scene3d.set_hidden(hidden)
            self.scene3d.set_selected(self.selected_id)
        if current is self.odometry:
            self.odometry.set_frame(index)
        self.tabs.setTabText(self._page_index(self.objects), f"Objects ({len(boxes)})")
        self.tabs.setTabText(self._page_index(self.bev), f"BEV ({len(boxes)})")
        self.tabs.setTabText(self._page_index(self.scene3d), f"3D ({len(boxes)})")

    def _load_message(self, index: int) -> None:
        if self.pack is None:
            return
        frame = self.pack.frame(index)
        if frame.message is None:
            self.tree.clear()
            self.tree.setHeaderLabels(["field", "wire", "value - no message"])
            return
        self.tree.set_fields(frame.message.fields or [], f"frame {index}")
        self.tree.expandToDepth(0)

    def _plot_signals(self, names: list[str]) -> None:
        if not names or self.pack is None:
            return
        self.plots.select_signals(names)
        self.plotRequested.emit(list(names))

    def _plots_maximized(self, maximized: bool) -> None:
        """The plot canvas lives in the MF4 workspace; nothing to resize here."""
        _ = maximized

    def _tab_changed(self, index: int) -> None:
        page = self.tabs.widget(index)
        if page is not self.plots and self.plots.is_maximized():
            self.plots.set_maximized(False)
            self._plots_maximized(False)
        if page is self.can_panel:
            self.can_panel.set_frame(self.frame_index)
        if page is self.tree:
            self._load_message(self.frame_index)
        if page is self.signals and self.mf4 is not None:
            if self.signals.worker is None and not self.signals.model.all_names:
                # The full channel list is expensive (~25 s), so only load it
                # when the Signals tab is actually opened.
                self.signals.start_loading(self.mf4)
            else:
                self.signals.refresh()
        if page is self.canvas:
            self._update_camera(self.frame_index)
        if page in (
            self.canvas, self.objects, self.bev, self.scene3d, self.signals,
            self.plots, self.odometry,
        ):
            self._load_objects(self.frame_index)
        if page is self.join_panel:
            self.join_panel.set_current_frame(self.frame_index)

    def _slider_moved(self, value: int) -> None:
        if self.pack is not None and value != self.frame_index:
            self.set_frame(value)

    def _frame_spin_changed(self, value: int) -> None:
        if self.pack is not None and value != self.frame_index:
            self.set_frame(value)
