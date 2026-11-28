"""Icona dell'applicazione disegnata a runtime (nessun file binario necessario).

ShioriShift: un libro aperto con un segnalibro (shiori, 栞). La pagina sinistra ha il testo in
colonne verticali come la scrittura giapponese, quella destra in righe orizzontali: il passaggio
(shift) da una lingua all'altra.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

_cache: QIcon | None = None


def render_icon(size: int = 256) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size
    grad = QLinearGradient(0, 0, s, s)
    grad.setColorAt(0, QColor("#8f81ff"))
    grad.setColorAt(1, QColor("#4c3dd0"))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(s * 0.04, s * 0.04, s * 0.92, s * 0.92), s * 0.22, s * 0.22)

    # libro aperto
    p.setBrush(QColor(255, 255, 255, 240))
    left = QPainterPath()
    left.moveTo(QPointF(s * 0.16, s * 0.31))
    left.cubicTo(QPointF(s * 0.30, s * 0.26), QPointF(s * 0.42, s * 0.28), QPointF(s * 0.49, s * 0.34))
    left.lineTo(QPointF(s * 0.49, s * 0.77))
    left.cubicTo(QPointF(s * 0.42, s * 0.71), QPointF(s * 0.30, s * 0.69), QPointF(s * 0.16, s * 0.74))
    left.closeSubpath()
    right = QPainterPath()
    right.moveTo(QPointF(s * 0.84, s * 0.31))
    right.cubicTo(QPointF(s * 0.70, s * 0.26), QPointF(s * 0.58, s * 0.28), QPointF(s * 0.51, s * 0.34))
    right.lineTo(QPointF(s * 0.51, s * 0.77))
    right.cubicTo(QPointF(s * 0.58, s * 0.71), QPointF(s * 0.70, s * 0.69), QPointF(s * 0.84, s * 0.74))
    right.closeSubpath()
    p.drawPath(left)
    p.drawPath(right)

    ink = QColor("#6a5cf0")
    pen = QPen(ink, max(1.0, s * 0.024), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    # pagina sinistra: colonne verticali (scrittura giapponese, da destra a sinistra)
    for i, (x, top, bottom) in enumerate(((0.41, 0.37, 0.63), (0.33, 0.35, 0.60), (0.25, 0.36, 0.53))):
        p.drawLine(QPointF(s * x, s * top), QPointF(s * x, s * bottom))
    # pagina destra: righe orizzontali (scrittura occidentale)
    for i in range(3):
        y = s * (0.43 + i * 0.09)
        end = 0.71 if i < 2 else 0.64
        p.drawLine(QPointF(s * 0.58, y - s * 0.012), QPointF(s * end, y))

    # segnalibro (shiori): nastro che scende dal bordo superiore della pagina destra
    p.setPen(Qt.PenStyle.NoPen)
    ribbon = QLinearGradient(0, s * 0.18, 0, s * 0.86)
    ribbon.setColorAt(0, QColor("#ff9ab0"))
    ribbon.setColorAt(1, QColor("#ff5c86"))
    p.setBrush(ribbon)
    x0, x1 = s * 0.735, s * 0.805
    tail = QPainterPath()
    tail.moveTo(QPointF(x0, s * 0.18))
    tail.lineTo(QPointF(x1, s * 0.18))
    tail.lineTo(QPointF(x1, s * 0.86))
    tail.lineTo(QPointF((x0 + x1) / 2, s * 0.815))
    tail.lineTo(QPointF(x0, s * 0.86))
    tail.closeSubpath()
    p.drawPath(tail)
    p.end()
    return pix


def app_icon() -> QIcon:
    global _cache
    if _cache is None:
        _cache = QIcon()
        for size in (16, 24, 32, 48, 64, 128, 256):
            _cache.addPixmap(render_icon(size))
    return _cache
