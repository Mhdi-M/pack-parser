"""Generate the application icon: a camera with a car inside its lens.

Run:  py -3.12 tools/make_icon.py
Writes packparser/resources/pack-parser.ico (16-256 px) and a preview PNG.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QLinearGradient, \
    QPainter, QPainterPath, QPen, QRadialGradient

SIZES = [16, 24, 32, 48, 64, 128, 256]
OUT = Path(__file__).resolve().parent.parent / "packparser" / "resources" / "pack-parser.ico"


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(size / 256.0, size / 256.0)

    # -- camera body -------------------------------------------------------
    body = QPainterPath()
    body.addRoundedRect(QRectF(12, 62, 232, 158), 26, 26)
    grad = QLinearGradient(0, 62, 0, 220)
    grad.setColorAt(0.0, QColor("#39424e"))
    grad.setColorAt(1.0, QColor("#1c222a"))
    p.fillPath(body, QBrush(grad))

    # top hump (viewfinder) and shutter
    hump = QPainterPath()
    hump.addRoundedRect(QRectF(84, 38, 88, 34), 14, 14)
    p.fillPath(hump, QBrush(QColor("#39424e")))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#4a5563"))
    p.drawRoundedRect(QRectF(188, 46, 34, 18), 7, 7)

    # -- lens --------------------------------------------------------------
    cx, cy = 128.0, 140.0
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#0f141a"))
    p.drawEllipse(QPointF(cx, cy), 78, 78)
    ring = QLinearGradient(cx, cy - 78, cx, cy + 78)
    ring.setColorAt(0.0, QColor("#6b7887"))
    ring.setColorAt(0.5, QColor("#2b333d"))
    ring.setColorAt(1.0, QColor("#141a21"))
    p.setBrush(QBrush(ring))
    p.drawEllipse(QPointF(cx, cy), 70, 70)

    glass = QRadialGradient(cx - 12, cy - 14, 62)
    glass.setColorAt(0.0, QColor("#7fd4ff"))
    glass.setColorAt(0.45, QColor("#2b8fc4"))
    glass.setColorAt(1.0, QColor("#0c2b40"))
    p.setBrush(QBrush(glass))
    p.drawEllipse(QPointF(cx, cy), 58, 58)

    # glass highlight
    p.setBrush(QColor(255, 255, 255, 46))
    p.drawEllipse(QPointF(cx - 20, cy - 22), 26, 16)

    # -- vehicle silhouette inside the lens --------------------------------
    p.save()
    p.translate(cx, cy + 5)
    p.scale(1.0, 1.0)
    p.setBrush(QColor("#f4f7fa"))
    body_car = QPainterPath()
    body_car.addRoundedRect(QRectF(-34, -7, 68, 21), 8, 8)
    cabin = QPainterPath()
    cabin.moveTo(-19, -6)
    cabin.lineTo(-10, -21)
    cabin.quadTo(-8, -23, -4, -23)
    cabin.lineTo(10, -23)
    cabin.quadTo(14, -23, 17, -19)
    cabin.lineTo(23, -6)
    cabin.closeSubpath()
    p.fillPath(cabin, QBrush(QColor("#f4f7fa")))
    p.fillPath(body_car, QBrush(QColor("#f4f7fa")))

    # windows (glass blue) so the car reads at small sizes
    p.setBrush(QColor("#2b8fc4"))
    p.drawRoundedRect(QRectF(-14, -18, 12, 9), 2, 2)
    p.drawRoundedRect(QRectF(2, -18, 12, 9), 2, 2)

    # wheels
    p.setBrush(QColor("#10161d"))
    p.drawEllipse(QPointF(-19, 15), 8, 8)
    p.drawEllipse(QPointF(19, 15), 8, 8)
    p.setBrush(QColor("#c9d3de"))
    p.drawEllipse(QPointF(-19, 15), 3.2, 3.2)
    p.drawEllipse(QPointF(19, 15), 3.2, 3.2)
    p.restore()

    # lens rim
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor("#8fa0b3"), 3))
    p.drawEllipse(QPointF(cx, cy), 78, 78)

    p.end()
    return img


def main() -> None:
    import io

    app = QGuiApplication([])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    images = [draw(s) for s in SIZES]
    big = images[-1]
    preview = OUT.with_suffix(".png")
    big.save(str(preview))
    # Pillow writes a proper multi-resolution Windows icon.
    from PIL import Image

    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    big.save(buf, "PNG")
    pil = Image.open(io.BytesIO(bytes(buf.data())))
    buf.close()
    pil.save(str(OUT), format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes) and {preview}")
    del app


if __name__ == "__main__":
    main()
