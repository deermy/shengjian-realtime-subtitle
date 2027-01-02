"""Compact control panel for profile switching, API settings, audio source & SRT export."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import sys
import threading
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.audio.processes import list_visible_apps
from src.core.events import AppProfile, SubtitleEvent, write_json_atomic
from src.core.pipeline import SubtitlePipeline
from src.core.secrets import delete_api_key, get_api_key, save_api_key
from src.translate.downloader import (
    MODEL_CATALOG,
    asr_models_status,
    download_asr_models,
    download_gguf_model,
    download_llama_server,
)
from src.translate.llm_client import OpenAICompatTranslator, fetch_models
from src.translate.local_server import LocalLLMManager, discover_gguf_models
from src.ui.icons import (
    make_brand_pixmap,
    make_export_icon,
    make_eye_icon as _make_eye_icon,
    make_play_icon,
    make_refresh_icon,
    make_stop_icon,
    make_win_icon,
)
from src.ui.overlay import SubtitleOverlay
from src.ui.theme import PANEL_QSS

_HOTKEY_ID_TOGGLE_LOCK = 0x5354
_WM_HOTKEY = 0x0312
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_VK_L = 0x4C


def _mask_api_key(key: str) -> str:
    """Mask the middle of an API key while keeping short prefix/suffix visible."""
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 4:
        return "•" * len(k)
    if len(k) <= 8:
        return f"{k[:2]}{'•' * (len(k) - 4)}{k[-2:]}"
    mid = min(12, max(6, len(k) - 8))
    return f"{k[:4]}{'•' * mid}{k[-4:]}"


class _GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Listens for Win32 WM_HOTKEY messages (Ctrl+Shift+L)."""

    def __init__(self, on_toggle_lock) -> None:
        super().__init__()
        self._on_toggle_lock = on_toggle_lock

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if sys.platform != "win32" or event_type not in (b"windows_generic_MSG", "windows_generic_MSG"):
            return False, 0
        try:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and msg.wParam == _HOTKEY_ID_TOGGLE_LOCK:
                self._on_toggle_lock()
                return True, 0
        except Exception:
            pass
        return False, 0


