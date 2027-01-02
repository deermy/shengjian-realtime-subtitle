"""Manage a local llama-server.exe subprocess for lightweight GGUF translation models."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import httpx

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18080


def find_llama_server(configured_path: str = "", root_dir: Path | None = None) -> Path | None:
    """Locate llama-server.exe from config, project bin/, or system PATH."""
    candidates: list[Path] = []
    if configured_path:
        p = Path(configured_path)
        if not p.is_absolute() and root_dir is not None:
            p = root_dir / p
        candidates.append(p)
    if root_dir is not None:
        candidates.extend(
            [
                root_dir / "bin" / "llama-server.exe",
                root_dir / "bin" / "llama-server",
                root_dir / "tools" / "llama-server.exe",
            ]
        )
    for name in ("llama-server.exe", "llama-server"):
        which = shutil.which(name)
        if which:
            candidates.append(Path(which))

    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand.resolve()
    return None


def discover_gguf_models(root_dir: Path) -> list[Path]:
    """List local .gguf model files under models/llm/ and models/."""
    found: dict[Path, Path] = {}
    for folder in (root_dir / "models" / "llm", root_dir / "models"):
        if not folder.exists():
            continue
        for f in sorted(folder.glob("*.gguf")):
            if f.is_file():
                found[f.resolve()] = f.resolve()
    return list(found.values())


class LocalLLMManager:
    """Starts, monitors, and stops a local OpenAI-compatible llama-server process."""

    def __init__(self, root_dir: Path, on_status: Callable[[str], None] | None = None) -> None:
        self.root_dir = root_dir
        self._on_status = on_status
        self._lock = threading.Lock()
        self._op_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._gen = 0
        self._proc: subprocess.Popen | None = None
        self._stderr_tail: list[str] = []
        self._stderr_thread: threading.Thread | None = None
        self._host = DEFAULT_HOST
        self._port = DEFAULT_PORT
        self._model_path: Path | None = None

    def _drain_stderr(self, pipe) -> None:
        try:
            for raw in iter(pipe.readline, b""):
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                with self._lock:
                    self._stderr_tail.append(line)
                    if len(self._stderr_tail) > 40:
                        self._stderr_tail = self._stderr_tail[-40:]
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    def _emit(self, msg: str) -> None:
        if self._on_status:
            self._on_status(msg)

    @property
    def base_url(self) -> str:
        return f"http://{self._host}:{self._port}/v1"

    @property
    def model_name(self) -> str:
        return self._model_path.stem if self._model_path else "local-model"

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def resolve_path(self, raw_path: str) -> Path:
        p = Path(raw_path.strip())
        if not p.is_absolute():
            p = self.root_dir / p
        return p.resolve()

    def cancel(self) -> None:
        """Signal any in-flight start() to abort immediately without blocking."""
        with self._lock:
            self._gen += 1
            self._cancel_event.set()

    def start(
        self,
        server_path: str,
        model_path: str,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        ctx_size: int = 2048,
        n_gpu_layers: int = 99,
        ready_timeout_sec: float = 45.0,
    ) -> tuple[bool, str]:
        """Serialized, cancellable start for llama-server."""
        with self._lock:
            self._gen += 1
            my_gen = self._gen
            self._cancel_event.clear()

        def _is_canceled() -> bool:
            with self._lock:
                return my_gen != self._gen or self._cancel_event.is_set()

        with self._op_lock:
            self._terminate_current_proc()
            if _is_canceled():
                return False, "已取消启动"

            exe = find_llama_server(server_path, self.root_dir)
            if exe is None:
                return (
                    False,
                    "未找到 llama-server.exe。请将 llama.cpp 发行版解压到 bin/ 目录，或在下方手动选择路径。",
                )

            if not model_path.strip():
                return False, "请先选择或下载 .gguf 模型文件（推荐 HY-MT2-1.8B Q4_K_M）。"

            model_file = self.resolve_path(model_path)
            if not model_file.exists():
                return (
                    False,
                    f"未找到模型文件：{model_file}\n可运行 python scripts/download_local_llm.py 自动下载。",
                )

            if host not in ("127.0.0.1", "localhost", "::1"):
                self._emit(f"⚠️ 本地模型服务绑定到非回环地址 ({host})，请注意局域网访问安全")

            cmd = [
                str(exe),
                "-m",
                str(model_file),
                "--host",
                host,
                "--port",
                str(int(port)),
                "-c",
                str(int(ctx_size)),
                "-ngl",
                str(int(n_gpu_layers)),
                "-np",
                "1",
                "--no-webui",
            ]

            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW

            if _is_canceled():
                return False, "已取消启动"

            try:
                self._emit(f"正在启动本地模型服务: {model_file.name} ({host}:{port})")
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    creationflags=creationflags,
                )
            except Exception as exc:
                return False, f"启动 llama-server 失败: {exc}"

            with self._lock:
                self._proc = proc
                self._stderr_tail = []
                self._host = host
                self._port = int(port)
                self._model_path = model_file
            if proc.stderr is not None:
                t = threading.Thread(target=self._drain_stderr, args=(proc.stderr,), name="LlamaStderrDrain", daemon=True)
                self._stderr_thread = t
                t.start()

            if _is_canceled():
                self._terminate_current_proc()
                return False, "已取消启动"

            health_url = f"http://{host}:{int(port)}/health"
            models_url = f"http://{host}:{int(port)}/v1/models"
            deadline = time.monotonic() + ready_timeout_sec
            with httpx.Client(timeout=2.0) as client:
                while time.monotonic() < deadline:
                    if _is_canceled():
                        self._terminate_current_proc()
                        return False, "已取消启动"
                    if proc.poll() is not None:
                        time.sleep(0.05)
                        with self._lock:
                            err_tail = " | ".join(self._stderr_tail[-6:])[-400:].strip()
                        self._terminate_current_proc()
                        return False, f"llama-server 提前退出（exit={proc.returncode}）{(': ' + err_tail) if err_tail else ''}"
                    try:
                        r = client.get(health_url)
                        if r.status_code == 200:
                            if _is_canceled():
                                self._terminate_current_proc()
                                return False, "已取消启动"
                            self._emit(f"本地模型服务已就绪: {model_file.name} -> {self.base_url}")
                            return True, f"已启动：{model_file.name}"
                        if r.status_code == 404:
                            r2 = client.get(models_url)
                            if r2.status_code == 200:
                                if _is_canceled():
                                    self._terminate_current_proc()
                                    return False, "已取消启动"
                                self._emit(f"本地模型服务已就绪: {model_file.name} -> {self.base_url}")
                                return True, f"已启动：{model_file.name}"
                    except Exception:
                        pass
                    time.sleep(0.25)

            self._terminate_current_proc()
            return False, f"等待 llama-server 启动超时（>{ready_timeout_sec:.0f}s）"

    def _terminate_current_proc(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._emit("本地模型服务已停止")

    def stop(self) -> None:
        """Idempotently cancel any pending start and terminate the active process."""
        self.cancel()
        with self._op_lock:
            self._terminate_current_proc()
