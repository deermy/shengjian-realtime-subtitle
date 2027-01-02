"""Unified 2x HiDPI QPainter linear icons and tiny PNG assets for QSS controls."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _save_check_png(path: Path) -> None:
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("#FFFFFF"), 4.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    path_shape = QPainterPath()
    path_shape.moveTo(QPointF(7.0, 17.0))
    path_shape.lineTo(QPointF(13.0, 23.0))
    path_shape.lineTo(QPointF(25.0, 9.6))
    p.drawPath(path_shape)
    p.end()
    pm.save(str(path), "PNG")


def _save_chevron_down_png(path: Path) -> None:
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("#64748B"), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    path_shape = QPainterPath()
    path_shape.moveTo(QPointF(8.4, 12.4))
    path_shape.lineTo(QPointF(16.0, 20.0))
    path_shape.lineTo(QPointF(23.6, 12.4))
    p.drawPath(path_shape)
    p.end()
    pm.save(str(path), "PNG")


def ensure_qss_icons() -> tuple[str, str]:
    """Write crisp 2x PNG checkbox & combo chevron icons once and return forward-slash paths."""
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    check_path = ASSETS_DIR / "check.png"
    chev_path = ASSETS_DIR / "chevron_down.png"
    if not check_path.exists():
        _save_check_png(check_path)
    if not chev_path.exists():
        _save_chevron_down_png(chev_path)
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


def make_win_icon(kind: str, color: str = "#475569", size: int = 12) -> QIcon:
    """Uniform 2x HiDPI window control glyphs ('min', 'max', 'close')."""
    pm, p, px = _canvas(size)
    pen = QPen(QColor(color), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "min":
        p.drawLine(QPointF(px * 0.16, px * 0.52), QPointF(px * 0.84, px * 0.52))
    elif kind == "max":
        p.drawRoundedRect(int(px * 0.18), int(px * 0.18), int(px * 0.64), int(px * 0.64), 3.0, 3.0)
    elif kind == "close":
        p.drawLine(QPointF(px * 0.20, px * 0.20), QPointF(px * 0.80, px * 0.80))
        p.drawLine(QPointF(px * 0.80, px * 0.20), QPointF(px * 0.20, px * 0.80))
    return _finish(pm, p)
