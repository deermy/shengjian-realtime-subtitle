"""Unified 2x HiDPI QPainter linear icons and tiny SVG assets for QSS controls."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

_CHECK_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none">
  <path d="M3.5 8.5L6.5 11.5L12.5 4.8" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""

_CHEVRON_DOWN_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none">
  <path d="M4.2 6.2L8 10L11.8 6.2" stroke="#64748B" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""


def ensure_qss_svgs() -> tuple[str, str]:
    """Write crisp checkbox & combo chevron SVGs once and return forward-slash paths."""
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    check_path = ASSETS_DIR / "check.svg"
    chev_path = ASSETS_DIR / "chevron_down.svg"
    if not check_path.exists():
        check_path.write_text(_CHECK_SVG, encoding="utf-8")
    if not chev_path.exists():
        chev_path.write_text(_CHEVRON_DOWN_SVG, encoding="utf-8")
    return check_path.as_posix(), chev_path.as_posix()


def _canvas(size: int) -> tuple[QPixmap, QPainter, int]:
    scale = 2
    px = size * scale
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return pm, p, px


def _finish(pm: QPixmap, p: QPainter, scale: int = 2) -> QIcon:
    p.end()
    pm.setDevicePixelRatio(scale)
    return QIcon(pm)


def make_brand_pixmap(size: int = 24) -> QPixmap:
    """Simplified ink-blue rounded-square sound-wave brand mark echoing app.png."""
    pm, p, px = _canvas(size)
    grad = QLinearGradient(0, 0, px, px)
    grad.setColorAt(0.0, QColor("#2F5BE0"))
    grad.setColorAt(1.0, QColor("#1E3A8A"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(0, 0, px, px, px * 0.24, px * 0.24)

    # 3 subtle sky-white sound-wave bars + mini subtitle pill
    p.setBrush(QColor("#93C5FD"))
    p.drawRoundedRect(int(px * 0.17), int(px * 0.34), int(px * 0.10), int(px * 0.28), 3, 3)
    p.drawRoundedRect(int(px * 0.32), int(px * 0.20), int(px * 0.10), int(px * 0.50), 3, 3)
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(int(px * 0.44), int(px * 0.46), int(px * 0.40), int(px * 0.32), 4, 4)
    p.setBrush(QColor("#2459C4"))
    p.drawRoundedRect(int(px * 0.51), int(px * 0.55), int(px * 0.26), int(px * 0.055), 2, 2)
    p.drawRoundedRect(int(px * 0.51), int(px * 0.65), int(px * 0.17), int(px * 0.055), 2, 2)
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def make_lock_icon(locked: bool, color: str = "#FFFFFF", size: int = 16) -> QIcon:
    pm, p, px = _canvas(size)
    pen = QPen(QColor(color), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    body_rect = QRect(int(px * 0.22), int(px * 0.46), int(px * 0.56), int(px * 0.40))
    p.drawRoundedRect(body_rect, 4.0, 4.0)

    path = QPainterPath()
    if locked:
        path.moveTo(px * 0.34, px * 0.46)
        path.lineTo(px * 0.34, px * 0.32)
        path.arcTo(px * 0.34, px * 0.16, px * 0.32, px * 0.32, 180, -180)
        path.lineTo(px * 0.66, px * 0.46)
    else:
        path.moveTo(px * 0.34, px * 0.46)
        path.lineTo(px * 0.34, px * 0.28)
        path.arcTo(px * 0.34, px * 0.12, px * 0.32, px * 0.32, 180, -155)
    p.drawPath(path)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPoint(int(px * 0.50), int(px * 0.66)), 2.1, 2.1)
    return _finish(pm, p)


def make_eye_icon(visible: bool, color: str = "#475569", size: int = 16) -> QIcon:
    pm, p, px = _canvas(size)
    pen = QPen(QColor(color), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    path.moveTo(px * 0.12, px * 0.50)
    path.quadTo(px * 0.50, px * 0.14, px * 0.88, px * 0.50)
    path.quadTo(px * 0.50, px * 0.86, px * 0.12, px * 0.50)
    p.drawPath(path)

    p.drawEllipse(QPoint(int(px * 0.50), int(px * 0.50)), px * 0.14, px * 0.14)
    if not visible:
        p.drawLine(int(px * 0.20), int(px * 0.80), int(px * 0.80), int(px * 0.20))
    return _finish(pm, p)


def make_play_icon(color: str = "#FFFFFF", size: int = 15) -> QIcon:
    pm, p, px = _canvas(size)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    path = QPainterPath()
    path.moveTo(px * 0.28, px * 0.20)
    path.lineTo(px * 0.82, px * 0.50)
    path.lineTo(px * 0.28, px * 0.80)
    path.closeSubpath()
    p.drawPath(path)
    return _finish(pm, p)


def make_stop_icon(color: str = "#FFFFFF", size: int = 15) -> QIcon:
    pm, p, px = _canvas(size)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(int(px * 0.24), int(px * 0.24), int(px * 0.52), int(px * 0.52), 4.0, 4.0)
    return _finish(pm, p)


def make_export_icon(color: str = "#334155", size: int = 15) -> QIcon:
    pm, p, px = _canvas(size)
    pen = QPen(QColor(color), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(int(px * 0.50), int(px * 0.18), int(px * 0.50), int(px * 0.62))
    p.drawLine(int(px * 0.34), int(px * 0.46), int(px * 0.50), int(px * 0.62))
    p.drawLine(int(px * 0.66), int(px * 0.46), int(px * 0.50), int(px * 0.62))
    path = QPainterPath()
    path.moveTo(px * 0.20, px * 0.62)
    path.lineTo(px * 0.20, px * 0.82)
    path.lineTo(px * 0.80, px * 0.82)
    path.lineTo(px * 0.80, px * 0.62)
    p.drawPath(path)
    return _finish(pm, p)


def make_refresh_icon(color: str = "#475569", size: int = 14) -> QIcon:
    pm, p, px = _canvas(size)
    pen = QPen(QColor(color), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.arcMoveTo(px * 0.20, px * 0.20, px * 0.60, px * 0.60, 40)
    path.arcTo(px * 0.20, px * 0.20, px * 0.60, px * 0.60, 40, 290)
    p.drawPath(path)
    p.drawLine(int(px * 0.72), int(px * 0.18), int(px * 0.74), int(px * 0.36))
    p.drawLine(int(px * 0.56), int(px * 0.36), int(px * 0.74), int(px * 0.36))
    return _finish(pm, p)