class _EdgeResizeFilter(QObject):
    """Enables native 8-way edge/corner resizing for a frameless QMainWindow."""

    _MARGIN = 6

    def __init__(self, win: QMainWindow) -> None:
        super().__init__(win)
        self._win = win
        self._has_resize_cursor = False

    def _hit_edges(self, global_pos) -> Qt.Edge:
        if self._win.isMaximized() or self._win.isFullScreen():
            return Qt.Edge(0)
        pos = self._win.mapFromGlobal(global_pos)
        w = self._win.width()
        h = self._win.height()
        m = self._MARGIN
        if pos.x() < -2 or pos.x() > w + 2 or pos.y() < -2 or pos.y() > h + 2:
            return Qt.Edge(0)
        edges = Qt.Edge(0)
        if pos.x() <= m:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= w - m:
            edges |= Qt.Edge.RightEdge
        if pos.y() <= m:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= h - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for(edges: Qt.Edge):
        if edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeFDiagCursor
        if edges in (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeBDiagCursor
        if edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        return None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        etype = event.type()
        if etype == QEvent.Type.MouseMove:
            if event.buttons() != Qt.MouseButton.NoButton:
                return False
            if not obj.isWidgetType() or obj.window() is not self._win:
                return False
            edges = self._hit_edges(event.globalPosition().toPoint())
            if not edges:
                if self._has_resize_cursor:
                    self._win.unsetCursor()
                    self._has_resize_cursor = False
                return False
            cur = self._cursor_for(edges)
            if cur is not None:
                self._win.setCursor(cur)
                self._has_resize_cursor = True
        elif etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if not obj.isWidgetType() or obj.window() is not self._win:
                return False
            edges = self._hit_edges(event.globalPosition().toPoint())
            if edges:
                handle = self._win.windowHandle()
                if handle is not None and hasattr(handle, "startSystemResize"):
                    handle.startSystemResize(edges)
                    return True
        return False


class _DragHeader(QWidget):
    """Frameless title bar supporting native window dragging and double-click maximize."""

    def __init__(self, parent_window: QMainWindow) -> None:
        super().__init__(parent_window)
        self._win = parent_window
        self._drag_offset = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._win.windowHandle()
            if handle is not None and hasattr(handle, "startSystemMove"):
                if handle.startSystemMove():
                    event.accept()
                    return
            self._drag_offset = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._win.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._win.isMaximized():
                self._win.showNormal()
            else:
                self._win.showMaximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ControlPanel(QMainWindow):
    subtitle_signal = Signal(object)
    status_signal = Signal(str)
    api_test_signal = Signal(bool, str)
    model_list_signal = Signal(bool, object)
    local_llm_signal = Signal(bool, str)
    pipeline_stopped_signal = Signal()
    dl_progress_signal = Signal(int, int, str)
    dl_done_signal = Signal(bool, str, str)

    def __init__(
        self,
        config: dict,
        local_config_path: Path,
        profiles: dict[str, AppProfile],
        active_profile: AppProfile,
        translator: OpenAICompatTranslator,
        overlay: SubtitleOverlay,
    ) -> None:
        super().__init__()
        self.config = config
        self.local_config_path = local_config_path
        self.profiles = profiles
        self.active_profile = active_profile
        self.translator = translator
        self.overlay = overlay

        self.pipeline = SubtitlePipeline(
            config=config,
            profile=active_profile,
            translator=translator,
            on_subtitle=lambda ev: self.subtitle_signal.emit(ev),
            on_status=lambda msg: self.status_signal.emit(msg),
        )

        self.root_dir = local_config_path.parent.parent
        self.local_llm = LocalLLMManager(
            root_dir=self.root_dir,
            on_status=lambda msg: self.status_signal.emit(msg),
        )
        self._backend_gen = 0
        self._dl_cancel = threading.Event()
        self._dl_busy = False

        self.setWindowTitle("声笺 · 实时多语种字幕")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        icon_path = Path(__file__).resolve().parent / "app.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(620, 620)
        self.setMinimumSize(540, 520)
        self.setStyleSheet(PANEL_QSS)

        self.subtitle_signal.connect(self._on_subtitle)
        self.status_signal.connect(self._append_log)
        self.api_test_signal.connect(self._on_api_test_done)
        self.model_list_signal.connect(self._on_models_fetched)
        self.local_llm_signal.connect(self._on_local_llm_done)
        self.pipeline_stopped_signal.connect(self._on_pipeline_stopped)
        self.dl_progress_signal.connect(self._on_dl_progress)
        self.dl_done_signal.connect(self._on_dl_done)

        self._build_ui()
        self._edge_resize_filter = _EdgeResizeFilter(self)
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self._edge_resize_filter)
        self.overlay._on_geometry_changed = lambda _geo: self._save_ui_prefs()
        self.overlay._on_lock_requested = lambda locked: self.click_through_cb.setChecked(locked)
        self.overlay._on_close_requested = self._on_overlay_closed_by_user
        self._apply_profile_style(active_profile, apply_font=False)
        self._refresh_apps()
        self._hotkey_filter = None
        self._register_global_hotkey()
        key_source = config.get("_api_key_source", "未设置")
        self._append_log(
            f"当前接口: {config['api']['base_url']} | 模型: {config['api']['model']} | Key 来源: {key_source}"
        )
        # 若本地配置启用了本地模型，启动时自动拉起服务并切换 translator，保持状态机一致
        if bool(self.config.get("local_llm", {}).get("enabled", False)):
            self._start_local_llm()
        # 首次运行时若缺少离线语音识别模型，自动切换到模型页并开始下载
        QTimer.singleShot(300, self._maybe_auto_download_asr)

    def _register_global_hotkey(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            ok = ctypes.windll.user32.RegisterHotKey(
                hwnd, _HOTKEY_ID_TOGGLE_LOCK, _MOD_CONTROL | _MOD_SHIFT, _VK_L
            )
            if ok:
                self._hotkey_filter = _GlobalHotkeyFilter(self._toggle_click_through_hotkey)
                app = QApplication.instance()
                if app is not None:
                    app.installNativeEventFilter(self._hotkey_filter)
                self._append_log("已注册全局快捷键: Ctrl+Shift+L（切换字幕锁定 / 鼠标穿透）")
        except Exception:
            pass

    def _unregister_global_hotkey(self) -> None:
        if sys.platform != "win32":
            return
        try:
            app = QApplication.instance()
            if app is not None and self._hotkey_filter is not None:
                app.removeNativeEventFilter(self._hotkey_filter)
            ctypes.windll.user32.UnregisterHotKey(int(self.winId()), _HOTKEY_ID_TOGGLE_LOCK)
        except Exception:
            pass

    def _toggle_click_through_hotkey(self) -> None:
        self.click_through_cb.setChecked(not self.click_through_cb.isChecked())

    def _save_ui_prefs(self) -> None:
        local_data: dict = {}
        if self.local_config_path.exists():
            try:
                local_data = json.loads(self.local_config_path.read_text(encoding="utf-8"))
            except Exception:
                local_data = {}
        ui_data = local_data.setdefault("ui", {})
        ui_data["font_size"] = int(self.font_slider.value())
        ui_data["bg_opacity"] = int(self.opacity_slider.value())
        ui_data["click_through"] = bool(self.click_through_cb.isChecked())
        ui_data["active_profile"] = str(self.profile_combo.currentData() or self.active_profile.id)
        ui_data["src_lang"] = str(self.src_lang_combo.currentData() or self.active_profile.src_lang)
        ui_data["dst_lang"] = str(self.dst_lang_combo.currentData() or self.active_profile.dst_lang)
        ui_data["auto_fade_sec"] = 8.0 if self.auto_fade_cb.isChecked() else 0.0
        ui_data["display_mode"] = str(self.display_mode_combo.currentData() or "both")
        ui_data["overlay_geometry"] = self.overlay.get_geometry_list()
        self.config.setdefault("ui", {}).update(ui_data)
        try:
            write_json_atomic(self.local_config_path, local_data)
        except Exception:
            pass

    def _build_ui(self) -> None:
        container = QWidget()
        container.setObjectName("windowShell")
        container.setStyleSheet(
            "QWidget#windowShell { background: #F4F6FA; border: 1px solid #CBD5E1; border-radius: 12px; }"
            "QWidget#headerBar { background: #FFFFFF; border-top-left-radius: 11px; border-top-right-radius: 11px; border-bottom: 1px solid #EEF2F7; }"
            "QWidget#bottomBar { background: #FFFFFF; border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; border-top: 1px solid #E2E8F0; }"
        )
        outer = QVBoxLayout(container)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        # Frameless header bar (replaces native OS title bar — draggable + window buttons)
        header = _DragHeader(self)
        header.setObjectName("headerBar")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(16, 10, 8, 10)
        h_layout.setSpacing(10)

        brand_icon = QLabel()
        app_png = Path(__file__).resolve().parent / "app.png"
        if app_png.exists():
            pm = QPixmap(str(app_png)).scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            pm.setDevicePixelRatio(2.0)
            brand_icon.setPixmap(pm)
        else:
            brand_icon.setPixmap(make_brand_pixmap(24))
        brand_icon.setFixedSize(24, 24)
        h_layout.addWidget(brand_icon)

        title = QLabel("声笺")
        title.setObjectName("appTitle")
        subtitle = QLabel("实时多语种字幕")
        subtitle.setObjectName("appSubtitle")
        h_layout.addWidget(title)
        h_layout.addWidget(subtitle)
        h_layout.addStretch(1)

        pill_wrap = QFrame()
        pill_lay = QHBoxLayout(pill_wrap)
        pill_lay.setContentsMargins(0, 0, 0, 0)
        pill_lay.setSpacing(6)
        self._status_dot = QLabel()
        self._status_dot.setObjectName("statusDot")
        self._status_dot.setFixedSize(8, 8)
        self.status_pill = QLabel("待机")
        self.status_pill.setObjectName("statusPill")
        pill_lay.addWidget(self._status_dot)
        pill_lay.addWidget(self.status_pill)
        h_layout.addWidget(pill_wrap)
        h_layout.addSpacing(8)

        _win_btn_qss = (
            "QPushButton { background: transparent; border: none; border-radius: 6px; "
            "padding: 0px; margin: 0px; min-height: 0px; min-width: 0px; }"
            "QPushButton:hover { background: #E2E8F0; }"
        )
        _close_btn_qss = (
            "QPushButton { background: transparent; border: none; border-radius: 6px; "
            "padding: 0px; margin: 0px; min-height: 0px; min-width: 0px; }"
            "QPushButton:hover { background: #DC2626; }"
        )
        btn_min = QPushButton("")
        btn_min.setIcon(make_win_icon("min", "#475569", 12))
        btn_min.setIconSize(QSize(12, 12))
        btn_min.setFixedSize(34, 28)
        btn_min.setStyleSheet(_win_btn_qss)
        btn_min.setToolTip("最小化")
        btn_min.clicked.connect(self.showMinimized)

        btn_max = QPushButton("")
        btn_max.setIcon(make_win_icon("max", "#475569", 12))
        btn_max.setIconSize(QSize(12, 12))
        btn_max.setFixedSize(34, 28)
        btn_max.setStyleSheet(_win_btn_qss)
        btn_max.setToolTip("最大化 / 还原")
        btn_max.clicked.connect(lambda: self.showNormal() if self.isMaximized() else self.showMaximized())

        btn_close = QPushButton("")
        btn_close.setIcon(make_win_icon("close", "#475569", 12))
        btn_close.setIconSize(QSize(12, 12))
        btn_close.setFixedSize(34, 28)
        btn_close.setStyleSheet(_close_btn_qss)
        btn_close.setToolTip("关闭")
        btn_close.enterEvent = lambda e, b=btn_close: (b.setIcon(make_win_icon("close", "#FFFFFF", 12)), QPushButton.enterEvent(b, e))[1]
        btn_close.leaveEvent = lambda e, b=btn_close: (b.setIcon(make_win_icon("close", "#475569", 12)), QPushButton.leaveEvent(b, e))[1]
        btn_close.clicked.connect(self.close)

        h_layout.addWidget(btn_min)
        h_layout.addWidget(btn_max)
        h_layout.addWidget(btn_close)
        outer.addWidget(header)

        self._pulse_phase = False
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(750)
        self._pulse_timer.timeout.connect(self._tick_status_dot)
        self._current_pill_state = "idle"
        self._apply_dot_color("idle", False)

        # Full-width white tab strip with unbroken bottom border
        tab_strip = QFrame()
        tab_strip.setObjectName("tabStrip")
        t_lay = QHBoxLayout(tab_strip)
        t_lay.setContentsMargins(10, 0, 10, 0)
        t_lay.setSpacing(2)

        self.tab_main_btn = QPushButton("字幕控制")
        self.tab_main_btn.setObjectName("topTabBtn")
        self.tab_main_btn.setCheckable(True)
        self.tab_main_btn.setAutoExclusive(True)
        self.tab_main_btn.setChecked(True)
        self.tab_main_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.tab_api_btn = QPushButton("模型与 API")
        self.tab_api_btn.setObjectName("topTabBtn")
        self.tab_api_btn.setCheckable(True)
        self.tab_api_btn.setAutoExclusive(True)
        self.tab_api_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        t_lay.addWidget(self.tab_main_btn)
        t_lay.addWidget(self.tab_api_btn)
        t_lay.addStretch(1)
        outer.addWidget(tab_strip)

        self.page_stack = QStackedWidget()
        self.page_stack.addWidget(self._wrap_scroll(self._build_main_tab()))
        self.page_stack.addWidget(self._wrap_scroll(self._build_api_tab()))
        outer.addWidget(self.page_stack, 1)

        # Fixed bottom action bar (always accessible, never scrolls away)
        bottom_bar = QFrame()
        bottom_bar.setObjectName("bottomBar")
        b_lay = QHBoxLayout(bottom_bar)
        b_lay.setContentsMargins(16, 10, 16, 12)
        b_lay.setSpacing(10)
        self.start_btn = QPushButton(" 开始识别")
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.setIcon(make_play_icon("#FFFFFF", 14))
        self.start_btn.setIconSize(QSize(14, 14))
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.clicked.connect(self._toggle_running)

        self.export_btn = QPushButton(" 导出字幕")
        self.export_btn.setIcon(make_export_icon("#334155", 14))
        self.export_btn.setIconSize(QSize(14, 14))
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.setToolTip("导出为 .srt 双语字幕文件，可直接拖入播放器或剪映使用")
        self.export_btn.clicked.connect(self._export_srt)
        b_lay.addWidget(self.start_btn, 2)
        b_lay.addWidget(self.export_btn, 1)
        outer.addWidget(bottom_bar)

        self.tab_main_btn.clicked.connect(lambda: self.page_stack.setCurrentIndex(0))
        self.tab_api_btn.clicked.connect(lambda: self.page_stack.setCurrentIndex(1))
        self.setCentralWidget(container)

    def _apply_dot_color(self, state: str, dim: bool) -> None:
        if state == "running":
            alpha = "130" if dim else "255"
            self._status_dot.setStyleSheet(f"background: rgba(180, 83, 9, {alpha}); border-radius: 4px;")
        elif state == "local":
            self._status_dot.setStyleSheet("background: #15803D; border-radius: 4px;")
        elif state == "starting":
            self._status_dot.setStyleSheet("background: #2459C4; border-radius: 4px;")
        else:
            self._status_dot.setStyleSheet("background: #94A3B8; border-radius: 4px;")

    def _tick_status_dot(self) -> None:
        self._pulse_phase = not self._pulse_phase
        self._apply_dot_color(self._current_pill_state, self._pulse_phase)

    def _set_status_pill(self, text: str, state: str = "idle") -> None:
        clean = text.lstrip("● ").strip()
        self.status_pill.setText(clean)
        self.status_pill.setProperty("state", state)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)
        self._current_pill_state = state
        if state == "running":
            self._pulse_phase = False
            self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
        self._apply_dot_color(state, False)

    def _wrap_scroll(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(widget)
        return scroll

    @staticmethod
    def _shrink_combo(combo: QComboBox) -> QComboBox:
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return combo

    @staticmethod
    def _make_card(title: str) -> tuple[QFrame, QVBoxLayout, QLabel]:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(6)
        lbl = QLabel(title)
        lbl.setObjectName("cardTitle")
        lay.addWidget(lbl)
        return card, lay, lbl

    def _build_main_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("rootPage")
        root = QVBoxLayout(page)
        root.setContentsMargins(14, 8, 14, 8)
        root.setSpacing(8)

        # Card 1: Translation & scene
        scene_group, scene_lay, _ = self._make_card("翻译与场景")
        scene_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        scene_lay.addLayout(form)

        lang_row = QHBoxLayout()
        lang_row.setSpacing(6)
        self.src_lang_combo = self._shrink_combo(QComboBox())
        for code, label in [
            ("auto", "自动检测"),
            ("ja", "日语"),
            ("en", "英语"),
            ("zh", "简体中文"),
            ("ko", "韩语"),
            ("yue", "粤语"),
        ]:
            self.src_lang_combo.addItem(label, code)
        self.swap_lang_btn = QPushButton("⇄")
        self.swap_lang_btn.setFixedWidth(40)
        self.swap_lang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.swap_lang_btn.setToolTip("互换源语言与目标语言（左侧始终为源语言）")
        self.dst_lang_combo = self._shrink_combo(QComboBox())
        for code, label in [
            ("zh", "简体中文"),
            ("zh-TW", "繁体中文"),
            ("en", "英语"),
            ("ja", "日语"),
            ("ko", "韩语"),
            ("yue", "粤语"),
            ("fr", "法语"),
            ("de", "德语"),
            ("es", "西班牙语"),
            ("ru", "俄语"),
        ]:
            self.dst_lang_combo.addItem(label, code)

        src_idx = self.src_lang_combo.findData(self.active_profile.src_lang)
        if src_idx >= 0:
            self.src_lang_combo.setCurrentIndex(src_idx)
        dst_idx = self.dst_lang_combo.findData(self.active_profile.dst_lang)
        if dst_idx >= 0:
            self.dst_lang_combo.setCurrentIndex(dst_idx)

        self.src_lang_combo.currentIndexChanged.connect(self._on_language_changed)
        self.dst_lang_combo.currentIndexChanged.connect(self._on_language_changed)
        self.swap_lang_btn.clicked.connect(self._swap_languages)

        lang_row.addWidget(self.src_lang_combo, 1)
        lang_row.addWidget(self.swap_lang_btn)
        lang_row.addWidget(self.dst_lang_combo, 1)
        form.addRow("翻译方向：", lang_row)

        self.profile_combo = self._shrink_combo(QComboBox())
        for pid, prof in self.profiles.items():
            self.profile_combo.addItem(prof.name, pid)
        idx = self.profile_combo.findData(self.active_profile.id)
        if idx >= 0:
            self.profile_combo.setCurrentIndex(idx)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        form.addRow("情景预设：", self.profile_combo)

        app_row = QHBoxLayout()
        app_row.setSpacing(6)
        self.app_combo = self._shrink_combo(QComboBox())
        self.app_combo.currentIndexChanged.connect(self._on_app_selected)
        self.refresh_btn = QPushButton(" 刷新")
        self.refresh_btn.setIcon(make_refresh_icon("#475569", 14))
        self.refresh_btn.setIconSize(QSize(13, 13))
        self.refresh_btn.setFixedWidth(74)
        self.refresh_btn.clicked.connect(self._refresh_apps)
        app_row.addWidget(self.app_combo, 1)
        app_row.addWidget(self.refresh_btn)
        form.addRow("适配软件：", app_row)

        # Compact live audio level bar & silence hint inside Card 1 (shown while listening)
        self.audio_meter_bar = QWidget()
        m_lay = QHBoxLayout(self.audio_meter_bar)
        m_lay.setContentsMargins(0, 2, 0, 0)
        m_lay.setSpacing(8)
        m_lbl = QLabel("输入音量")
        m_lbl.setStyleSheet("color: #64748B; font-size: 12px;")
        self.audio_level_prog = QProgressBar()
        self.audio_level_prog.setRange(0, 100)
        self.audio_level_prog.setValue(0)
        self.audio_level_prog.setTextVisible(False)
        self.audio_level_prog.setFixedHeight(6)
        self.audio_level_prog.setFixedWidth(96)
        self.audio_hint_label = QLabel("正在监听系统声音...")
        self.audio_hint_label.setStyleSheet("color: #64748B; font-size: 12px;")
        m_lay.addWidget(m_lbl)
        m_lay.addWidget(self.audio_level_prog)
        m_lay.addWidget(self.audio_hint_label, 1)
        self.audio_meter_bar.setVisible(False)
        scene_lay.addWidget(self.audio_meter_bar)
        root.addWidget(scene_group)

        self._audio_meter_timer = QTimer(self)
        self._audio_meter_timer.setInterval(120)
        self._audio_meter_timer.timeout.connect(self._update_audio_meter)

        # Card 2: Overlay style & interaction
        style_group, style_lay, style_title_lbl = self._make_card("字幕外观与交互")
        style_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        style_lay.removeWidget(style_title_lbl)
        style_head = QHBoxLayout()
        self.show_overlay_cb = QCheckBox("显示悬浮窗")
        self.show_overlay_cb.setChecked(True)
        self.show_overlay_cb.setToolTip("显示或隐藏屏幕悬浮字幕窗；隐藏后识别、翻译与日志照常进行")
        self.show_overlay_cb.toggled.connect(self._on_show_overlay_toggled)
        btn_reset_pos = QPushButton("重置位置")
        btn_reset_pos.setObjectName("ghostBtn")
        btn_reset_pos.setToolTip("将悬浮字幕窗重置到主屏幕底部居中")
        btn_reset_pos.clicked.connect(self.overlay.reset_position)
        style_head.addWidget(style_title_lbl)
        style_head.addStretch(1)
        style_head.addWidget(self.show_overlay_cb)
        style_head.addWidget(btn_reset_pos)
        style_lay.addLayout(style_head)
        sform = QFormLayout()
        sform.setHorizontalSpacing(12)
        sform.setVerticalSpacing(5)
        style_lay.addLayout(sform)

        init_font = max(10, min(26, int(self.config["ui"].get("font_size", 22))))
        font_row = QHBoxLayout()
        self.font_slider = QSlider(Qt.Orientation.Horizontal)
        self.font_slider.setRange(10, 26)
        self.font_slider.setValue(init_font)
        self.font_val_label = QLabel(f"{init_font} px")
        self.font_val_label.setObjectName("valueTag")
        self.font_val_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.font_slider.valueChanged.connect(self._on_font_slider_changed)
        self.font_slider.sliderReleased.connect(self._save_ui_prefs)
        font_row.addWidget(self.font_slider, 1)
        font_row.addWidget(self.font_val_label)
        sform.addRow("字幕字号：", font_row)

        init_op = int(self.config["ui"].get("bg_opacity", 145))
        op_row = QHBoxLayout()
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 230)
        self.opacity_slider.setValue(init_op)
        self.opacity_val_label = QLabel(f"{int(round(init_op * 100 / 255))}%")
        self.opacity_val_label.setObjectName("valueTag")
        self.opacity_val_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.opacity_slider.valueChanged.connect(self._on_opacity_slider_changed)
        self.opacity_slider.sliderReleased.connect(self._save_ui_prefs)
        op_row.addWidget(self.opacity_slider, 1)
        op_row.addWidget(self.opacity_val_label)
        sform.addRow("背景不透明：", op_row)

        self.click_through_cb = QCheckBox("穿透锁定")
        self.click_through_cb.setToolTip("锁定后点击会穿透字幕窗，按 Ctrl+Shift+L 或点右上角小锁即可切换")
        self.click_through_cb.setChecked(bool(self.config["ui"].get("click_through", False)))
        self.click_through_cb.toggled.connect(self._on_click_through_toggled)
        self.auto_fade_cb = QCheckBox("静音 8 秒清屏")
        self.auto_fade_cb.setChecked(float(self.config["ui"].get("auto_fade_sec", 0.0)) > 0)
        self.auto_fade_cb.toggled.connect(self._on_auto_fade_toggled)
        opts_row = QHBoxLayout()
        opts_row.setSpacing(8)
        opts_row.addWidget(self.click_through_cb)
        keycap = QLabel("Ctrl+Shift+L")
        keycap.setObjectName("keycap")
        opts_row.addWidget(keycap)
        opts_row.addSpacing(8)
        opts_row.addWidget(self.auto_fade_cb)
        opts_row.addStretch(1)
        sform.addRow("交互选项：", opts_row)

        self.display_mode_combo = self._shrink_combo(QComboBox())
        self.display_mode_combo.addItem("双语显示（原文 + 译文）", "both")
        self.display_mode_combo.addItem("仅显示原文字幕", "src")
        self.display_mode_combo.addItem("仅显示译文", "dst")
        dm_idx = self.display_mode_combo.findData(str(self.config["ui"].get("display_mode", "both")))
        if dm_idx >= 0:
            self.display_mode_combo.setCurrentIndex(dm_idx)
        self.display_mode_combo.currentIndexChanged.connect(self._on_display_mode_changed)
        sform.addRow("显示内容：", self.display_mode_combo)
        root.addWidget(style_group)

        # Card 3: Real-time subtitles (primary reading surface)
        sub_group, sub_layout, sub_title_lbl = self._make_card("实时字幕")
        sub_layout.removeWidget(sub_title_lbl)
        sub_layout.setSpacing(4)
        sub_head = QHBoxLayout()
        sub_hint = QLabel("定稿双语记录")
        sub_hint.setObjectName("mutedHint")
        btn_clear_sub = QPushButton("清空")
        btn_clear_sub.setObjectName("ghostBtn")
        btn_clear_sub.clicked.connect(self._clear_transcripts)
        sub_head.addWidget(sub_title_lbl)
        sub_head.addSpacing(6)
        sub_head.addWidget(sub_hint)
        sub_head.addStretch(1)
        sub_head.addWidget(btn_clear_sub)
        sub_layout.addLayout(sub_head)

        self.subtitle_box = QTextEdit()
        self.subtitle_box.setReadOnly(True)
        self.subtitle_box.setMinimumHeight(92)
        self.subtitle_box.document().setMaximumBlockCount(1000)
        sub_layout.addWidget(self.subtitle_box, 1)
        root.addWidget(sub_group, 1)

        # Card 4: Collapsible runtime log (single compact header row when collapsed)
        log_group, log_layout, log_title_lbl = self._make_card("运行日志")
        log_layout.removeWidget(log_title_lbl)
        log_layout.setSpacing(4)
        log_head = QHBoxLayout()
        hint = QLabel("诊断信息")
        hint.setObjectName("mutedHint")
        self.btn_toggle_log = QPushButton("展开日志 ▾")
        self.btn_toggle_log.setObjectName("ghostBtn")
        self.btn_toggle_log.clicked.connect(self._toggle_log_section)
        btn_clear_log = QPushButton("清空")
        btn_clear_log.setObjectName("ghostBtn")
        btn_clear_log.clicked.connect(lambda: self.log_box.clear())
        log_head.addWidget(log_title_lbl)
        log_head.addSpacing(6)
        log_head.addWidget(hint)
        log_head.addStretch(1)
        log_head.addWidget(self.btn_toggle_log)
        log_head.addWidget(btn_clear_log)
        log_layout.addLayout(log_head)

        self.log_box = QTextEdit()
        self.log_box.setObjectName("logBox")
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(100)
        self.log_box.document().setMaximumBlockCount(1000)
        self.log_box.setVisible(False)
        log_layout.addWidget(self.log_box)
        root.addWidget(log_group)
        return page

    def _toggle_log_section(self) -> None:
        show = self.log_box.isHidden()
        self.log_box.setVisible(show)
        self.btn_toggle_log.setText("收起日志 ▴" if show else "展开日志 ▾")

    def _clear_transcripts(self) -> None:
        self.subtitle_box.clear()
        self.pipeline.clear_history()

    def _on_font_slider_changed(self, value: int) -> None:
        self.font_val_label.setText(f"{value} px")
        self.overlay.set_font_size(value)

    def _on_opacity_slider_changed(self, value: int) -> None:
        self.opacity_val_label.setText(f"{int(round(value * 100 / 255))}%")
        self.overlay.set_bg_opacity(value)

    def _build_api_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("rootPage")
        root = QVBoxLayout(page)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)

        # ---- Section 1: 语音模型 ----
        asr_sec = QLabel("语音模型")
        asr_sec.setStyleSheet("color: #0F172A; font-size: 15px; font-weight: 700; padding-left: 2px;")
        root.addWidget(asr_sec)

        asr_card, asr_layout, _ = self._make_card("语音识别（VAD + SenseVoiceSmall）")
        asr_layout.setSpacing(8)
        asr_row = QHBoxLayout()
        asr_row.setSpacing(8)
        self.asr_status_label = QLabel("")
        self.asr_status_label.setWordWrap(True)
        self.btn_dl_asr = QPushButton("一键下载")
        self.btn_dl_asr.setFixedWidth(84)
        self.btn_dl_asr.setToolTip("下载 Silero VAD 与 SenseVoiceSmall INT8（约 230 MB，支持断点续传）")
        self.btn_dl_asr.clicked.connect(self._on_click_dl_asr)
        asr_row.addWidget(self.asr_status_label, 1)
        asr_row.addWidget(self.btn_dl_asr)
        btn_open_asr_dir = QPushButton("打开目录")
        btn_open_asr_dir.setFixedWidth(74)
        btn_open_asr_dir.setToolTip("打开 models/ 语音模型目录")
        btn_open_asr_dir.clicked.connect(lambda: self._open_folder(self.root_dir / "models"))
        asr_row.addWidget(btn_open_asr_dir)
        asr_layout.addLayout(asr_row)

        self.asr_progress = QProgressBar()
        self.asr_progress.setRange(0, 0)
        self.asr_progress.setFixedHeight(5)
        self.asr_progress.setVisible(False)
        asr_layout.addWidget(self.asr_progress)
        root.addWidget(asr_card)
        self._refresh_asr_status()

        # ---- Section 2: 翻译模型 ----
        trans_sec = QLabel("翻译模型")
        trans_sec.setStyleSheet("color: #0F172A; font-size: 15px; font-weight: 700; padding-left: 2px; padding-top: 8px;")
        root.addWidget(trans_sec)

        local_cfg = self.config.get("local_llm", {})
        use_local = bool(local_cfg.get("enabled", False))

        switch_box = QFrame()
        switch_box.setObjectName("modeSwitchBox")
        mode_row = QHBoxLayout(switch_box)
        mode_row.setContentsMargins(3, 3, 3, 3)
        mode_row.setSpacing(4)
        self.radio_local = QRadioButton("本地轻量模型（离线）")
        self.radio_local.setObjectName("segBtn")
        self.radio_local.setCursor(Qt.CursorShape.PointingHandCursor)
        self.radio_cloud = QRadioButton("云端 / 自定义 API")
        self.radio_cloud.setObjectName("segBtn")
        self.radio_cloud.setCursor(Qt.CursorShape.PointingHandCursor)
        self.radio_local.setChecked(use_local)
        self.radio_cloud.setChecked(not use_local)
        mode_row.addWidget(self.radio_local, 1)
        mode_row.addWidget(self.radio_cloud, 1)
        root.addWidget(switch_box)

        # ---- Backend card stack (show ONLY active backend card) ----
        self.backend_stack = QStackedWidget()

        # ---- Local lightweight LLM (llama-server + GGUF) ----
        self.local_group, local_layout, self.local_title_lbl = self._make_card("本地轻量模型（llama-server / GGUF）")
        local_layout.setSpacing(10)
        local_form = QFormLayout()
        local_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        local_form.setHorizontalSpacing(12)
        local_form.setVerticalSpacing(10)

        srv_row = QHBoxLayout()
        srv_row.setSpacing(6)
        self.local_server_input = QLineEdit(str(local_cfg.get("server_path", "bin/llama-server.exe")))
        self.local_server_input.setProperty("mono", "true")
        self.local_server_input.setPlaceholderText("例如: bin/llama-server.exe")
        self.local_server_input.editingFinished.connect(self._save_local_llm_prefs)
        btn_pick_srv = QPushButton("浏览")
        btn_pick_srv.setFixedWidth(56)
        btn_pick_srv.clicked.connect(self._browse_llama_server)
        self.btn_dl_llama = QPushButton("下载")
        self.btn_dl_llama.setFixedWidth(56)
        self.btn_dl_llama.setToolTip("自动下载最新 llama.cpp Windows Vulkan x64 发行版到 bin/")
        self.btn_dl_llama.clicked.connect(self._on_click_dl_llama)
        srv_row.addWidget(self.local_server_input, 1)
        srv_row.addWidget(btn_pick_srv)
        srv_row.addWidget(self.btn_dl_llama)
        local_form.addRow("推理程序：", srv_row)

        mdl_row = QHBoxLayout()
        mdl_row.setSpacing(6)
        self.local_model_combo = self._shrink_combo(QComboBox())
        self.local_model_combo.setEditable(True)
        self.local_model_combo.setProperty("mono", "true")
        saved_mdl = str(local_cfg.get("model_path", "models/llm/Hy-MT2-1.8B-Q4_K_M.gguf"))
        discovered = [str(p) for p in discover_gguf_models(self.root_dir)]
        if saved_mdl and saved_mdl not in discovered:
            self.local_model_combo.addItem(saved_mdl)
        for p in discovered:
            self.local_model_combo.addItem(p)
        self.local_model_combo.setCurrentText(saved_mdl)
        self.local_model_combo.lineEdit().editingFinished.connect(self._save_local_llm_prefs)
        btn_pick_mdl = QPushButton("浏览")
        btn_pick_mdl.setFixedWidth(56)
        btn_pick_mdl.clicked.connect(self._browse_local_gguf)
        mdl_row.addWidget(self.local_model_combo, 1)
        mdl_row.addWidget(btn_pick_mdl)
        local_form.addRow("GGUF 模型：", mdl_row)

        dl_row = QHBoxLayout()
        dl_row.setSpacing(6)
        self.dl_preset_combo = self._shrink_combo(QComboBox())
        for preset in MODEL_CATALOG:
            self.dl_preset_combo.addItem(preset.label, preset.id)
        self.btn_dl_model = QPushButton("一键下载")
        self.btn_dl_model.setFixedWidth(84)
        self.btn_dl_model.setToolTip("优先走 ModelScope 国内高速源下载到 models/llm/，支持断点续传")
        self.btn_dl_model.clicked.connect(self._on_click_dl_model)
        dl_row.addWidget(self.dl_preset_combo, 1)
        dl_row.addWidget(self.btn_dl_model)
        local_form.addRow("在线获取：", dl_row)

        local_layout.addLayout(local_form)

        self.local_progress = QProgressBar()
        self.local_progress.setRange(0, 0)
        self.local_progress.setFixedHeight(5)
        self.local_progress.setVisible(False)
        local_layout.addWidget(self.local_progress)

        lstatus_row = QHBoxLayout()
        lstatus_row.setSpacing(8)
        self.local_status_label = QLabel("推理程序与模型均从官方公开源直链下载，遵循各自原始协议。")
        self.local_status_label.setObjectName("mutedHint")
        self.local_status_label.setWordWrap(True)
        self.btn_local_action = QPushButton("重试")
        self.btn_local_action.setObjectName("ghostBtn")
        self.btn_local_action.setVisible(False)
        self.btn_local_action.clicked.connect(self._start_local_llm)
        btn_open_llm_dir = QPushButton("打开模型目录")
        btn_open_llm_dir.setObjectName("ghostBtn")
        btn_open_llm_dir.setToolTip("打开 models/llm/ 目录，方便管理或清理 GGUF 模型")
        btn_open_llm_dir.clicked.connect(lambda: self._open_folder(self.root_dir / "models" / "llm"))
        lstatus_row.addWidget(self.local_status_label, 1)
        lstatus_row.addWidget(self.btn_local_action)
        lstatus_row.addWidget(btn_open_llm_dir)
        local_layout.addLayout(lstatus_row)
        self.backend_stack.addWidget(self.local_group)

        # ---- Cloud / custom OpenAI-compatible API ----
        self.cloud_group, cloud_layout, self.cloud_title_lbl = self._make_card("云端 / 自定义 OpenAI 兼容 API")
        cloud_layout.setSpacing(10)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)

        api_cfg = self.config["api"]

        self.base_url_input = QLineEdit(str(api_cfg.get("base_url", "")))
        self.base_url_input.setProperty("mono", "true")
        self.base_url_input.setPlaceholderText("例如: https://api.openai.com/v1")
        form.addRow("API Base URL：", self.base_url_input)

        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        self.model_input = self._shrink_combo(QComboBox())
        self.model_input.setEditable(True)
        self.model_input.setProperty("mono", "true")
        current_model = str(api_cfg.get("model", ""))
        if current_model:
            self.model_input.addItem(current_model)
            self.model_input.setCurrentText(current_model)
        self.model_input.lineEdit().setPlaceholderText("例如: gpt-4o-mini（或点右侧获取模型列表）")
        self.fetch_models_btn = QPushButton("获取模型列表")
        self.fetch_models_btn.clicked.connect(self._fetch_models)
        model_row.addWidget(self.model_input, 1)
        model_row.addWidget(self.fetch_models_btn)
        form.addRow("模型名称：", model_row)

        key_val, key_source = get_api_key(str(api_cfg.get("api_key", "")))
        self._saved_key_masked = _mask_api_key(key_val)
        self._api_key_dirty = False
        self._api_key_revealed = False

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.api_key_input = QLineEdit()
        self.api_key_input.setPlaceholderText("输入 API Key，保存后存入 Windows 凭据管理器")
        if self._saved_key_masked:
            self.api_key_input.setText(self._saved_key_masked)
            self.api_key_input.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.textEdited.connect(self._on_api_key_edited)

        self.eye_btn = QPushButton("")
        self.eye_btn.setFixedSize(34, 32)
        self.eye_btn.setIconSize(QSize(16, 16))
        self.eye_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eye_btn.setToolTip("显示 / 隐藏当前输入的 API Key")
        self.eye_btn.setIcon(_make_eye_icon(False))
        self.eye_btn.clicked.connect(self._toggle_api_key_visibility)
        self.eye_btn.setVisible(False)

        key_row.addWidget(self.api_key_input, 1)
        key_row.addWidget(self.eye_btn)
        form.addRow("API Key：", key_row)

        self.key_status_label = QLabel(
            f"当前 Key 状态：{'已配置' if key_val else '未设置'}（来源：{key_source}）"
        )
        self.key_status_label.setObjectName("mutedHint")
        form.addRow("", self.key_status_label)

        cloud_layout.addLayout(form)

        tip = QLabel(
            "API Key 经 Windows 凭据管理器加密保存，本地配置文件不存明文。"
        )
        tip.setObjectName("mutedHint")
        tip.setWordWrap(True)
        cloud_layout.addWidget(tip)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.save_api_btn = QPushButton("保存设置")
        self.save_api_btn.setObjectName("primaryBtn")
        self.save_api_btn.clicked.connect(self._save_api_settings)
        self.test_api_btn2 = QPushButton("测试连通性")
        self.test_api_btn2.clicked.connect(self._test_api)
        self.clear_key_btn = QPushButton("清除 Key")
        self.clear_key_btn.setObjectName("dangerGhostBtn")
        self.clear_key_btn.setVisible(bool(key_val))
        self.clear_key_btn.clicked.connect(self._clear_api_key)
        btn_row.addWidget(self.save_api_btn, 2)
        btn_row.addWidget(self.test_api_btn2, 1)
        btn_row.addWidget(self.clear_key_btn)
        cloud_layout.addLayout(btn_row)

        self.api_test_status_label = QLabel("")
        self.api_test_status_label.setWordWrap(True)
        cloud_layout.addWidget(self.api_test_status_label)
        self.backend_stack.addWidget(self.cloud_group)
        root.addWidget(self.backend_stack)
        root.addStretch(1)

        self._apply_backend_mode_ui(use_local)
        self.radio_local.toggled.connect(self._on_local_enabled_toggled)
        return page

    def _apply_backend_mode_ui(self, use_local: bool) -> None:
        self.local_group.setEnabled(use_local)
        self.cloud_group.setEnabled(not use_local)
        if hasattr(self, "backend_stack"):
            self.backend_stack.setCurrentIndex(0 if use_local else 1)
        self.local_group.setProperty("active", "true" if use_local else "false")
        self.cloud_group.setProperty("active", "false" if use_local else "true")
        self.local_title_lbl.setProperty("active", "true" if use_local else "false")
        self.cloud_title_lbl.setProperty("active", "false" if use_local else "true")
        for w in (self.local_group, self.cloud_group, self.local_title_lbl, self.cloud_title_lbl):
            w.style().unpolish(w)
            w.style().polish(w)

    def _reset_api_key_display(self, active_key: str) -> None:
        self._saved_key_masked = _mask_api_key(active_key)
        self._api_key_dirty = False
        self._api_key_revealed = False
        self.api_key_input.blockSignals(True)
        self.api_key_input.setText(self._saved_key_masked)
        self.api_key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if self._saved_key_masked else QLineEdit.EchoMode.Password
        )
        self.api_key_input.blockSignals(False)
        self.eye_btn.setIcon(_make_eye_icon(False))
        self.eye_btn.setVisible(False)
        if hasattr(self, "clear_key_btn"):
            self.clear_key_btn.setVisible(bool(active_key))

    def _on_api_key_edited(self, text: str) -> None:
        if text == self._saved_key_masked or not text.strip():
            self._api_key_dirty = False
            self._api_key_revealed = False
            self.api_key_input.setEchoMode(
                QLineEdit.EchoMode.Normal if self._saved_key_masked and text == self._saved_key_masked else QLineEdit.EchoMode.Password
            )
            self.eye_btn.setIcon(_make_eye_icon(False))
            self.eye_btn.setVisible(False)
            return
        if not self._api_key_dirty:
            self._api_key_dirty = True
            self._api_key_revealed = False
            self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.eye_btn.setIcon(_make_eye_icon(False))
        self.eye_btn.setVisible(True)

    def _toggle_api_key_visibility(self) -> None:
        self._api_key_revealed = not self._api_key_revealed
        self.api_key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if self._api_key_revealed else QLineEdit.EchoMode.Password
        )
        self.eye_btn.setIcon(_make_eye_icon(self._api_key_revealed))

    def _effective_typed_key(self) -> str:
        return self.api_key_input.text().strip() if self._api_key_dirty else ""

    def _save_api_settings(self) -> None:
        base_url = self.base_url_input.text().strip().rstrip("/")
        model = self.model_input.currentText().strip()
        new_key = self._effective_typed_key()

        if not base_url or not model:
            QMessageBox.warning(self, "参数不完整", "Base URL 和模型名称不能为空。")
            return

        # 1. Save non-secret URL & model to config/app_config.local.json
        local_data: dict = {}
        if self.local_config_path.exists():
            try:
                local_data = json.loads(self.local_config_path.read_text(encoding="utf-8"))
            except Exception:
                local_data = {}
        local_api = local_data.setdefault("api", {})
        local_api["base_url"] = base_url
        local_api["model"] = model
        local_api.pop("api_key", None)
        write_json_atomic(self.local_config_path, local_data)
        self.config["api"]["base_url"] = base_url
        self.config["api"]["model"] = model

        # 2. Save API key securely into Windows Credential Manager if modified
        key_msg = "Key 保持不变"
        if new_key:
            if "•" in new_key:
                QMessageBox.warning(self, "API Key 无效", "检测到掩码字符「•」，请清空后完整粘贴新的 API Key。")
                return
            ok, msg = save_api_key(new_key)
            if not ok:
                QMessageBox.warning(self, "保存 Key 失败", msg)
                return
            key_msg = msg

        # 3. Hot-reload translator immediately and re-mask key display
        active_key, key_source = get_api_key(str(self.config["api"].get("api_key", "")))
        self._reset_api_key_display(active_key)
        self.translator.update_config(base_url=base_url, api_key=active_key, model=model)
        self.key_status_label.setText(
            f"当前 Key 状态：{'已配置' if active_key else '未设置'}（来源：{key_source}）"
        )
        self._append_log(f"已保存 API 设置 | {base_url} | {model} | {key_msg}")
        QMessageBox.information(self, "保存成功", f"设置已生效。\n{key_msg}")

    def _clear_api_key(self) -> None:
        ok, msg = delete_api_key()
        active_key, key_source = get_api_key(str(self.config["api"].get("api_key", "")))
        self._reset_api_key_display(active_key)
        self.translator.update_config(
            base_url=self.base_url_input.text().strip() or self.config["api"]["base_url"],
            api_key=active_key,
            model=self.model_input.currentText().strip() or self.config["api"]["model"],
        )
        self.key_status_label.setText(
            f"当前 Key 状态：{'已配置' if active_key else '未设置'}（来源：{key_source}）"
        )
        self._append_log(msg)
        if not ok:
            QMessageBox.warning(self, "清除失败", msg)

    def _on_click_through_toggled(self, checked: bool) -> None:
        self.overlay.set_click_through(checked)
        self._save_ui_prefs()

    def _on_display_mode_changed(self) -> None:
        mode = str(self.display_mode_combo.currentData() or "both")
        self.overlay.set_display_mode(mode)
        self._save_ui_prefs()

    def _on_auto_fade_toggled(self, checked: bool) -> None:
        self.overlay.set_auto_fade_sec(8.0 if checked else 0.0)
        self._save_ui_prefs()

    def _on_app_selected(self) -> None:
        exe_name = self.app_combo.currentData()
        if not exe_name:
            return
        exe_low = str(exe_name).lower()
        for pid, prof in self.profiles.items():
            if any(str(pat).lower() in exe_low or exe_low in str(pat).lower() for pat in prof.process_match):
                idx = self.profile_combo.findData(pid)
                if idx >= 0 and idx != self.profile_combo.currentIndex():
                    self._append_log(f"已根据「{exe_name}」自动匹配预设: {prof.name}")
                    self.profile_combo.setCurrentIndex(idx)
                return
        self._append_log(f"未找到「{exe_name}」对应的专属预设，保持当前预设: {self.active_profile.name}")

    def _refresh_apps(self) -> None:
        self.app_combo.blockSignals(True)
        self.app_combo.clear()
        self.app_combo.addItem("全局系统音频 (WASAPI Loopback)", None)
        for app in list_visible_apps():
            self.app_combo.addItem(app.label, app.exe_name)
        self.app_combo.blockSignals(False)

    def _apply_profile_style(self, profile: AppProfile, apply_font: bool = True) -> None:
        style = profile.subtitle_style or {}
        if apply_font and "font_size" in style:
            self.font_slider.setValue(int(style["font_size"]))
        self.overlay.set_colors(
            style.get("src_color", "#DCE7FF"),
            style.get("dst_color", "#FFFFFF"),
        )

    def _swap_languages(self) -> None:
        src = self.src_lang_combo.currentData()
        dst = self.dst_lang_combo.currentData()
        new_src = dst
        new_dst = src if src != "auto" else ("en" if dst == "zh" else "zh")
        self.src_lang_combo.blockSignals(True)
        self.dst_lang_combo.blockSignals(True)
        src_idx = self.src_lang_combo.findData(new_src)
        if src_idx < 0:
            src_idx = self.src_lang_combo.findData("auto")
        dst_idx = self.dst_lang_combo.findData(new_dst)
        if src_idx >= 0:
            self.src_lang_combo.setCurrentIndex(src_idx)
        if dst_idx >= 0:
            self.dst_lang_combo.setCurrentIndex(dst_idx)
        self.src_lang_combo.blockSignals(False)
        self.dst_lang_combo.blockSignals(False)
        self._on_language_changed()

    def _on_profile_changed(self) -> None:
        pid = self.profile_combo.currentData()
        base_profile = self.profiles.get(pid)
        if not base_profile:
            return
        self.src_lang_combo.blockSignals(True)
        self.dst_lang_combo.blockSignals(True)
        src_idx = self.src_lang_combo.findData(base_profile.src_lang)
        dst_idx = self.dst_lang_combo.findData(base_profile.dst_lang)
        if src_idx >= 0:
            self.src_lang_combo.setCurrentIndex(src_idx)
        if dst_idx >= 0:
            self.dst_lang_combo.setCurrentIndex(dst_idx)
        self.src_lang_combo.blockSignals(False)
        self.dst_lang_combo.blockSignals(False)

        self.active_profile = base_profile
        self._apply_profile_style(base_profile)
        self.pipeline.set_profile(base_profile)
        self._save_ui_prefs()

    def _on_language_changed(self) -> None:
        pid = self.profile_combo.currentData()
        base_profile = self.profiles.get(pid)
        if not base_profile:
            return
        src_lang = self.src_lang_combo.currentData()
        dst_lang = self.dst_lang_combo.currentData()
        effective = replace(base_profile, src_lang=src_lang, dst_lang=dst_lang)
        self.active_profile = effective
        # 切换语言或互换时不覆盖用户手动调节的字号
        self._apply_profile_style(effective, apply_font=False)
        self.pipeline.set_profile(effective)
        self._save_ui_prefs()

    def _on_overlay_closed_by_user(self) -> None:
        if self.show_overlay_cb.isChecked():
            self.show_overlay_cb.blockSignals(True)
            self.show_overlay_cb.setChecked(False)
            self.show_overlay_cb.blockSignals(False)
        self._append_log("[INFO] 已隐藏悬浮字幕窗（识别、翻译与日志继续运行）。")

    def _on_show_overlay_toggled(self, visible: bool) -> None:
        if visible:
            self.overlay.show()
            self.overlay.raise_()
        else:
            self.overlay.hide()

    def _open_folder(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _update_audio_meter(self) -> None:
        level = float(getattr(self.pipeline, "audio_level", 0.0))
        self.audio_level_prog.setValue(int(round(max(0.0, min(1.0, level)) * 100)))
        last_sound = float(getattr(self.pipeline, "last_sound_mono", 0.0))
        silent_sec = time.monotonic() - last_sound if last_sound > 0 else 0.0
        if silent_sec >= 4.5:
            self.audio_hint_label.setStyleSheet("color: #B45309; font-size: 12px;")
            self.audio_hint_label.setText("未检测到系统声音输出，请检查播放设备或音量")
        elif level >= 0.06:
            self.audio_hint_label.setStyleSheet("color: #15803D; font-size: 12px;")
            self.audio_hint_label.setText("已检测到声音输入")
        else:
            self.audio_hint_label.setStyleSheet("color: #64748B; font-size: 12px;")
            self.audio_hint_label.setText("正在监听系统声音...")

    def _resolve_local_path(self, raw: str) -> Path:
        p = Path(raw)
        return p if p.is_absolute() else (self.root_dir / p)

    def _toggle_running(self) -> None:
        if self.start_btn.text().strip() == "开始识别":
            ready, missing = asr_models_status(self.root_dir / "models")
            if not ready:
                self.tab_api_btn.setChecked(True)
                self.page_stack.setCurrentIndex(1)
                self._append_log(f"[INFO] 尚未就绪语音识别模型（{', '.join(missing)}），已跳转至模型页。")
                if not self._dl_busy:
                    self._asr_auto_triggered = True
                    self._on_click_dl_asr()
                return
            if self.radio_local.isChecked() and not self.local_llm.is_running():
                srv = self._resolve_local_path(self.local_server_input.text().strip())
                mdl = self._resolve_local_path(self.local_model_combo.currentText().strip())
                self.tab_api_btn.setChecked(True)
                self.page_stack.setCurrentIndex(1)
                if not srv.exists():
                    self.local_status_label.setStyleSheet("color: #B45309;")
                    self.local_status_label.setText("未找到推理程序，请先点击上方推理程序右侧的「下载」按钮。")
                    self._append_log("[INFO] 本地模式缺少 llama-server.exe，已引导至「下载」步骤。")
                elif not mdl.exists():
                    self.local_status_label.setStyleSheet("color: #B45309;")
                    self.local_status_label.setText("未找到本地翻译模型，请在「在线获取」中选择模型并点击「一键下载」。")
                    self._append_log("[INFO] 本地模式缺少 GGUF 模型，已引导至「一键下载」步骤。")
                else:
                    self.local_status_label.setStyleSheet("color: #B45309;")
                    self.local_status_label.setText("本地模型尚未就绪，请等待启动完成或点击「重试」。")
                return
            self.overlay.set_idle_message("等待电脑音频输入...", "正在监听系统声音")
            if self.show_overlay_cb.isChecked():
                self.overlay.show()
            self.pipeline.start()
            self.audio_meter_bar.setVisible(True)
            self._audio_meter_timer.start()
            self.start_btn.setText(" 停止识别")
            self.start_btn.setIcon(make_stop_icon("#FFFFFF", 14))
            self.start_btn.setProperty("running", True)
            self.start_btn.style().unpolish(self.start_btn)
            self.start_btn.style().polish(self.start_btn)
            self._set_status_pill("正在监听", "running")
        else:
            self._audio_meter_timer.stop()
            self.audio_meter_bar.setVisible(False)
            self.start_btn.setEnabled(False)
            self.start_btn.setText(" 正在停止...")
            self._set_status_pill("正在停止", "idle")
            threading.Thread(target=self._stop_pipeline_worker, daemon=True).start()

    def _stop_pipeline_worker(self) -> None:
        self.pipeline.stop()
        self.pipeline_stopped_signal.emit()

    def _on_pipeline_stopped(self) -> None:
        self.overlay.set_idle_message("等待开始识别", "取消锁定后可拖动位置 / 拉边缘缩放")
        self.start_btn.setEnabled(True)
        self.start_btn.setText(" 开始识别")
        self.start_btn.setIcon(make_play_icon("#FFFFFF", 14))
        self.start_btn.setProperty("running", False)
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        if self.local_llm.is_running():
            self._set_status_pill("本地就绪", "local")
        else:
            self._set_status_pill("待机", "idle")
        self._prompt_save_log_on_stop()

    def _prompt_save_log_on_stop(self) -> None:
        has_history = bool(self.pipeline.history)
        has_log_text = not self.log_box.document().isEmpty()
        if not has_history and not has_log_text:
            return
        reply = QMessageBox.question(
            self,
            "保存识别日志",
            "识别已停止。是否保存本次识别日志？\n选择「否」将清空日志栏与本次字幕记录。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            if has_history:
                self._export_srt()
            else:
                out_path, _ = QFileDialog.getSaveFileName(
                    self, "保存运行日志", "subtitle_log.txt", "Text Files (*.txt)"
                )
                if out_path:
                    Path(out_path).write_text(self.log_box.toPlainText(), encoding="utf-8")
                    self._append_log(f"已保存日志至: {Path(out_path)}")
        else:
            self.pipeline.clear_history()
            self.subtitle_box.clear()
            self.log_box.clear()

    def _fetch_models(self) -> None:
        base_url = self.base_url_input.text().strip().rstrip("/")
        if not base_url:
            QMessageBox.warning(self, "提示", "请先填写 API Base URL。")
            return
        typed_key = self._effective_typed_key()
        if typed_key:
            api_key = typed_key
        else:
            api_key, _ = get_api_key(str(self.config["api"].get("api_key", "")))

        self.fetch_models_btn.setEnabled(False)
        self.fetch_models_btn.setText("获取中...")
        self._append_log(f"正在从 {base_url} 获取模型列表...")

        def _worker() -> None:
            try:
                models = fetch_models(base_url=base_url, api_key=api_key)
                self.model_list_signal.emit(True, models)
            except Exception as exc:
                self.model_list_signal.emit(False, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_models_fetched(self, ok: bool, payload: object) -> None:
        self.fetch_models_btn.setEnabled(True)
        self.fetch_models_btn.setText("获取模型列表")
        if not ok:
            msg = str(payload)
            self._append_log(f"❌ 获取模型列表失败: {msg}")
            QMessageBox.warning(self, "获取模型列表失败", msg)
            return

        models = list(payload)
        current = self.model_input.currentText().strip()
        self.model_input.clear()
        self.model_input.addItems(models)
        if current and current in models:
            self.model_input.setCurrentText(current)
        elif current:
            self.model_input.setEditText(current)
        elif models:
            self.model_input.setCurrentIndex(0)

        self._append_log(f"✅ 已获取到 {len(models)} 个模型，请在「模型名称」下拉框中选择后点「保存设置」")
        self.model_input.showPopup()

    def _test_api(self) -> None:
        base_url = self.base_url_input.text().strip().rstrip("/") or self.translator.base_url
        model = self.model_input.currentText().strip() or self.translator.model
        typed_key = self._effective_typed_key()
        if typed_key:
            api_key = typed_key
        else:
            api_key, _ = get_api_key(str(self.config["api"].get("api_key", "")))

        if not base_url or not model:
            self.api_test_status_label.setStyleSheet("color: #C62828;")
            self.api_test_status_label.setText("请先填写 API Base URL 和模型名称。")
            return

        self.test_api_btn2.setEnabled(False)
        self.test_api_btn2.setText("测试中...")
        self.api_test_status_label.setStyleSheet("color: #555555;")
        self.api_test_status_label.setText(f"正在测试 {base_url} | {model} ...")
        self._append_log(f"正在测试 API 连通性 ({base_url} | {model})...")

        def _worker() -> None:
            temp = OpenAICompatTranslator(
                base_url=base_url,
                api_key=api_key,
                model=model,
                timeout_sec=float(self.config["api"].get("timeout_sec", 12.0)),
                temperature=float(self.config["api"].get("temperature", 0.2)),
                max_tokens=int(self.config["api"].get("max_tokens", 512)),
                reasoning_effort=self.config["api"].get("reasoning_effort"),
            )
            try:
                ok, msg = temp.health_check()
            finally:
                temp.close()
            self.api_test_signal.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_api_test_done(self, ok: bool, msg: str) -> None:
        self.test_api_btn2.setEnabled(True)
        self.test_api_btn2.setText("测试连通性")
        if ok:
            self.api_test_status_label.setStyleSheet("color: #2E7D32;")
            self.api_test_status_label.setText(f"✅ 连接成功 | 样例译文: {msg}")
            self._append_log(f"✅ API 测试成功 | 样例译文: {msg}")
        else:
            self.api_test_status_label.setStyleSheet("color: #C62828;")
            self.api_test_status_label.setText(f"❌ 连接失败: {msg}")
            self._append_log(f"❌ API 测试失败: {msg}")

    def _on_subtitle(self, event: SubtitleEvent) -> None:
        self.overlay.update_subtitle(event)
        ts = datetime.now().strftime("%H:%M:%S")
        if event.status == "final":
            cursor = self.subtitle_box.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            block = f"[{ts}]  {event.text}\n{event.translated}"
            cursor.insertText(f"\n\n{block}" if not self.subtitle_box.document().isEmpty() else block)
            self.subtitle_box.setTextCursor(cursor)
            self.subtitle_box.ensureCursorVisible()
        elif event.status == "error":
            self._append_log(f"[ERR] [{event.utt_id}] {event.text} | {event.error}")

    def _append_log(self, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        cursor = self.log_box.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        if not self.log_box.document().isEmpty():
            cursor.insertText(f"\n[{ts}] {text}")
        else:
            cursor.insertText(f"[{ts}] {text}")
        self.log_box.setTextCursor(cursor)
        self.log_box.ensureCursorVisible()

    def _export_srt(self) -> None:
        out_path, _ = QFileDialog.getSaveFileName(
            self, "导出双语 SRT 字幕", "subtitles.srt", "SRT Files (*.srt)"
        )
        if not out_path:
            return
        count = self.pipeline.export_srt(out_path)
        if count == 0:
            QMessageBox.information(self, "导出 SRT", "暂无可导出的定稿字幕。")
        else:
            self._append_log(f"已导出 {count} 条字幕至: {Path(out_path)}")

    def _browse_llama_server(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 llama-server 可执行文件", str(self.root_dir), "Executable (*.exe);;All Files (*.*)"
        )
        if path:
            self.local_server_input.setText(path)
            self._save_local_llm_prefs()

    def _browse_local_gguf(self) -> None:
        start_dir = self.root_dir / "models" / "llm"
        if not start_dir.exists():
            start_dir = self.root_dir / "models"
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 GGUF 模型文件", str(start_dir), "GGUF Models (*.gguf);;All Files (*.*)"
        )
        if path:
            self.local_model_combo.setCurrentText(path)
            self._save_local_llm_prefs()
            if self.radio_local.isChecked():
                self._start_local_llm()

    def _save_local_llm_prefs(self) -> None:
        local_data: dict = {}
        if self.local_config_path.exists():
            try:
                local_data = json.loads(self.local_config_path.read_text(encoding="utf-8"))
            except Exception:
                local_data = {}
        local_llm = local_data.setdefault("local_llm", {})
        local_llm["enabled"] = bool(self.radio_local.isChecked())
        local_llm["server_path"] = self.local_server_input.text().strip()
        local_llm["model_path"] = self.local_model_combo.currentText().strip()
        self.config.setdefault("local_llm", {}).update(local_llm)
        try:
            write_json_atomic(self.local_config_path, local_data)
        except Exception:
            pass

    def _on_local_enabled_toggled(self, checked: bool) -> None:
        self._apply_backend_mode_ui(checked)
        self._save_local_llm_prefs()
        if checked:
            self._start_local_llm()
        else:
            self._stop_local_llm()

    def _refresh_asr_status(self) -> None:
        ready, missing = asr_models_status(self.root_dir / "models")
        if ready:
            self.asr_status_label.setStyleSheet("color: #15803D;")
            self.asr_status_label.setText("● 已就绪，可离线识别中 / 日 / 英 / 粤 / 韩语音。")
            self.btn_dl_asr.setVisible(False)
            if hasattr(self, "start_btn"):
                self.start_btn.setToolTip("开始实时字幕识别")
        else:
            self.asr_status_label.setStyleSheet("color: #64748B;")
            self.asr_status_label.setText(f"未下载完整（缺少 {', '.join(missing)}，合计约 230 MB）。")
            self.btn_dl_asr.setText("一键下载")
            self.btn_dl_asr.setEnabled(True)
            self.btn_dl_asr.setVisible(True)
            if hasattr(self, "start_btn"):
                self.start_btn.setToolTip("请先下载离线语音识别模型（约 230 MB）")

    def _set_dl_busy(self, busy: bool, kind: str = "") -> None:
        self._dl_busy = busy
        self._dl_kind = kind if busy else ""
        if busy and kind == "asr":
            self.btn_dl_llama.setEnabled(False)
            self.btn_dl_model.setEnabled(False)
            self.dl_preset_combo.setEnabled(False)
            self.btn_dl_asr.setVisible(True)
            self.btn_dl_asr.setText("取消")
            self.btn_dl_asr.setEnabled(True)
            self.asr_progress.setVisible(True)
            self.asr_progress.setRange(0, 0)
            self.start_btn.setToolTip("正在下载语音识别模型，完成后即可开始识别")
            if self.start_btn.text().strip() == "开始识别":
                self._set_status_pill("下载语音模型", "starting")
        elif busy:
            self.btn_dl_asr.setEnabled(False)
            self.btn_dl_llama.setEnabled(not busy)
            self.dl_preset_combo.setEnabled(not busy)
            self.btn_dl_model.setText("取消")
            self.btn_dl_model.setEnabled(True)
            self.local_progress.setVisible(True)
            self.local_progress.setRange(0, 0)
            self.btn_local_action.setVisible(False)
        else:
            self.btn_dl_llama.setEnabled(True)
            self.dl_preset_combo.setEnabled(True)
            self.btn_dl_model.setText("一键下载")
            self.btn_dl_model.setEnabled(True)
            self.local_progress.setVisible(False)
            self.asr_progress.setVisible(False)
            self._refresh_asr_status()
            if self.start_btn.text().strip() == "开始识别":
                if self.local_llm.is_running():
                    self._set_status_pill("本地就绪", "local")
                else:
                    self._set_status_pill("待机", "idle")

    def _maybe_auto_download_asr(self) -> None:
        ready, missing = asr_models_status(self.root_dir / "models")
        if ready or self._dl_busy:
            return
        self._asr_auto_triggered = True
        self.tab_api_btn.setChecked(True)
        self.page_stack.setCurrentIndex(1)
        self._append_log(f"[INFO] 检测到缺少语音识别模型（{', '.join(missing)}），开始自动下载...")
        self._on_click_dl_asr()

    def _on_click_dl_asr(self) -> None:
        if self._dl_busy:
            if getattr(self, "_dl_kind", "") == "asr":
                self._dl_cancel.set()
                self.asr_status_label.setText("正在取消下载...")
            return
        self._dl_cancel.clear()
        self._set_dl_busy(True, "asr")
        self.asr_status_label.setStyleSheet("color: #475569;")
        self.asr_status_label.setText("准备下载语音识别模型（约 230 MB）...")

        def _worker() -> None:
            try:
                sv_dir = download_asr_models(
                    models_dir=self.root_dir / "models",
                    on_progress=lambda d, t, msg: self.dl_progress_signal.emit(d, t, msg),
                    cancel_event=self._dl_cancel,
                )
                self.dl_done_signal.emit(True, "asr", str(sv_dir))
            except Exception as exc:
                self.dl_done_signal.emit(False, "asr", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_click_dl_llama(self) -> None:
        if self._dl_busy:
            return
        self._dl_cancel.clear()
        self._set_dl_busy(True, "llama")
        self.local_status_label.setStyleSheet("color: #475569;")
        self.local_status_label.setText("正在获取最新 llama.cpp 发行版...")

        def _worker() -> None:
            try:
                exe = download_llama_server(
                    bin_dir=self.root_dir / "bin",
                    variant="vulkan",
                    on_progress=lambda d, t, msg: self.dl_progress_signal.emit(d, t, msg),
                    cancel_event=self._dl_cancel,
                )
                self.dl_done_signal.emit(True, "llama", str(exe))
            except Exception as exc:
                self.dl_done_signal.emit(False, "llama", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_click_dl_model(self) -> None:
        if self._dl_busy:
            self._dl_cancel.set()
            self.local_status_label.setText("正在取消下载...")
            return
        preset_id = str(self.dl_preset_combo.currentData() or "")
        preset = next((p for p in MODEL_CATALOG if p.id == preset_id), MODEL_CATALOG[0])
        self._dl_cancel.clear()
        self._set_dl_busy(True, "model")
        self.local_status_label.setStyleSheet("color: #475569;")
        self.local_status_label.setText(f"准备下载 {preset.label}...")

        def _worker() -> None:
            try:
                model_path = download_gguf_model(
                    preset=preset,
                    models_dir=self.root_dir / "models" / "llm",
                    on_progress=lambda d, t, msg: self.dl_progress_signal.emit(d, t, msg),
                    cancel_event=self._dl_cancel,
                )
                self.dl_done_signal.emit(True, "model", str(model_path))
            except Exception as exc:
                self.dl_done_signal.emit(False, "model", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_dl_progress(self, done: int, total: int, msg: str) -> None:
        if getattr(self, "_dl_kind", "") == "asr":
            if total > 0:
                self.asr_progress.setRange(0, 100)
                self.asr_progress.setValue(min(100, int(done * 100 / total)))
            else:
                self.asr_progress.setRange(0, 0)
            self.asr_status_label.setText(msg)
            return
        if total > 0:
            self.local_progress.setRange(0, 100)
            self.local_progress.setValue(min(100, int(done * 100 / total)))
        else:
            self.local_progress.setRange(0, 0)
        self.local_status_label.setText(msg)

    def _on_dl_done(self, ok: bool, kind: str, payload: str) -> None:
        self._set_dl_busy(False, kind)
        if kind == "asr":
            auto_triggered = bool(getattr(self, "_asr_auto_triggered", False))
            self._asr_auto_triggered = False
            if not ok:
                if "取消" in payload:
                    self.asr_status_label.setStyleSheet("color: #64748B;")
                    self.asr_status_label.setText("已取消下载，点击「一键下载」可断点续传。")
                    self._append_log("[INFO] 已取消语音识别模型下载。")
                else:
                    self.asr_status_label.setStyleSheet("color: #B91C1C;")
                    self.asr_status_label.setText(f"下载失败：{payload}")
                    self._append_log(f"[ERR] 语音识别模型下载失败: {payload}")
                return
            self._append_log(f"[OK] 语音识别模型已就绪: {payload}")
            if auto_triggered:
                self.tab_main_btn.setChecked(True)
                self.page_stack.setCurrentIndex(0)
            return
        if not ok:
            self.local_status_label.setStyleSheet("color: #B91C1C;")
            self.local_status_label.setText(f"下载失败：{payload}")
            self._append_log(f"[ERR] 下载失败 ({kind}): {payload}")
            return

        if kind == "llama":
            self.local_server_input.setText(payload)
            self._save_local_llm_prefs()
            self.local_status_label.setStyleSheet("color: #15803D;")
            self.local_status_label.setText(f"已下载推理框架：{Path(payload).name}")
            self._append_log(f"[OK] 已下载 llama-server: {payload}")
        else:
            if self.local_model_combo.findText(payload) < 0:
                self.local_model_combo.addItem(payload)
            self.local_model_combo.setCurrentText(payload)
            self._save_local_llm_prefs()
            self.local_status_label.setStyleSheet("color: #15803D;")
            self.local_status_label.setText(f"已下载模型：{Path(payload).name}")
            self._append_log(f"[OK] 已下载模型: {payload}")

        if self.radio_local.isChecked():
            self._start_local_llm()

    def _start_local_llm(self) -> None:
        self._backend_gen += 1
        gen = self._backend_gen
        self._save_local_llm_prefs()
        lcfg = self.config.get("local_llm", {})
        srv = self.local_server_input.text().strip()
        mdl = self.local_model_combo.currentText().strip()
        host = str(lcfg.get("host", "127.0.0.1"))
        port = int(lcfg.get("port", 18080))
        ctx = int(lcfg.get("ctx_size", 2048))
        ngl = int(lcfg.get("n_gpu_layers", 99))

        self.local_progress.setVisible(True)
        self.btn_local_action.setVisible(False)
        self.local_status_label.setStyleSheet("color: #475569;")
        self.local_status_label.setText("正在启动本地模型服务，请稍候...")
        self.start_btn.setEnabled(False)
        if self.start_btn.text().strip() == "开始识别":
            self._set_status_pill("启动中", "starting")

        def _worker() -> None:
            ok, msg = self.local_llm.start(
                server_path=srv,
                model_path=mdl,
                host=host,
                port=port,
                ctx_size=ctx,
                n_gpu_layers=ngl,
            )
            if gen == self._backend_gen:
                self.local_llm_signal.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_local_llm_done(self, ok: bool, msg: str) -> None:
        self.local_progress.setVisible(False)
        self.start_btn.setEnabled(True)
        if ok:
            self.btn_local_action.setVisible(False)
            self.radio_local.blockSignals(True)
            self.radio_local.setChecked(True)
            self.radio_local.blockSignals(False)
            self._apply_backend_mode_ui(True)
            self._save_local_llm_prefs()
            self.translator.update_config(
                base_url=self.local_llm.base_url,
                api_key="",
                model=self.local_llm.model_name,
            )
            self.local_status_label.setStyleSheet("color: #15803D;")
            self.local_status_label.setText(f"{msg} ({self.local_llm.base_url})")
            if self.start_btn.text().strip() == "开始识别":
                self._set_status_pill("本地就绪", "local")
            self._append_log(f"[OK] 已切换至本地模型: {self.local_llm.model_name}")
        else:
            self.btn_local_action.setVisible(True)
            self.radio_cloud.blockSignals(True)
            self.radio_cloud.setChecked(True)
            self.radio_cloud.blockSignals(False)
            self._apply_backend_mode_ui(False)
            self._save_local_llm_prefs()
            self.local_status_label.setStyleSheet("color: #B91C1C;")
            self.local_status_label.setText(msg)
            self._append_log(f"[ERR] 本地模型启动失败，已回退至云端 API: {msg}")

    def _stop_local_llm(self) -> None:
        self._backend_gen += 1
        self.local_llm.stop()
        self.local_progress.setVisible(False)
        self.btn_local_action.setVisible(False)
        self.start_btn.setEnabled(True)
        self.radio_cloud.blockSignals(True)
        self.radio_cloud.setChecked(True)
        self.radio_cloud.blockSignals(False)
        self._apply_backend_mode_ui(False)
        self._save_local_llm_prefs()
        api_cfg = self.config.get("api", {})
        active_key, _ = get_api_key(str(api_cfg.get("api_key", "")))
        if api_cfg.get("base_url"):
            self.translator.update_config(
                base_url=str(api_cfg.get("base_url", "")),
                api_key=active_key,
                model=str(api_cfg.get("model", "")),
            )
        self.local_status_label.setStyleSheet("color: #64748B;")
        self.local_status_label.setText("本地模型服务已停止，当前使用云端 API。")
        if self.start_btn.text().strip() == "开始识别":
            self._set_status_pill("待机", "idle")

    def closeEvent(self, event) -> None:  # noqa: N802
        self._backend_gen += 1
        self._dl_cancel.set()
        self.local_llm.cancel()
        if self.pipeline._running:
            self.pipeline.stop()
        # 仅当本次真正识别并记录了字幕时，关闭窗口才提示保存
        if self.pipeline.history:
            self._prompt_save_log_on_stop()
        self._save_ui_prefs()
        self._save_local_llm_prefs()
        self._unregister_global_hotkey()
        self.local_llm.stop()
        self.translator.close()
        self.overlay.close()
        super().closeEvent(event)
