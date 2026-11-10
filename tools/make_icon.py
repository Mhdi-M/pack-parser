"""Generate the application icon and the start-screen cover.

The artwork shows what the app is for — ADAS vehicle-test review:

* a road in perspective with detected lane lines,
* a target vehicle inside a perception bounding box with a distance tag,
* sensor arcs from the ego vehicle,
* a speed / brake trace with an AEB marker (pack + MF4 signal analysis).

Small icon sizes (<= 32 px) use a simplified drawing so they stay legible.

Run:  py -3.12 tools/make_icon.py
Writes packparser/resources/pack-parser.ico (16-256 px), pack-parser.png
(256 px) and pack-parser-cover.png (1600 x 900).
"""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "packparser" / "resources"
SIZES = [16, 24, 32, 48, 64, 128, 256]

NAVY_0 = QColor("#0b1626")
NAVY_1 = QColor("#132a45")
ROAD = QColor("#1d2b3d")
LANE = QColor("#f2c94c")
LANE_W = QColor("#dfe8f2")
BOX = QColor("#38e08a")
ACCENT = QColor("#4c8dff")
AEB = QColor("#ff5b5b")
TEXT = QColor("#eaf2ff")


def _road(p: QPainter, horizon: float, left: float, right: float, top_l: float,
          top_r: float, bottom: float) -> None:
    road = QPainterPath()
    road.moveTo(left, bottom)
    road.lineTo(top_l, horizon)
    road.lineTo(top_r, horizon)
    road.lineTo(right, bottom)
    road.closeSubpath()
    grad = QLinearGradient(0, horizon, 0, bottom)
    grad.setColorAt(0.0, QColor("#24364c"))
    grad.setColorAt(1.0, ROAD)
    p.fillPath(road, grad)


def _vehicle(p: QPainter, cx: float, base: float, w: float, h: float) -> None:
    """Rear view of a car: body, window, lights, tyres."""
    body = QPainterPath()
    body.addRoundedRect(QRectF(cx - w / 2, base - h * 0.62, w, h * 0.62), w * 0.08, w * 0.08)
    cabin = QPainterPath()
    cabin.addRoundedRect(QRectF(cx - w * 0.36, base - h, w * 0.72, h * 0.46), w * 0.1, w * 0.1)
    p.setPen(Qt.PenStyle.NoPen)
    p.fillPath(cabin, QColor("#c9d6e6"))
    p.fillPath(body, QColor("#eef3f9"))
    window = QPainterPath()
    window.addRoundedRect(QRectF(cx - w * 0.3, base - h * 0.94, w * 0.6, h * 0.3), w * 0.06, w * 0.06)
    p.fillPath(window, QColor("#2b3f57"))
    p.setBrush(AEB)
    p.drawRoundedRect(QRectF(cx - w * 0.46, base - h * 0.5, w * 0.16, h * 0.1), 2, 2)
    p.drawRoundedRect(QRectF(cx + w * 0.30, base - h * 0.5, w * 0.16, h * 0.1), 2, 2)
    p.setBrush(QColor("#0d1520"))
    p.drawRoundedRect(QRectF(cx - w * 0.44, base - h * 0.06, w * 0.18, h * 0.12), 2, 2)
    p.drawRoundedRect(QRectF(cx + w * 0.26, base - h * 0.06, w * 0.18, h * 0.12), 2, 2)
    p.setBrush(QColor("#9fb3c8"))
    p.drawRect(QRectF(cx - w * 0.14, base - h * 0.34, w * 0.28, h * 0.1))


