"""Frameless transparent topmost subtitle overlay with dynamic multi-line history,
equal src/dst typography, drag & resize, and independent click-through lock button."""

from __future__ import annotations

from collections.abc import Callable
import ctypes
import sys

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.events import SubtitleEvent
from src.ui.icons import make_lock_icon

_EDGE_MARGIN = 10
_MAX_HISTORY_ENTRIES = 12


def _clamp_geometry_to_screens(geo: QRect) -> QRect:
    """Keep restored overlay geometry visible inside available screen bounds."""
    screens = QGuiApplication.screens()
    if not screens:
        return geo
    center = geo.center()
    target = QGuiApplication.primaryScreen()
    for sc in screens:
        if sc.availableGeometry().contains(center):
            target = sc
            break
    if target is None:
        return geo
    avail = target.availableGeometry()
    w = min(geo.width(), avail.width())
    h = min(geo.height(), avail.height())
    x = max(avail.left(), min(geo.x(), avail.right() - w))
    y = max(avail.top(), min(geo.y(), avail.bottom() - h))
    return QRect(x, y, w, h)


class SubtitleOverlay(QWidget):
    """Floating subtitle window that dynamically adapts visible line count to
    current window size, font size, and display mode."""

    def __init__(
        self,
        font_size: int = 22,
        bg_opacity: int = 145,
        click_through: bool = False,
        geometry: list[int] | None = None,
        auto_fade_sec: float = 0.0,
        display_mode: str = "both",
        on_geometry_changed: Callable[[list[int]], None] | None = None,
        on_lock_requested: Callable[[bool], None] | None = None,
        on_close_requested: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._bg_opacity = bg_opacity
        self._font_size = font_size
        self._click_through = click_through
        self._display_mode = display_mode if display_mode in ("both", "src", "dst") else "both"
        self._auto_fade_sec = max(0.0, float(auto_fade_sec))
        self._on_geometry_changed = on_geometry_changed
        self._on_lock_requested = on_lock_requested
        self._on_close_requested = on_close_requested
        self._src_color = "#E2E8F0"
        self._dst_color = "#FFFFFF"
        self._hovering = False
        self._listening = False
        self._pulse_phase = False

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(750)
        self._pulse_timer.timeout.connect(self._tick_pulse)

        self._drag_pos: QPoint | None = None
        self._resize_edges: Qt.Edge = Qt.Edge(0)
        self._resize_start_geo: QRect | None = None
        self._resize_start_pos: QPoint | None = None

        # 滚动历史列表：[(utt_id, src_text, dst_text, status), ...]（按时间从旧到新）
        self._entries: list[tuple[int, str, str, str]] = []
        self._idle_mode = True
        self._idle_src = "等待开始识别"
        self._idle_dst = "取消锁定后可拖动位置 / 拉边缘缩放"

        self._fade_timer = QTimer(self)
        self._fade_timer.setSingleShot(True)
        self._fade_timer.timeout.connect(self._clear_subtitle_text)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setMinimumSize(600, 84)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(24, 12, 24, 12)
        self._layout.setSpacing(3)
        self._layout.addStretch(1)

        # 预建可复用字幕槽位（从旧到新渲染，最新一句固定在最底部）
        self._slot_labels: list[QLabel] = []
        for _ in range(_MAX_HISTORY_ENTRIES * 2):
            lbl = QLabel("")
            lbl.setTextFormat(Qt.TextFormat.PlainText)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setWordWrap(True)
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            shadow = QGraphicsDropShadowEffect(lbl)
            shadow.setBlurRadius(8)
            shadow.setOffset(0, 1)
            shadow.setColor(QColor(0, 0, 0, 210))
            lbl.setGraphicsEffect(shadow)
            lbl.hide()
            self._layout.addWidget(lbl)
            self._slot_labels.append(lbl)

        # 兼容外部直接读取最新行的引用
        self.src_label = self._slot_labels[-2]
        self.dst_label = self._slot_labels[-1]

        # 右上角独立悬浮小锁按钮（独立窗口，即使主字幕窗开启鼠标穿透也可随时点击）
        self._lock_handle = QWidget(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self._lock_handle.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._lock_handle.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        h_lay = QHBoxLayout(self._lock_handle)
        h_lay.setContentsMargins(0, 0, 0, 0)
        h_lay.setSpacing(4)
        self.lock_btn = QPushButton("")
        self.lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_btn.setFixedSize(28, 24)
        self.lock_btn.setIconSize(QSize(14, 14))
        self.lock_btn.clicked.connect(self._toggle_lock_clicked)
        self.close_btn = QPushButton("×")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setFixedSize(26, 24)
        self.close_btn.setToolTip("隐藏悬浮字幕窗（识别与日志继续运行，可在控制面板重新开启）")
        self.close_btn.clicked.connect(self._close_overlay_clicked)
        h_lay.addWidget(self.lock_btn)
        h_lay.addWidget(self.close_btn)
        self._sync_lock_btn_style(click_through)

        if geometry and len(geometry) == 4:
            rect = QRect(
                int(geometry[0]),
                int(geometry[1]),
                max(600, int(geometry[2])),
                max(84, int(geometry[3])),
            )
            self.setGeometry(_clamp_geometry_to_screens(rect))
        else:
            self._position_bottom_center()
        self.set_click_through(click_through)
        self._update_minimum_size()
        self._render_entries()

    def _update_minimum_size(self) -> None:
        fm = QFontMetrics(self._main_font())
        lines = 2 if self._display_mode == "both" else 1
        min_h = max(72, fm.lineSpacing() * lines + 28)
        min_w = 600
        self.setMinimumSize(min_w, min_h)
        if self.width() < min_w or self.height() < min_h:
            self.resize(max(self.width(), min_w), max(self.height(), min_h))

    def _close_overlay_clicked(self) -> None:
        self.hide()
        if self._on_close_requested is not None:
            self._on_close_requested()

    def _toggle_lock_clicked(self) -> None:
        next_locked = not self._click_through
        if self._on_lock_requested is not None:
            self._on_lock_requested(next_locked)
        else:
            self.set_click_through(next_locked)

    def _sync_lock_btn_style(self, locked: bool) -> None:
        self.lock_btn.setText("")
        if locked:
            self.lock_btn.setIcon(make_lock_icon(True, "#FFFFFF", 14))
            self.lock_btn.setToolTip("已锁定鼠标穿透（点击解锁，或按 Ctrl+Shift+L）")
            self.lock_btn.setStyleSheet(
                "QPushButton {"
                "  background: rgba(15, 23, 42, 135);"
                "  border: 1px solid rgba(255, 255, 255, 45);"
                "  border-radius: 6px;"
                "  padding: 0px;"
                "}"
                "QPushButton:hover {"
                "  background: rgba(36, 89, 196, 225);"
                "  border-color: rgba(255, 255, 255, 90);"
                "}"
            )
            self._lock_handle.setWindowOpacity(0.80)
        else:
            self.lock_btn.setIcon(make_lock_icon(False, "#FFFFFF", 14))
            self.lock_btn.setToolTip("未锁定（可拖动/缩放），点击锁定并开启鼠标穿透")
            self.lock_btn.setStyleSheet(
                "QPushButton {"
                "  background: rgba(15, 23, 42, 120);"
                "  border: 1px solid rgba(255, 255, 255, 38);"
                "  border-radius: 6px;"
                "  padding: 0px;"
                "}"
                "QPushButton:hover {"
                "  background: rgba(36, 89, 196, 225);"
                "  border-color: rgba(255, 255, 255, 90);"
                "}"
            )
            self._lock_handle.setWindowOpacity(0.95)
        self.close_btn.setStyleSheet(
            "QPushButton {"
            "  background: rgba(15, 23, 42, 125);"
            "  border: 1px solid rgba(255, 255, 255, 38);"
            "  border-radius: 6px;"
            "  color: #FFFFFF;"
            "  font-size: 15px;"
            "  font-weight: 600;"
            "  padding-bottom: 2px;"
            "}"
            "QPushButton:hover {"
            "  background: rgba(185, 28, 28, 225);"
            "  border-color: rgba(255, 255, 255, 90);"
            "}"
        )
        self._lock_handle.adjustSize()

    def _tick_pulse(self) -> None:
        self._pulse_phase = not self._pulse_phase
        self.update()

    def reset_position(self) -> None:
        """Reset overlay back to the primary screen bottom-center."""
        self._position_bottom_center()
        self._reposition_lock_handle()
        if self._on_geometry_changed is not None:
            self._on_geometry_changed(self.get_geometry_list())

    def _update_shadow_strength(self) -> None:
        low_bg = self._bg_opacity < 76
        blur = 12 if low_bg else 8
        alpha = 245 if low_bg else 200
        for lbl in self._slot_labels:
            eff = lbl.graphicsEffect()
            if isinstance(eff, QGraphicsDropShadowEffect):
                eff.setBlurRadius(blur)
                eff.setColor(QColor(0, 0, 0, alpha))

    def _reposition_lock_handle(self) -> None:
        if not hasattr(self, "_lock_handle"):
            return
        self._lock_handle.adjustSize()
        bw = self._lock_handle.width()
        x = self.x() + self.width() - bw - 10
        y = self.y() + 8
        self._lock_handle.move(x, y)
        if self.isVisible():
            self._lock_handle.show()
            self._lock_handle.raise_()

    def _position_bottom_center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            self.resize(860, 156)
            return
        geo = screen.availableGeometry()
        width = min(920, int(geo.width() * 0.70))
        height = 156
        x = geo.x() + (geo.width() - width) // 2
        y = geo.y() + geo.height() - height - 48
        self.setGeometry(x, y, width, height)

    def _main_font(self) -> QFont:
        f = QFont("Microsoft YaHei UI", self._font_size)
        f.setBold(True)
        return f

    def _render_entries(self) -> None:
        """Compute exact visible lines from current window height, font size, and mode."""
        main_font = self._main_font()
        fm = QFontMetrics(main_font)
        # 同时考虑宽度导致的自动换行（留出左右边距及右上角小锁按钮空间）
        avail_w = max(100, self.width() - 58)
        avail_h = max(fm.lineSpacing(), self.height() - 26)
        spacing = 2

        if self._idle_mode:
            lines_to_show: list[tuple[str, int, str]] = []
            if self._idle_src:
                lines_to_show.append((self._idle_src, 0, self._src_color))
            if self._idle_dst:
                lines_to_show.append((self._idle_dst, 0, self._dst_color))
        else:
            # 从最新一条往旧的回溯，按真实换行高度装填，并赋予逐级淡出层级
            selected_blocks: list[list[tuple[str, int, str]]] = []
            used_h = 0
            show_src = self._display_mode in ("both", "src")
            show_dst = self._display_mode in ("both", "dst")

            for idx in range(len(self._entries) - 1, -1, -1):
                _, src_text, dst_text, status = self._entries[idx]
                age = (len(self._entries) - 1) - idx
                block_lines: list[tuple[str, int, str]] = []
                if show_src and src_text:
                    block_lines.append((src_text, age, self._src_color))
                if show_dst:
                    if dst_text:
                        block_lines.append((dst_text, age, self._dst_color))
                    elif status == "translating" and age == 0:
                        block_lines.append(("翻译中...", 0, self._dst_color))
                if not block_lines:
                    continue

                block_h = 0
                for text, _, _ in block_lines:
                    rect = fm.boundingRect(
                        QRect(0, 0, avail_w, 10000),
                        Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                        text,
                    )
                    block_h += max(fm.lineSpacing(), rect.height()) + spacing

                # 至少保证最新一句完整显示，其余历史行按剩余高度自动填充
                if selected_blocks and (used_h + block_h > avail_h):
                    break
                selected_blocks.append(block_lines)
                used_h += block_h + (4 if len(selected_blocks) > 1 else 0)

            selected_blocks.reverse()
            lines_to_show = [pair for blk in selected_blocks for pair in blk]

        # 截断超出槽位上限的极旧行
        if len(lines_to_show) > len(self._slot_labels):
            lines_to_show = lines_to_show[-len(self._slot_labels) :]

        # 底部对齐填入槽位（历史行逐级淡出：100% -> 68% -> 45% -> 30%）
        for lbl in self._slot_labels:
            lbl.hide()
            lbl.setText("")

        fade_steps = (255, 173, 115, 76)
        offset = len(self._slot_labels) - len(lines_to_show)
        for i, (text, age, role_color) in enumerate(lines_to_show):
            lbl = self._slot_labels[offset + i]
            lbl.setFont(main_font)
            qc = QColor(role_color)
            qc.setAlpha(fade_steps[min(age, len(fade_steps) - 1)])
            color_css = f"rgba({qc.red()}, {qc.green()}, {qc.blue()}, {qc.alpha()})"
            lbl.setStyleSheet(f"color: {color_css}; background: transparent;")
            lbl.setText(text)
            lbl.show()

        # 同步兼容属性
        if self._idle_mode:
            self.src_label = self._slot_labels[-2] if len(lines_to_show) >= 2 else self._slot_labels[-1]
            self.dst_label = self._slot_labels[-1]
        else:
            self.src_label = self._slot_labels[-2]
            self.dst_label = self._slot_labels[-1]

    def set_font_size(self, size: int) -> None:
        self._font_size = max(10, int(size))
        self._update_minimum_size()
        self._render_entries()

    def set_bg_opacity(self, opacity: int) -> None:
        self._bg_opacity = max(0, min(255, opacity))
        self._update_shadow_strength()
        self.update()

    def set_colors(self, src_color: str, dst_color: str) -> None:
        self._src_color = src_color or "#E2E8F0"
        self._dst_color = dst_color or "#FFFFFF"
        self._render_entries()

    def set_display_mode(self, mode: str) -> None:
        self._display_mode = mode if mode in ("both", "src", "dst") else "both"
        self._update_minimum_size()
        self._render_entries()

    def get_geometry_list(self) -> list[int]:
        g = self.geometry()
        return [g.x(), g.y(), g.width(), g.height()]

    def set_auto_fade_sec(self, sec: float) -> None:
        self._auto_fade_sec = max(0.0, float(sec))
        if self._auto_fade_sec <= 0:
            self._fade_timer.stop()

    def set_idle_message(self, src_text: str, dst_text: str = "") -> None:
        self._fade_timer.stop()
        self._entries.clear()
        self._idle_mode = True
        self._idle_src = src_text
        self._idle_dst = dst_text
        self._listening = "等待电脑音频" in src_text
        if self._listening:
            self._pulse_phase = False
            self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
        self._render_entries()
        self.update()

    def _clear_subtitle_text(self) -> None:
        self._entries.clear()
        self._render_entries()

    def set_click_through(self, enabled: bool) -> None:
        self._click_through = enabled
        self._drag_pos = None
        self._resize_edges = Qt.Edge(0)
        self.unsetCursor()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, enabled)
        if hasattr(self, "_lock_handle"):
            self._sync_lock_btn_style(enabled)
            self._reposition_lock_handle()
            if self.isVisible():
                self._lock_handle.show()
                self._lock_handle.raise_()
        if sys.platform == "win32":
            hwnd = int(self.winId())
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_LAYERED = 0x00080000
            user32 = ctypes.windll.user32
            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if enabled:
                ex_style |= WS_EX_TRANSPARENT | WS_EX_LAYERED
            else:
                ex_style &= ~WS_EX_TRANSPARENT
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
        self.update()

    def update_subtitle(self, event: SubtitleEvent) -> None:
        self._fade_timer.stop()
        self._idle_mode = False
        if self._listening:
            self._listening = False
            self._pulse_timer.stop()

        if event.status == "error":
            dst_text = f"[翻译失败] {event.error[:60]}"
        else:
            dst_text = event.translated

        # 按 utt_id 原地更新或追加新句（保留最近 N 条供窗口动态上滑显示）
        updated = False
        for i in range(len(self._entries) - 1, -1, -1):
            if self._entries[i][0] == event.utt_id:
                self._entries[i] = (event.utt_id, event.text, dst_text, event.status)
                updated = True
                break
        if not updated:
            self._entries.append((event.utt_id, event.text, dst_text, event.status))
            self._entries.sort(key=lambda item: item[0])
            if len(self._entries) > _MAX_HISTORY_ENTRIES:
                self._entries = self._entries[-_MAX_HISTORY_ENTRIES:]

        self._render_entries()

        if event.status in ("final", "error") and self._auto_fade_sec > 0:
            self._fade_timer.start(int(self._auto_fade_sec * 1000))

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._reposition_lock_handle()
        self._lock_handle.show()
        self._lock_handle.raise_()

    def hideEvent(self, event) -> None:  # noqa: N802
        if hasattr(self, "_lock_handle"):
            self._lock_handle.hide()
        super().hideEvent(event)

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self._reposition_lock_handle()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._reposition_lock_handle()
        self._render_entries()

    def closeEvent(self, event) -> None:  # noqa: N802
        if hasattr(self, "_lock_handle"):
            self._lock_handle.close()
        super().closeEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovering = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovering = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)

        if self._bg_opacity > 0:
            grad = QLinearGradient(0, 0, 0, self.height())
            grad.setColorAt(0.0, QColor(22, 32, 51, self._bg_opacity))
            grad.setColorAt(1.0, QColor(15, 23, 42, self._bg_opacity))
            painter.fillPath(path, grad)
            # 极细冷白内高光描边，消除平板黑灰块感
            painter.setPen(QPen(QColor(255, 255, 255, min(32, int(self._bg_opacity * 0.20))), 1.0))
            painter.drawPath(path)

        # 监听等待音频时，左上角缓慢呼吸的铜色状态点
        if self._listening:
            painter.save()
            dot_alpha = 135 if self._pulse_phase else 255
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(217, 119, 6, dot_alpha))
            painter.drawEllipse(QPoint(16, 16), 4, 4)
            painter.restore()

        if not self._click_through:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen = QPen(QColor(255, 255, 255, 58), 1.0, Qt.PenStyle.SolidLine)
            painter.setPen(pen)
            painter.drawPath(path)

            if self._hovering or self._resize_edges:
                grip_pen = QPen(QColor(255, 255, 255, 160), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                painter.setPen(grip_pen)
                painter.drawArc(self.width() - 18, self.height() - 18, 12, 12, 270 * 16, 90 * 16)

    def _hit_edges(self, pos: QPoint) -> Qt.Edge:
        edges = Qt.Edge(0)
        if pos.x() <= _EDGE_MARGIN:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= self.width() - _EDGE_MARGIN:
            edges |= Qt.Edge.RightEdge
        if pos.y() <= _EDGE_MARGIN:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= self.height() - _EDGE_MARGIN:
            edges |= Qt.Edge.BottomEdge
        return edges

    def _update_cursor(self, edges: Qt.Edge) -> None:
        if edges in (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
        ):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edges in (
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
        ):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.setCursor(Qt.CursorShape.SizeAllCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._click_through or event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position().toPoint()
        edges = self._hit_edges(pos)
        if edges:
            self._resize_edges = edges
            self._resize_start_geo = self.geometry()
            self._resize_start_pos = event.globalPosition().toPoint()
        else:
            self._resize_edges = Qt.Edge(0)
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._click_through:
            return
        global_pos = event.globalPosition().toPoint()

        if self._resize_edges and self._resize_start_geo and self._resize_start_pos:
            delta = global_pos - self._resize_start_pos
            geo = QRect(self._resize_start_geo)
            min_w, min_h = self.minimumWidth(), self.minimumHeight()

            if self._resize_edges & Qt.Edge.LeftEdge:
                new_left = min(geo.right() - min_w, geo.left() + delta.x())
                geo.setLeft(new_left)
            elif self._resize_edges & Qt.Edge.RightEdge:
                geo.setRight(max(geo.left() + min_w, geo.right() + delta.x()))

            if self._resize_edges & Qt.Edge.TopEdge:
                new_top = min(geo.bottom() - min_h, geo.top() + delta.y())
                geo.setTop(new_top)
            elif self._resize_edges & Qt.Edge.BottomEdge:
                geo.setBottom(max(geo.top() + min_h, geo.bottom() + delta.y()))

            self.setGeometry(geo)
            return

        if self._drag_pos is not None:
            self.move(global_pos - self._drag_pos)
            return

        self._update_cursor(self._hit_edges(event.position().toPoint()))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        moved_or_resized = self._drag_pos is not None or bool(self._resize_edges)
        self._drag_pos = None
        self._resize_edges = Qt.Edge(0)
        self._resize_start_geo = None
        self._resize_start_pos = None
        if moved_or_resized and self._on_geometry_changed is not None:
            self._on_geometry_changed(self.get_geometry_list())
