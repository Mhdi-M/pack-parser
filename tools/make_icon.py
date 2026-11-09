"""Generate the application icon: a 3D analysis camera with a tracked vehicle.

Run:  py -3.12 tools/make_icon.py
Writes packparser/resources/pack-parser.ico (16-256 px) and a preview PNG.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

SIZES = [16, 24, 32, 48, 64, 128, 256]
OUT = Path(__file__).resolve().parent.parent / "packparser" / "resources" / "pack-parser.ico"


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(size / 256.0, size / 256.0)
    detailed = size >= 64

    # -- product tile ------------------------------------------------------
    tile = QPainterPath()
    tile.addRoundedRect(QRectF(8, 8, 240, 240), 54, 54)
    tile_gradient = QLinearGradient(10, 10, 246, 246)
    tile_gradient.setColorAt(0.0, QColor("#102538"))
    tile_gradient.setColorAt(0.55, QColor("#0a1724"))
    tile_gradient.setColorAt(1.0, QColor("#071019"))
    p.fillPath(tile, QBrush(tile_gradient))
    p.setPen(QPen(QColor("#2b536b"), 2.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(tile)

    inner = QPainterPath()
    inner.addRoundedRect(QRectF(16, 16, 224, 224), 48, 48)
    p.setPen(QPen(QColor(109, 214, 242, 38), 1.2))
    p.drawPath(inner)

    # -- camera shadow and body -------------------------------------------
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 92))
    p.drawEllipse(QRectF(34, 196, 188, 42))

    # side extrusion gives the body a solid, product-like depth
    side = QPainterPath()
    side.addRoundedRect(QRectF(30, 91, 205, 132), 25, 25)
    p.setBrush(QColor("#07131e"))
    p.drawPath(side)

    body = QPainterPath()
    body.addRoundedRect(QRectF(24, 81, 202, 126), 25, 25)
    body_gradient = QLinearGradient(24, 81, 226, 207)
    body_gradient.setColorAt(0.0, QColor("#31566d"))
    body_gradient.setColorAt(0.44, QColor("#1d3c50"))
    body_gradient.setColorAt(1.0, QColor("#0d1f2d"))
    p.fillPath(body, QBrush(body_gradient))

    # top highlight and bottom bevel
    p.setPen(QPen(QColor(167, 225, 241, 72), 1.4))
    p.drawLine(QPointF(49, 86), QPointF(201, 86))
    p.setPen(QPen(QColor(0, 0, 0, 120), 2.0))
    p.drawLine(QPointF(48, 200), QPointF(202, 200))

    # viewfinder / top plate
    hump = QPainterPath()
    hump.addRoundedRect(QRectF(78, 51, 96, 39), 15, 15)
    hump_gradient = QLinearGradient(0, 51, 0, 90)
    hump_gradient.setColorAt(0.0, QColor("#40697e"))
    hump_gradient.setColorAt(1.0, QColor("#142c3b"))
    p.fillPath(hump, QBrush(hump_gradient))
    p.setPen(QPen(QColor(139, 212, 231, 60), 1.2))
    p.drawLine(QPointF(93, 57), QPointF(159, 57))

    # shutter / record detail
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#163245"))
    p.drawRoundedRect(QRectF(184, 61, 30, 17), 6, 6)
    p.setBrush(QColor("#ff8a3d"))
    p.drawEllipse(QPointF(207, 69.5), 4.2, 4.2)
    p.setBrush(QColor(255, 138, 61, 55))
    p.drawEllipse(QPointF(207, 69.5), 8.0, 8.0)

    # -- lens --------------------------------------------------------------
    cx, cy = 128.0, 146.0
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#07141d"))
    p.drawEllipse(QPointF(cx, cy), 82, 82)

    ring = QLinearGradient(cx - 72, cy - 72, cx + 72, cy + 72)
    ring.setColorAt(0.0, QColor("#b4dce8"))
    ring.setColorAt(0.22, QColor("#4e7d95"))
    ring.setColorAt(0.55, QColor("#18394d"))
    ring.setColorAt(1.0, QColor("#071923"))
    p.setBrush(QBrush(ring))
    p.drawEllipse(QPointF(cx, cy), 73, 73)

    p.setBrush(QColor("#0a1c27"))
    p.drawEllipse(QPointF(cx, cy), 64, 64)
    p.setPen(QPen(QColor(179, 231, 245, 55), 1.1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(cx, cy), 67, 67)

    glass = QRadialGradient(cx - 17, cy - 19, 66)
    if detailed:
        glass.setColorAt(0.0, QColor("#8aebff"))
        glass.setColorAt(0.35, QColor("#24b3d5"))
        glass.setColorAt(0.72, QColor("#0b5f82"))
        glass.setColorAt(1.0, QColor("#041b2a"))
    else:
        # Small taskbar sizes need a darker lens behind the white car; the
        # analysis grid would turn into noise at 16-48 px.
        glass.setColorAt(0.0, QColor("#67d8ef"))
        glass.setColorAt(0.38, QColor("#1484a5"))
        glass.setColorAt(0.78, QColor("#073b52"))
        glass.setColorAt(1.0, QColor("#041b2a"))
    glass_path = QPainterPath()
    glass_path.addEllipse(QPointF(cx, cy), 58, 58)
    p.setBrush(QBrush(glass))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(glass_path)

    # analysis grid and coordinate axes inside the glass
    p.save()
    p.setClipPath(glass_path)
    if detailed:
        p.setPen(QPen(QColor(165, 239, 255, 30), 1.0))
        for dx in (-38, -19, 0, 19, 38):
            p.drawLine(QPointF(cx + dx, cy - 52), QPointF(cx + dx, cy + 52))
        for dy in (-38, -19, 0, 19, 38):
            p.drawLine(QPointF(cx - 52, cy + dy), QPointF(cx + 52, cy + dy))
        p.setPen(QPen(QColor(255, 138, 61, 145), 2.0))
        p.drawLine(QPointF(cx - 48, cy + 42), QPointF(cx - 25, cy + 42))
        p.drawLine(QPointF(cx - 48, cy + 42), QPointF(cx - 48, cy + 19))
        p.drawLine(QPointF(cx - 25, cy + 42), QPointF(cx - 30, cy + 38))
        p.drawLine(QPointF(cx - 25, cy + 42), QPointF(cx - 30, cy + 46))
        p.setPen(QPen(QColor(109, 225, 255, 155), 2.0))
        p.drawLine(QPointF(cx - 48, cy + 42), QPointF(cx - 48, cy + 19))
        p.drawLine(QPointF(cx - 48, cy + 19), QPointF(cx - 52, cy + 24))
        p.drawLine(QPointF(cx - 48, cy + 19), QPointF(cx - 44, cy + 24))

    # -- tracked car -------------------------------------------------------
    p.translate(cx + 2, cy + 2)
    p.scale(1.02 if detailed else 1.16, 1.02 if detailed else 1.16)

    # scan brackets
    if detailed:
        p.setPen(QPen(QColor(138, 235, 255, 185), 2.0))
        for sx, sy in ((-50, -34), (50, -34), (-50, 35), (50, 35)):
            x_dir = 1 if sx < 0 else -1
            y_dir = 1 if sy < 0 else -1
            p.drawLine(QPointF(sx, sy), QPointF(sx + 12 * x_dir, sy))
            p.drawLine(QPointF(sx, sy), QPointF(sx, sy + 10 * y_dir))

    if not detailed:
        # A dark pool keeps the white car readable against the small lens.
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(2, 18, 30, 175))
        p.drawEllipse(QPointF(0, 2), 48, 34)
    # car shadow
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 80))
    p.drawEllipse(QPointF(0, 24), 34, 7)
    # body
    car = QPainterPath()
    car.addRoundedRect(QRectF(-34, -7, 68, 22), 9, 9)
    p.setBrush(QColor("#f4fbff"))
    p.setPen(QPen(QColor("#8cdff2"), 1.2))
    p.drawPath(car)
    cabin = QPainterPath()
    cabin.moveTo(-20, -6)
    cabin.lineTo(-11, -24)
    cabin.quadTo(-9, -27, -4, -27)
    cabin.lineTo(11, -27)
    cabin.quadTo(16, -27, 19, -22)
    cabin.lineTo(25, -6)
    cabin.closeSubpath()
    p.fillPath(cabin, QBrush(QColor("#eaf9ff")))
    p.setPen(QPen(QColor("#8cdff2"), 1.0))
    p.drawPath(cabin)
    # windows and lights
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#0d7b9d"))
    p.drawRoundedRect(QRectF(-13, -21, 10, 10), 2, 2)
    p.drawRoundedRect(QRectF(2, -21, 10, 10), 2, 2)
    p.setBrush(QColor("#ff8a3d"))
    p.drawRoundedRect(QRectF(27, -2, 5, 5), 2, 2)
    # wheels
    p.setBrush(QColor("#07131d"))
    p.drawEllipse(QPointF(-19, 16), 8.5, 8.5)
    p.drawEllipse(QPointF(19, 16), 8.5, 8.5)
    p.setBrush(QColor("#a8c4d2"))
    p.drawEllipse(QPointF(-19, 16), 3.2, 3.2)
    p.drawEllipse(QPointF(19, 16), 3.2, 3.2)
    p.restore()

    # glass reflection
    if detailed:
        p.setBrush(QColor(255, 255, 255, 46))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx - 24, cy - 25), 23, 13)

    # rim highlight
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(190, 240, 252, 95), 2.0))
    p.drawEllipse(QPointF(cx, cy), 80, 80)

    p.end()
    return img


def _to_pil(image: QImage):
    import io

    from PIL import Image

    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    pil = Image.open(io.BytesIO(bytes(buf.data())))
    buf.close()
    return pil


def main() -> None:
    app = QGuiApplication([])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    images = [draw(s) for s in SIZES]
    preview = OUT.with_suffix(".png")
    images[-1].save(str(preview))
    # Pillow writes a proper multi-resolution Windows icon.  Pass each native
    # rendering rather than downscaling the 256 px image so 16-48 px keep the
    # simpler, higher-contrast small-size artwork.
    pil_images = [_to_pil(image) for image in images]
    pil_images[-1].save(
        str(OUT),
        format="ICO",
        sizes=[(s, s) for s in SIZES],
        append_images=pil_images[:-1],
    )
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes) and {preview}")
    del app


if __name__ == "__main__":
    main()