def _corner_box(p: QPainter, rect: QRectF, colour: QColor, width: float) -> None:
    """Detection box drawn with emphasised corners, like a perception overlay."""
    p.setBrush(Qt.BrushStyle.NoBrush)
    faint = QColor(colour)
    faint.setAlpha(110)
    p.setPen(QPen(faint, width * 0.5))
    p.drawRect(rect)
    p.setPen(QPen(colour, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    k = min(rect.width(), rect.height()) * 0.28
    for x, y, dx, dy in (
        (rect.left(), rect.top(), 1, 1), (rect.right(), rect.top(), -1, 1),
        (rect.left(), rect.bottom(), 1, -1), (rect.right(), rect.bottom(), -1, -1),
    ):
        p.drawLine(QPointF(x, y), QPointF(x + dx * k, y))
        p.drawLine(QPointF(x, y), QPointF(x, y + dy * k))


def _trace(p: QPainter, rect: QRectF, width: float, aeb_x: float) -> None:
    """Speed trace that brakes hard at the AEB marker."""
    path = QPainterPath()
    steps = 60
    for i in range(steps + 1):
        t = i / steps
        if t < aeb_x:
            v = 0.72 + 0.05 * math.sin(t * 9.0)
        else:
            v = 0.72 * max(0.0, 1.0 - ((t - aeb_x) / (1.0 - aeb_x)) ** 0.7) + 0.06
        x = rect.left() + t * rect.width()
        y = rect.bottom() - v * rect.height()
        if i == 0:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    band = QColor(AEB)
    band.setAlpha(60)
    ax = rect.left() + aeb_x * rect.width()
    p.fillRect(QRectF(ax, rect.top(), rect.width() * 0.18, rect.height()), band)
    p.setPen(QPen(AEB, width * 0.8))
    p.drawLine(QPointF(ax, rect.top()), QPointF(ax, rect.bottom()))
    p.setPen(QPen(ACCENT, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


def draw_icon(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(size / 256.0, size / 256.0)
    simple = size <= 32

    tile = QPainterPath()
    tile.addRoundedRect(QRectF(6, 6, 244, 244), 52, 52)
    grad = QLinearGradient(0, 6, 0, 250)
    grad.setColorAt(0.0, NAVY_1)
    grad.setColorAt(1.0, NAVY_0)
    p.fillPath(tile, grad)
    p.setClipPath(tile)

    glow = QRadialGradient(128, 96, 120)
    glow.setColorAt(0.0, QColor(76, 141, 255, 70))
    glow.setColorAt(1.0, QColor(76, 141, 255, 0))
    p.fillRect(QRectF(0, 0, 256, 256), glow)

    horizon = 92 if not simple else 70
    bottom = 196 if not simple else 250
    _road(p, horizon, -10, 266, 114, 142, bottom)

    lane_w = 7 if not simple else 14
    p.setPen(QPen(LANE, lane_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(30, bottom), QPointF(116, horizon + 2))
    p.setPen(QPen(LANE_W, lane_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(226, bottom), QPointF(140, horizon + 2))

    if not simple:
        # sensor arcs from the ego (bottom centre)
        for radius, alpha in ((70, 120), (104, 80), (138, 45)):
            colour = QColor(ACCENT)
            colour.setAlpha(alpha)
            p.setPen(QPen(colour, 3.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(128 - radius, 210 - radius, radius * 2, radius * 2),
                      55 * 16, 70 * 16)

    car_cx, car_base = 128, (146 if not simple else 176)
    car_w, car_h = (66, 50) if not simple else (120, 86)
    _vehicle(p, car_cx, car_base, car_w, car_h)
    pad = 8 if not simple else 12
    _corner_box(
        p, QRectF(car_cx - car_w / 2 - pad, car_base - car_h - pad,
                  car_w + 2 * pad, car_h + 2 * pad),
        BOX, 5.0 if not simple else 12.0,
    )

    if not simple:
        # distance tag on the box
        tag = QRectF(car_cx + car_w / 2 - 4, car_base - car_h - pad - 24, 58, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BOX)
        p.drawRoundedRect(tag, 6, 6)
        font = QFont("Segoe UI", 11)
        font.setBold(True)
        font.setPixelSize(14)
        p.setFont(font)
        p.setPen(QColor("#06261a"))
        p.drawText(tag, Qt.AlignmentFlag.AlignCenter, "20.4 m")

        # signal panel at the bottom
        panel = QRectF(20, 200, 216, 40)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(8, 16, 28, 215))
        p.drawRoundedRect(panel, 9, 9)
        _trace(p, panel.adjusted(8, 6, -8, -6), 4.0, 0.62)

    p.setClipping(False)
    p.setPen(QPen(QColor(255, 255, 255, 34), 2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(tile)
    p.end()
    return img


def draw_cover(width: int = 1600, height: int = 900) -> QImage:
    img = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(0, 0, width, height)
    grad.setColorAt(0.0, QColor("#0f2238"))
    grad.setColorAt(1.0, QColor("#070d17"))
    p.fillRect(QRectF(0, 0, width, height), grad)

    # grid
    p.setPen(QPen(QColor(76, 141, 255, 22), 1))
    for x in range(0, width, 40):
        p.drawLine(x, 0, x, height)
    for y in range(0, height, 40):
        p.drawLine(0, y, width, y)

    # camera frame mock-up (right)
    frame = QRectF(width * 0.47, height * 0.12, width * 0.47, height * 0.52)
    p.setPen(QPen(QColor("#2c4466"), 2))
    p.setBrush(QColor("#0d1a2b"))
    p.drawRoundedRect(frame, 14, 14)
    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(frame, 14, 14)
    p.setClipPath(clip)
    sky = QLinearGradient(0, frame.top(), 0, frame.center().y())
    sky.setColorAt(0.0, QColor("#2b4a6b"))
    sky.setColorAt(1.0, QColor("#5d7b95"))
    p.fillRect(QRectF(frame.left(), frame.top(), frame.width(), frame.height() * 0.42), sky)
    hz = frame.top() + frame.height() * 0.42
    _road(p, hz, frame.left() - 40, frame.right() + 40,
          frame.center().x() - 30, frame.center().x() + 30, frame.bottom())
    p.fillRect(QRectF(frame.left(), hz - 2, frame.width(), 4), QColor("#3e5670"))
    p.setPen(QPen(LANE, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(frame.left() + 70, frame.bottom()), QPointF(frame.center().x() - 26, hz + 4))
    p.setPen(QPen(LANE_W, 6, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(frame.right() - 70, frame.bottom()), QPointF(frame.center().x() + 26, hz + 4))
    cx, base = frame.center().x() + 10, hz + frame.height() * 0.30
    _vehicle(p, cx, base, 150, 112)
    _corner_box(p, QRectF(cx - 90, base - 128, 180, 144), BOX, 4)
    _vehicle(p, frame.left() + 150, hz + 60, 54, 40)
    _corner_box(p, QRectF(frame.left() + 115, hz + 12, 70, 56), ACCENT, 3)
    font = QFont("Segoe UI")
    font.setPixelSize(17)
    font.setBold(True)
    p.setFont(font)
    for rect, colour, text in (
        (QRectF(cx - 90, base - 166, 220, 30), BOX, "Vehicle #569 · 20.4 m"),
        (QRectF(frame.left() + 16, frame.top() + 16, 210, 30), QColor("#0b1626"), "39.0 km/h  [D]"),
    ):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        p.drawRoundedRect(rect, 7, 7)
        p.setPen(QColor("#06261a") if colour == BOX else TEXT)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    p.restore()

    # signal panel under the frame
    panel = QRectF(frame.left(), frame.bottom() + 24, frame.width(), height * 0.2)
    p.setPen(QPen(QColor("#2c4466"), 2))
    p.setBrush(QColor("#0d1a2b"))
    p.drawRoundedRect(panel, 14, 14)
    _trace(p, panel.adjusted(22, 20, -22, -26), 4.0, 0.64)
    font.setPixelSize(15)
    font.setBold(False)
    p.setFont(font)
    p.setPen(QColor("#8fa6c2"))
    p.drawText(panel.adjusted(22, 4, -22, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
               "ego speed · pack + MF4 synchronised")
    p.setPen(AEB)
    p.drawText(panel.adjusted(0, 4, -24, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
               "AEB")

    # left: icon, title, tagline, bullet points
    icon = draw_icon(256).scaled(168, 168, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
    p.drawImage(QPointF(width * 0.06, height * 0.13), icon)
    title = QFont("Segoe UI")
    title.setPixelSize(78)
    title.setBold(True)
    p.setFont(title)
    p.setPen(TEXT)
    p.drawText(QPointF(width * 0.06, height * 0.47), "Pack Parser")
    sub = QFont("Segoe UI")
    sub.setPixelSize(28)
    p.setFont(sub)
    p.setPen(QColor("#9fc0ea"))
    p.drawText(QPointF(width * 0.06, height * 0.53), "ADAS recording review & analysis")
    body = QFont("Segoe UI")
    body.setPixelSize(22)
    p.setFont(body)
    y = height * 0.62
    for line in (
        "Matrix .pack camera, objects, lanes, ego motion",
        "ASAM MDF4 signals synchronised from evidence",
        "AEB / FCW / LDW events mapped to frames",
        "Validated exports for reports and asammdf",
    ):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BOX)
        p.drawEllipse(QPointF(width * 0.06 + 7, y - 7), 6, 6)
        p.setPen(QColor("#d5e3f5"))
        p.drawText(QPointF(width * 0.06 + 26, y), line)
        y += 40
    p.end()
    return img


def _png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def write_ico(path: Path, images: list[QImage]) -> None:
    """Multi-resolution .ico with PNG-compressed entries."""
    import struct

    blobs = [_png_bytes(img) for img in images]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for img, blob in zip(images, blobs):
        w = img.width() if img.width() < 256 else 0
        h = img.height() if img.height() < 256 else 0
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(header + entries + b"".join(blobs))


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    RES.mkdir(parents=True, exist_ok=True)
    images = [draw_icon(size) for size in SIZES]
    write_ico(RES / "pack-parser.ico", images)
    images[-1].save(str(RES / "pack-parser.png"))
    draw_cover().save(str(RES / "pack-parser-cover.png"))
    print("wrote", RES / "pack-parser.ico", RES / "pack-parser.png", RES / "pack-parser-cover.png")


if __name__ == "__main__":
    main()
