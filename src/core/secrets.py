"""Secure API key storage using Windows Credential Manager (via keyring).

Phase 2 (Rust) can read the exact same entry using the `keyring` crate with:
    service  = "subtitle_app"
    username = "api_key"
"""

from __future__ import annotations

import os

KEYRING_SERVICE = "subtitle_app"
KEYRING_USERNAME = "api_key"
ENV_VAR_NAME = "OPENCODE_API_KEY"


def _has_keyring() -> bool:
    try:
        import keyring  # noqa: F401
        return True
    except ImportError:
        return False


def get_api_key(config_fallback: str = "") -> tuple[str, str]:
    """Return (api_key, source_label)."""
    env_key = os.getenv(ENV_VAR_NAME, "").strip()
    if env_key:
        return env_key, f"环境变量 ({ENV_VAR_NAME})"

    if _has_keyring():
        try:
            import keyring

            stored = (keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME) or "").strip()
            if stored:
                return stored, "Windows 凭据管理器"
        except Exception:
            pass

    fallback = (config_fallback or "").strip()
    if fallback:
        return fallback, "本地配置文件"

    return "", "未设置"


def save_api_key(api_key: str) -> tuple[bool, str]:
    """Store API key in Windows Credential Manager."""
    key = api_key.strip()
    if not key:
        return False, "API Key 不能为空"
    if not _has_keyring():
        return False, "未安装 keyring 库，请先运行: pip install keyring"
    try:
        import keyring

        keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, key)
        return True, "已安全保存到 Windows 凭据管理器"
    except Exception as exc:
        return False, f"写入凭据管理器失败: {exc}"


def delete_api_key() -> tuple[bool, str]:
    """Remove API key from Windows Credential Manager."""
    if not _has_keyring():
        return False, "未安装 keyring 库"
    try:
        import keyring
        from keyring.errors import PasswordDeleteError

        keyring.delete_password(KEYRING_SERVICE, KEYRING_USERNAME)
        return True, "已从 Windows 凭据管理器清除"
    except PasswordDeleteError:
        return True, "凭据管理器中暂无已保存的 Key"
    except Exception as exc:
        return False, f"清除失败: {exc}"
