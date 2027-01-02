"""Entry point for the Python realtime subtitle & translation MVP."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import sys
import time
import traceback

from src.core.events import SubtitleEvent, load_json_config, load_profiles
from src.core.secrets import get_api_key
from src.translate.llm_client import OpenAICompatTranslator

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "app_config.json"
LOCAL_CONFIG_PATH = ROOT / "config" / "app_config.local.json"
PROFILES_DIR = ROOT / "config" / "profiles"
ERROR_LOG_PATH = ROOT / "logs" / "error.log"


def _write_error_log(exc_type, exc_value, exc_tb) -> str:
    detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        ERROR_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(ERROR_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n=== {stamp} ===\n{detail}\n")
    except Exception:
        pass
    return detail


def _show_fatal_dialog(detail: str) -> None:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance()
        owns_app = False
        if app is None:
            app = QApplication(sys.argv)
            owns_app = True
        summary = detail.strip().splitlines()[-1] if detail.strip() else "未知错误"
        QMessageBox.critical(
            None,
            "声笺 启动失败",
            f"程序运行遇到未处理错误：\n{summary}\n\n详细日志已保存至：\n{ERROR_LOG_PATH}",
        )
        if owns_app:
            app.quit()
    except Exception:
        pass


def _install_crash_handler() -> None:
    def _hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        detail = _write_error_log(exc_type, exc_value, exc_tb)
        if "--cli" not in sys.argv and "--test-api" not in sys.argv:
            _show_fatal_dialog(detail)
        else:
            sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def _make_translator(config: dict) -> OpenAICompatTranslator:
    api_cfg = config["api"]
    api_key, key_source = get_api_key(str(api_cfg.get("api_key", "")))
    config["_api_key_source"] = key_source
    return OpenAICompatTranslator(
        base_url=api_cfg["base_url"],
        api_key=api_key,
        model=api_cfg["model"],
        timeout_sec=float(api_cfg.get("timeout_sec", 12.0)),
        temperature=float(api_cfg.get("temperature", 0.2)),
        max_tokens=int(api_cfg.get("max_tokens", 512)),
        reasoning_effort=api_cfg.get("reasoning_effort"),
    )


def run_test_api(config: dict) -> int:
    translator = _make_translator(config)
    try:
        ok, msg = translator.health_check()
        if ok:
            print(f"[OK] OpenCode Go API ({config['api']['model']}) 连通成功！")
            print(f"测试句译文: {msg}")
            return 0
        print(f"[FAIL] OpenCode Go API 调用失败: {msg}")
        return 1
    finally:
        translator.close()


def run_cli(config: dict, profiles: dict, active_profile) -> int:
    from src.core.pipeline import SubtitlePipeline

    translator = _make_translator(config)

    def _on_sub(ev: SubtitleEvent) -> None:
        if ev.status == "final":
            print(f"[{ev.utt_id}] {ev.text}\n    -> {ev.translated} ({ev.latency_ms}ms)")
        elif ev.status == "error":
            print(f"[{ev.utt_id}] {ev.text}\n    [ERR] {ev.error}")

    pipeline = SubtitlePipeline(
        config=config,
        profile=active_profile,
        translator=translator,
        on_subtitle=_on_sub,
        on_status=lambda msg: print(f"[INFO] {msg}"),
    )
    pipeline.start()
    print("按 Ctrl+C 停止...")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        pipeline.stop()
        translator.close()
    return 0


def run_gui(config: dict, profiles: dict, active_profile) -> int:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("deermy.shengjian.subtitle")
        except Exception:
            pass

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from src.ui.overlay import SubtitleOverlay
    from src.ui.panel import ControlPanel

    app = QApplication(sys.argv)
    icon_path = ROOT / "src" / "ui" / "app.ico"
    if not icon_path.exists():
        icon_path = ROOT / "src" / "ui" / "app.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    translator = _make_translator(config)
    ui_cfg = config["ui"]
    overlay = SubtitleOverlay(
        font_size=int(ui_cfg.get("font_size", 22)),
        bg_opacity=int(ui_cfg.get("bg_opacity", 145)),
        click_through=bool(ui_cfg.get("click_through", True)),
        geometry=ui_cfg.get("overlay_geometry"),
        auto_fade_sec=float(ui_cfg.get("auto_fade_sec", 0.0)),
        display_mode=str(ui_cfg.get("display_mode", "both")),
    )
    overlay.show()

    panel = ControlPanel(
        config=config,
        local_config_path=LOCAL_CONFIG_PATH,
        profiles=profiles,
        active_profile=active_profile,
        translator=translator,
        overlay=overlay,
    )
    panel.show()
    return app.exec()


def main() -> int:
    parser = argparse.ArgumentParser(description="Realtime Subtitle & Translation MVP")
    parser.add_argument("--test-api", action="store_true", help="Test OpenCode Go API connectivity")
    parser.add_argument("--cli", action="store_true", help="Run headless CLI mode without PySide6")
    parser.add_argument("--profile", type=str, default=None, help="Profile ID under config/profiles/")
    args = parser.parse_args()

    config = load_json_config(CONFIG_PATH)
    # 统一按项目根目录解析模型相对路径，避免从其他工作目录启动时找不到模型
    vad_cfg = config.get("vad", {})
    if vad_cfg.get("model_path"):
        vp = Path(str(vad_cfg["model_path"]))
        if not vp.is_absolute():
            vad_cfg["model_path"] = str((ROOT / vp).resolve())
    asr_cfg = config.get("asr", {})
    if asr_cfg.get("model_dir"):
        ap = Path(str(asr_cfg["model_dir"]))
        if not ap.is_absolute():
            asr_cfg["model_dir"] = str((ROOT / ap).resolve())

    profiles = load_profiles(PROFILES_DIR)
    ui_cfg = config.get("ui", {})
    profile_id = args.profile or ui_cfg.get("active_profile", "default_ja_zh")
    active_profile = profiles.get(profile_id) or next(iter(profiles.values()))
    if not args.profile:
        from dataclasses import replace

        saved_src = ui_cfg.get("src_lang")
        saved_dst = ui_cfg.get("dst_lang")
        if saved_src or saved_dst:
            active_profile = replace(
                active_profile,
                src_lang=saved_src or active_profile.src_lang,
                dst_lang=saved_dst or active_profile.dst_lang,
            )

    if args.test_api:
        return run_test_api(config)
    if args.cli:
        return run_cli(config, profiles, active_profile)
    return run_gui(config, profiles, active_profile)


if __name__ == "__main__":
    _install_crash_handler()
    raise SystemExit(main())
